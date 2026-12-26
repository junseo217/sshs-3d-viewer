"""공개 사이트 폴더를 만든다. 공개하면 안 되는 것이 섞이면 멈춘다.

python -m pipeline.build_site --repo <원본> --assets <결과> --web web --out _site
"""
import argparse
import json
import re
import shutil
import struct
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from .registry import buildings, load
from .run_convert import read_meta
from .scan import NO_TABLE, Entry, Event, git, hidden_entries, nfc, registry_text, scan, without_deleted_hidden

EVENTS = 30
WARN_MB = 800
ALLOWED = {".html", ".css", ".js", ".json", ".webp", ".glb", ".wasm", ".txt"}
TEXT = {".html", ".css", ".js", ".json", ".txt"}
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", re.I)
LOCAL = re.compile(r"[A-Za-z]:\\+(?!u[0-9a-f]{4})\w|/home/\w|/Users/\w")
LOCAL_BINARY = re.compile(rb":\\Users|/home/\w|/Users/\w")
BOT = ("sshs-3d-viewer", "upload@sshs-3d-viewer.invalid")  # 웹에서 올린 것을 커밋하는 이름
NOT_PEOPLE = {"Claude", "GitHub", "github-actions[bot]", *BOT}


def people(repo) -> list[str]:
    """커밋에 남은 이름과 이메일: 공개 금지."""
    out = git(repo, "log", "--format=%an%x00%ae%x00%cn%x00%ce%x00", "--remotes=origin").decode()
    names = {n.strip() for n in out.split("\0")} - NOT_PEOPLE - {""}
    return sorted(names, key=len, reverse=True)


# ---------- 공개 금지 검사 ----------

def _glb_text(data: bytes) -> str:
    return json.dumps(json.loads(data[20:20 + struct.unpack("<I", data[12:16])[0]]), ensure_ascii=False)


def check_public(out: Path, forbidden: list[str]) -> list[str]:
    problems = []
    for file in sorted(p for p in out.rglob("*") if p.is_file()):
        name = file.relative_to(out).as_posix()
        if file.suffix.lower() not in ALLOWED and file.name != ".nojekyll":
            problems.append(f"{name}: 허용하지 않는 파일")
            continue
        vendor = "vendor/" in name
        if file.suffix in TEXT:
            text = file.read_text(encoding="utf-8")
        elif file.suffix == ".glb":
            text = _glb_text(file.read_bytes())
        else:
            if file.suffix == ".webp" and LOCAL_BINARY.search(file.read_bytes()):
                problems.append(f"{name}: PC 경로")
            continue
        if not vendor:
            if EMAIL.search(text):
                problems.append(f"{name}: 이메일 {EMAIL.search(text)[0]}")
            if LOCAL.search(text):
                problems.append(f"{name}: PC 경로 {LOCAL.search(text)[0]}")
        if name == "data.json" or file.suffix == ".glb" or name.startswith("assets/"):  # 화면 파일은 우리가 쓴 것
            problems += [f"{name}: 커밋 작성자 {who}" for who in forbidden if who in text]
    return problems


# ---------- data.json ----------

