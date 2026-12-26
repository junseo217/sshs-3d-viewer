"""웹에서 올린 blend를 '받은 파일함'(임시 릴리스)에서 꺼내 원본 저장소에 커밋한다.

GH_TOKEN=… python -m pipeline.receive --repo <원본 복제본> --github <계정/저장소>

업로드 하나는 <id>.blend 와, 다 올린 뒤에 붙는 <id>.json 두 개다. blend를 열지는 않는다.
결과는 릴리스 본문에 적어 두고, 업로드 서버가 그것을 화면에 알려 준다.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

from .build_site import BOT, people
from .registry import OBJECTS, STATUSES, RegistryError, add, buildings
from .scan import REGISTRY, blob_at, branches, load_registry, nfc, ref, registry_text

INBOX = "upload-inbox"
KEEP = 100  # 결과를 몇 개까지 남길지
STALE = timedelta(days=1)  # 짝이 없는 파일을 지우기까지
BLEND = (b"BLENDER", b"\x28\xb5\x2f\xfd", b"\x1f\x8b")  # 그대로, zstd 압축, 옛 gzip 압축
NAME = re.compile(r"[\w(](?:[\w ()·.,+-]{0,58}[\w)+])?")
FLOOR = re.compile(r"전체|B?\d{1,2}F")


class Refused(Exception):
    """올린 사람에게 보여 줄 거절 이유."""


def git(repo, *args, input=None, **env) -> str:
    done = subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, input=input, env={**os.environ, **env})
    return done.stdout.decode().strip()


# ---------- GitHub ----------

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class GitHub:
    def __init__(self, repo: str, token: str, api: str = "https://api.github.com"):
        self.base, self.token = f"{api}/repos/{repo}", token

    def _open(self, method, path, data=None, accept="application/vnd.github+json"):
        request = urllib.request.Request(self.base + path, method=method, data=None if data is None else json.dumps(data).encode(), headers={
            "Authorization": f"Bearer {self.token}", "Accept": accept, "User-Agent": "sshs-3d-viewer", "Content-Type": "application/json"})
        return urllib.request.build_opener(_NoRedirect).open(request, timeout=60)

    def inbox(self) -> dict | None:
        try:
            with self._open("GET", f"/releases/tags/{INBOX}") as answer:
                return json.load(answer)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise

    def assets(self, release: int) -> list[dict]:
        found, page = [], 1
        while True:
            with self._open("GET", f"/releases/{release}/assets?per_page=100&page={page}") as answer:
                more = json.load(answer)
            found += more
            if len(more) < 100:
                return found
            page += 1

    def download(self, asset: dict, to: Path):
        try:
            answer = self._open("GET", f"/releases/assets/{asset['id']}", accept="application/octet-stream")
        except urllib.error.HTTPError as e:
            if e.code not in (301, 302, 303, 307, 308):
                raise
            answer = urllib.request.urlopen(e.headers["Location"], timeout=60)  # 저장소 밖 주소라 토큰을 보내지 않는다
        with answer, open(to, "wb") as f:
            while chunk := answer.read(1 << 20):
                f.write(chunk)
        if to.stat().st_size != asset["size"]:
            raise OSError(f"{asset['name']}: 받은 크기가 다릅니다.")

    def delete(self, asset: dict):
        self._open("DELETE", f"/releases/assets/{asset['id']}").close()

    def write_body(self, release: int, body: str):
        self._open("PATCH", f"/releases/{release}", {"body": body}).close()


# ---------- 검사 ----------

def _text(meta: dict, key: str, what: str, pattern: re.Pattern) -> str:
    value = meta.get(key)
    if not isinstance(value, str) or not pattern.fullmatch(value := nfc(value)):
        raise Refused(f"{what}에 쓸 수 없는 글자가 있거나 비어 있습니다.")
    return value


def _tree(repo, branch: str) -> dict[str, str]:
    """브랜치의 모든 파일. 한글 표기 방식과 대소문자가 달라도 같은 파일로 찾는다."""
    names = subprocess.run(["git", "ls-tree", "-r", "-z", "--name-only", ref(branch)], cwd=repo, check=True, capture_output=True).stdout
    return {nfc(p).casefold(): p for p in names.decode().split("\0") if p}


def replacement(repo, meta: dict) -> tuple[str, str]:
    """고칠 파일의 브랜치와 실제 경로."""
    branch, path = meta.get("branch"), meta.get("path")
    if branch not in branches(repo):
        raise Refused("브랜치를 찾을 수 없습니다. 새로고침한 뒤 다시 올려 주세요.")
    found = _tree(repo, branch).get(nfc(path).casefold()) if isinstance(path, str) else None
    if not found or not found.lower().endswith(".blend"):
        raise Refused("고칠 모델을 찾을 수 없습니다. 새로고침한 뒤 다시 올려 주세요.")
    return branch, found


def new_model(repo, meta: dict) -> tuple[str, str, str]:
    """새 모델의 경로, 고친 표, 커밋 제목."""
    name = _text(meta, "name", "이름", NAME)
    kind = _text(meta, "kind", "종류", NAME)
    table, error = registry_text(repo)
    if error:
        raise Refused(f"{error} 표를 고친 뒤 다시 올려 주세요.")
    home = meta.get("building")
    floors = buildings(table)
    if not isinstance(home, str) or home not in floors:
        raise Refused(f"건물이 {REGISTRY}에 없습니다.")
    building, floor = home, meta.get("floor")
    if kind == OBJECTS:
        building = floor = None
    elif floor not in floors[home]:
        floor = _text(meta, "floor", "층", FLOOR)
    if meta.get("status") not in STATUSES:
        raise Refused(f"상태는 {', '.join(STATUSES)} 중 하나여야 합니다.")
    if not isinstance(meta.get("hidden"), bool):
        raise Refused("공개 여부를 골라 주세요.")
    path = f"blender/{home}/{kind}/{name}.blend"
    if any(who in path for who in people(repo)):  # 그대로 두면 공개 검사에 걸려 현황판 전체가 멈춘다
        raise Refused("이름에 팀원 이름이나 계정 이름은 쓸 수 없습니다.")
    if nfc(path).casefold() in _tree(repo, "main"):
        raise Refused(f"'{name}'은(는) 이미 있습니다. 고친 파일이면 그 모델 화면에서 올려 주세요.")
    try:
        table = add(table, building, floor, name, meta["status"], path, meta["hidden"])
    except ValueError as e:
        raise Refused(str(e)) from None
    return path, table, " ".join(x for x in (building or OBJECTS, floor, name) if x) + " 올림"


# ---------- 커밋 ----------

def _commit(repo, branch: str, files: dict[str, str], message: str):
    """작업 폴더를 만들지 않고 파일만 바꿔 올린다. 나머지 파일은 내려받지 않는다."""
    with tempfile.TemporaryDirectory() as work:
        env = {"GIT_INDEX_FILE": str(Path(work) / "index"), "GIT_AUTHOR_NAME": BOT[0], "GIT_AUTHOR_EMAIL": BOT[1],
               "GIT_COMMITTER_NAME": BOT[0], "GIT_COMMITTER_EMAIL": BOT[1]}
        git(repo, "read-tree", ref(branch), **env)
        git(repo, "update-index", "-z", "--index-info", input="".join(f"100644 {blob}\t{path}\0" for path, blob in files.items()).encode(), **env)
        tree = git(repo, "write-tree", "--missing-ok", **env)
        commit = git(repo, "commit-tree", tree, "-p", ref(branch), "-m", message, **env)
    git(repo, "push", "-q", "origin", f"{commit}:refs/heads/{branch}")
    git(repo, "update-ref", ref(branch), commit)


def _done(repo, id: str, branches_: list[str]) -> str | None:
    """이 업로드가 이미 들어간 커밋."""
    refs = [ref(b) for b in branches_]
    return git(repo, "log", "-1", "--format=%H", "--fixed-strings", f"--grep=Upload-Id: {id}", *refs) or None


def _store(repo, id: str, meta, blend: Path) -> dict:
    if not isinstance(meta, dict) or meta.get("mode") not in ("new", "replace"):
        raise Refused("올리기 정보가 잘못됐습니다. 새로고침한 뒤 다시 올려 주세요.")
    with open(blend, "rb") as f:
        if not f.read(8).startswith(BLEND):
            raise Refused("blend 파일이 아닙니다.")
    blob = git(repo, "hash-object", "-w", "--no-filters", str(blend.resolve()))

    def stored(path):
        items, _ = load_registry(repo)
        return {"ok": True, "blob": blob, "hidden": any(i.hidden and i.file == nfc(path) for i in items)}

    for attempt in range(5):
        git(repo, "fetch", "-q", "origin", "+refs/heads/*:refs/remotes/origin/*")
        if done := _done(repo, id, branches(repo)):
            changed = git(repo, "-c", "core.quotepath=false", "show", "--name-only", "--format=", done).splitlines()
            return stored(next(p for p in changed if p != REGISTRY))
        if meta["mode"] == "new":
            path, table, subject = new_model(repo, meta)
            branch, files = "main", {path: blob, REGISTRY: git(repo, "hash-object", "-w", "--stdin", input=table.encode())}
        else:
            branch, path = replacement(repo, meta)
            files, subject = {path: blob}, f"{nfc(PurePosixPath(path).stem)} 새 버전 올림"
            if blob_at(repo, ref(branch), path) == blob:
                return stored(path)
        try:
            _commit(repo, branch, files, f"{subject}\n\nUpload-Id: {id}")
            print(f"받음: {path}", flush=True)
            return stored(path)
        except subprocess.CalledProcessError as e:  # 그 사이 누가 올렸으면 다시 가져와 이어 붙인다
            if e.cmd[1] != "push" or attempt == 4:
                raise
    raise AssertionError


# ---------- 파일함 ----------

def receive(repo: Path, hub: GitHub) -> bool:
    """파일함을 비운다. 다시 해야 할 것이 남으면 False."""
    release = hub.inbox()
    if not release:
        return True
    try:
        results = json.loads(release["body"] or "{}")["results"]
    except (ValueError, KeyError, TypeError):
        results = {}
    pairs: dict[str, dict[str, dict]] = {}
    for asset in hub.assets(release["id"]):
        id, _, kind = asset["name"].rpartition(".")
        pairs.setdefault(id, {})[kind] = asset
    now, clean = datetime.now(timezone.utc), True
    for id, pair in sorted(pairs.items(), key=lambda p: max(a["id"] for a in p[1].values())):
        ready = all(pair.get(kind, {}).get("state") == "uploaded" for kind in ("blend", "json"))
        try:
            if ready and id not in results:
                with tempfile.TemporaryDirectory() as work:
                    blend, info = Path(work) / "model.blend", Path(work) / "meta.json"
                    hub.download(pair["json"], info)
                    hub.download(pair["blend"], blend)
                    try:
                        result = _store(repo, id, json.loads(info.read_text(encoding="utf-8")), blend)
                    except Refused as e:
                        result = {"ok": False, "reason": str(e)}
                        print(f"거절: {e}", flush=True)
                results[id] = {**result, "at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
                results = dict(sorted(results.items(), key=lambda r: r[1]["at"])[-KEEP:])
                try:
                    hub.write_body(release["id"], json.dumps({"results": results}, ensure_ascii=False))
                except OSError:
                    del results[id]
                    raise
            newest = max(datetime.fromisoformat(a["created_at"]) for a in pair.values())
            if id in results or (not ready and now - newest > STALE):
                for asset in pair.values():
                    hub.delete(asset)
        except (OSError, ValueError, RegistryError, subprocess.CalledProcessError) as e:
            clean = False
            print(f"::error::받은 파일을 처리하지 못했습니다. 다음 실행에서 다시 합니다: {e}", flush=True)
            if isinstance(e, subprocess.CalledProcessError):
                print((e.stderr or b"").decode("utf-8", "replace")[-2000:], flush=True)
    return clean


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--github", required=True)
    args = p.parse_args()
    if not receive(args.repo, GitHub(args.github, os.environ["GH_TOKEN"], os.environ.get("GITHUB_API_URL", "https://api.github.com"))):
        raise SystemExit(1)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