class Builder:
    def __init__(self, repo: Path, assets: Path):
        self.assets, self.people = assets, people(repo)
        self.text, self.error = registry_text(repo)
        self.items = load(self.text)
        entries, events = scan(repo)
        hidden = hidden_entries(entries, self.items, self.error)
        if self.error and self.error != NO_TABLE:
            self.error += " 고칠 때까지 마지막으로 올바랐던 표를 쓰고, 그 표에 없는 모델은 숨깁니다."
        self.entries = [e for e in entries if e not in hidden]
        blobs = {v.blob for e in hidden for v in e.versions}
        paths = {nfc(p) for e in hidden for p in (e.path, *(v.path for v in e.versions))} | {i.file for i in self.items if i.hidden}
        self.events = [e for e in events if nfc(e.path) not in paths and e.blob not in blobs and (e.prev_blob or "") not in blobs]
        self.events = without_deleted_hidden(repo, self.events, {v.blob for e in self.entries for v in e.versions})
        self.shown: set[str] = set()  # glb까지 필요한 결과
        self.owner: dict[str, dict] = {}  # blob -> 모델

    def clean(self, text: str) -> str:
        for who in self.people:
            text = text.replace(who, "(팀원)")
        return EMAIL.sub("(팀원)", text)

    def meta(self, blob):
        return read_meta(self.assets, blob) if blob else None

    def picture(self, blob) -> str | None:
        meta = self.meta(blob)
        return f"assets/{blob}/{meta['images'][0]}.webp?v={meta['converted_at']}" if meta and meta["images"] else None

    def pair(self, blob, prev) -> dict:
        """나란히 볼 두 그림. 크기가 달라졌으면 새 카메라로 다시 찍은 이전 그림을 쓴다."""
        meta = self.meta(blob)
        before = f"assets/{blob}/before.webp?v={meta['converted_at']}" if meta and meta["before"] else self.picture(prev)
        return {"image": self.picture(blob), "prev_image": before}

    def variant(self, entry: Entry) -> dict:
        head = entry.versions[0].blob
        meta = self.meta(head)
        key = head
        if meta and meta["error"] and not meta["images"]:
            key = next((v.blob for v in entry.versions[1:] if self.picture(v.blob)), head)
        view = self.meta(key) or {}
        self.shown.add(key)
        branch = self.clean(entry.branch)
        return {
            "branch": branch, "merged": entry.merged, "uploadable": branch == entry.branch, "path": entry.path,
            "size_mb": meta and meta["size_mb"], "key": key, "rev": view.get("converted_at"),
            "images": view.get("images", []), "glb": view.get("glb", False), "glb_note": view.get("glb_note"),
            "kind": view.get("kind"), "camera": view.get("camera"), "stats": view.get("stats"),
            "missing_textures": [d["ref"].rsplit("/", 1)[-1].removeprefix("abs:") for d in view.get("deps", []) if not d["sha"]],
            "error": meta and meta["error"], "pending": meta is None, "from_previous": key != head,
            "history": [{"blob": v.blob, "date": v.date, "subject": self.clean(v.subject), **self.pair(v.blob, older and older.blob)}
                        for v, older in zip(entry.versions, [*entry.versions[1:], None])],
        }

    def item(self, id, name, status, entries, missing=False) -> dict:
        entries = sorted(entries, key=lambda e: (not e.merged, e.branch))
        item = {"id": id, "name": name, "status": status, "missing": missing, "variants": [self.variant(e) for e in entries]}
        for e in entries:
            for v in e.versions:
                self.owner.setdefault(v.blob, item)
        return item

    def event(self, e: Event) -> dict:
        item = self.owner.get(e.blob or "")
        return {"date": e.date, "subject": self.clean(e.subject), "branch": self.clean(e.branch), "action": e.action,
                "name": item["name"] if item else PurePosixPath(e.path).stem, "item_id": item and item["id"],
                **(self.pair(e.blob, e.prev_blob) if item else {"image": None, "prev_image": None})}

    def data(self) -> dict:
        by_path: dict[str, list[Entry]] = {}
        for e in self.entries:
            by_path.setdefault(nfc(e.path), []).append(e)
        groups: dict[tuple, list[dict]] = {}
        listed = [i for i in self.items if not i.hidden]
        for i in listed:
            entries = by_path.pop(i.file, []) if i.file else []
            id = "/".join(x for x in (i.building or "객체", i.floor, i.name) if x)
            groups.setdefault((i.building, i.floor), []).append(self.item(id, i.name, i.status, entries, bool(i.file) and not entries))
        unsorted = [self.item(f"파일/{p}", PurePosixPath(p).stem, None, es) for p, es in sorted(by_path.items())]
        folders = [PurePosixPath(nfc(e.path)).parts for e in self.entries]
        return {
            "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "registry_error": self.error,
            "done": sum(i.status == "완료" for i in listed), "total": len(listed),
            "buildings": [{"name": b, "floors": [{"name": f, "items": groups.get((b, f), [])} for f in floors]}
                          for b, floors in buildings(self.text).items()],
            "objects": groups.get((None, None), []), "unsorted": unsorted,
            "events": [self.event(e) for e in self.events[:EVENTS]],
            "kinds": sorted({p[2] for p in folders if len(p) == 4 and p[0] == "blender"}),
        }

    def copy_assets(self, out: Path):
        for blob in {v.blob for e in self.entries for v in e.versions}:
            meta = self.meta(blob)
            if not meta:
                continue
            shutil.copytree(self.assets / blob, out / blob)
            glb = out / blob / "model.glb"
            if blob not in self.shown and glb.exists():  # 과거 버전은 사진만 남긴다
                glb.unlink()
                meta["glb"] = False
                (out / blob / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


def build(repo: Path, assets: Path, web: Path, out: Path) -> list[str]:
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(web, out)
    (out / "assets").mkdir()
    (out / ".nojekyll").write_text("")
    builder = Builder(repo, assets)
    data = builder.data()
    builder.copy_assets(out / "assets")
    data["size_mb"] = round(sum(p.stat().st_size for p in out.rglob("*") if p.is_file()) / 1e6, 1)
    (out / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    if data["size_mb"] > WARN_MB:
        print(f"::warning::사이트가 {data['size_mb']}MB입니다. GitHub Pages 한도는 1000MB입니다.")
    return check_public(out, builder.people)


def main():
    p = argparse.ArgumentParser()
    for name in ("repo", "assets", "web", "out"):
        p.add_argument(f"--{name}", type=Path, required=True)
    args = p.parse_args()
    problems = build(args.repo, args.assets, args.web, args.out)
    for problem in problems:
        print(f"::error::공개할 수 없습니다. {problem}")
    if problems:
        shutil.rmtree(args.out, ignore_errors=True)
        raise SystemExit(1)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
