"""바뀐 blend만 골라 Blender로 변환한다. 하나가 실패해도 나머지는 계속한다.

python -m pipeline.run_convert plan --repo <원본> --assets <기존 결과>
python -m pipeline.run_convert run  --repo <원본> --assets <기존 결과> --out <새 결과> --blender <실행 파일>
"""
import argparse
import io
import json
import posixpath
import shutil
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from .scan import blob_at, git, hidden_entries, load_registry, nfc, scan

VERSION = 1  # 사진이나 glb를 만드는 방식이 바뀌면 올린다. 모든 모델을 다시 변환한다
TIMEOUT = 1800
MAX_ATTEMPTS = 2
MAX_GLB = 90_000_000
TEXTURES = "textures"
CONVERT = Path(__file__).with_name("convert.py")
KNOWN = {
    "표시할 메시가 없습니다": "표시할 메시가 없습니다.",
    "Failed to read blend file": "blend 파일을 열 수 없습니다. 손상됐거나 더 새 버전의 Blender로 저장했을 수 있습니다.",
}
UNKNOWN = "변환하지 못했습니다. 자세한 내용은 원본 저장소의 Actions 기록에 있습니다."


@dataclass
class Job:
    blob: str
    commit: str
    path: str
    kind: str
    prev_blob: str | None
    prev_commit: str | None
    prev_path: str | None
    images_only: bool
    reason: str


def default_kind(path: str) -> str:
    p = PurePosixPath(nfc(path))
    if "객체" in p.parts[:-1]:
        return "객체"
    return "건물" if p.stem.startswith("전체 구조") else "공간"


def read_meta(assets: Path, blob: str) -> dict | None:
    try:
        return json.loads((assets / blob / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def resolve(path: str, ref: str) -> str | None:
    """blend 기준 상대 경로를 저장소 경로로. 저장소 밖이면 None."""
    if not ref.startswith("//"):
        return None
    found = posixpath.normpath(posixpath.join(posixpath.dirname(path), ref[2:]))
    return None if found.startswith("..") else found


def ref_sha(repo, commit, path, ref):
    target = resolve(path, ref)
    return blob_at(repo, commit, target) if target else None


def _reason(repo, job: Job, meta: dict | None, force: bool) -> str | None:
    if force:
        return "강제"
    if meta is None:
        return "새 파일"
    if meta.get("version") != VERSION:
        return "변환 방식 바뀜"
    if meta.get("error"):
        return "다시 시도" if meta["attempts"] < MAX_ATTEMPTS else None
    if job.images_only:
        return None
    if meta["kind"] != job.kind:
        return "종류 바뀜"
    if not meta["glb"] and not meta["glb_note"]:
        return "3D 필요"
    if any(ref_sha(repo, job.commit, job.path, d["ref"]) != d["sha"] for d in meta["deps"]):
        return "텍스처 바뀜"
    return None


def plan(repo: Path, assets: Path, force: bool = False) -> list[Job]:
    entries, _ = scan(repo)
    items, error = load_registry(repo)
    table = {i.file: i for i in items if i.file}
    hidden = hidden_entries(entries, items, error)
    jobs: dict[str, Job] = {}
    for entry in entries:
        if entry in hidden:
            continue
        item = table.get(nfc(entry.path))
        kind = item.kind if item and item.kind else default_kind(entry.path)
        for i in reversed(range(len(entry.versions))):  # 오래된 것부터: 카메라를 물려주려고
            v = entry.versions[i]
            prev = entry.versions[i + 1] if i + 1 < len(entry.versions) else None
            head = i == 0
            if v.blob in jobs and not (head and jobs[v.blob].images_only):
                continue
            jobs[v.blob] = Job(v.blob, entry.head if head else v.commit, entry.path if head else v.path, kind,
                               prev and prev.blob, prev and prev.commit, prev and prev.path, not head, "")
    chosen = []
    for job in jobs.values():
        reason = _reason(repo, job, read_meta(assets, job.blob), force)
        if reason:
            job.reason = reason
            chosen.append(job)
    return chosen


def extract(repo, commit: str, path: str, into: Path, extra=()):
    """그 커밋의 blend와 텍스처만 원래 폴더 구조대로 꺼낸다."""
    wanted = [path, *extra]
    if git(repo, "ls-tree", "-d", commit, "--", TEXTURES).strip():
        wanted.append(TEXTURES)
    data = git(repo, "--literal-pathspecs", "archive", "--format=tar", commit, "--", *wanted)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(into, filter="data")


class Failed(Exception):
    pass


def _blender(blender: list[str], blend: Path, out: Path, *args, timeout: int):
    command = [*blender, "-b", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1",
               str(blend), "-P", str(CONVERT), "--", "--out", str(out), *args]
    try:
        done = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Failed(f"변환 시간 초과({max(1, timeout // 60)}분)") from None
    if done.returncode:
        text = done.stdout.decode("utf-8", "replace")
        print(text[-4000:], flush=True)
        raise Failed(next((m for key, m in KNOWN.items() if key in text), UNKNOWN))


def _write(folder: Path, meta: dict):
    (folder / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


def _camera_file(work: Path, camera: dict) -> str:
    file = work / "camera.json"
    file.write_text(json.dumps(camera), encoding="utf-8")
    return str(file)


def _convert(job: Job, repo, prev: dict | None, made: Path, work: Path, blender, timeout):
    source = work / "now"
    extract(repo, job.commit, job.path, source)
    args = ["--kind", job.kind]
    if job.images_only:
        args.append("--images-only")
    if prev and prev.get("camera"):
        args += ["--camera", _camera_file(work, prev["camera"])]
    fetched, stop = set(), ["--stop-if-missing"]
    while True:
        _blender(blender, source / job.path, made, *args, *stop, timeout=timeout)
        meta = json.loads((made / "meta.json").read_text(encoding="utf-8"))
        if "images" in meta:
            break
        # textures/ 밖의 그림이나 연결된 blend를 꺼낸다. 연결된 blend가 쓰는 파일은 그것을 꺼낸 뒤에야 보인다
        missing = {resolve(job.path, d["ref"]) for d in meta["deps"] if not d["found"]} - fetched
        missing = {m for m in missing if m and blob_at(repo, job.commit, m)}
        if missing:
            extract(repo, job.commit, job.path, source, sorted(missing))
            fetched |= missing
        else:  # 저장소에도 없는 파일은 빼고 변환한다
            stop = []
    meta["deps"] = [{"ref": d["ref"], "sha": ref_sha(repo, job.commit, job.path, d["ref"])} for d in meta["deps"]]
    meta["glb_note"] = None
    glb = made / "model.glb"
    if glb.exists() and glb.stat().st_size > MAX_GLB:
        glb.unlink()
        meta["glb"], meta["glb_note"] = False, "3D 파일이 90MB를 넘어 사진만 보여 줍니다."
    meta["before"] = False
    if prev and prev.get("images") and not meta["camera_reused"]:
        try:  # 크기가 크게 달라졌으면 이전 버전도 새 카메라로 찍어 비교가 맞게 한다
            extract(repo, job.prev_commit, job.prev_path, work / "prev")
            _blender(blender, work / "prev" / job.prev_path, made, "--kind", job.kind, "--only-before",
                     "--camera", _camera_file(work, meta["camera"]), timeout=timeout)
            meta["before"] = (made / "before.webp").exists()
        except (Failed, subprocess.CalledProcessError):
            pass
    meta["size_mb"] = round((source / job.path).stat().st_size / 1e6, 1)
    return meta


def run(jobs: list[Job], repo: Path, assets: Path, out: Path, blender, timeout: int = TIMEOUT) -> list[str]:
    blender = [blender] if isinstance(blender, str) else list(blender)
    out.mkdir(parents=True, exist_ok=True)
    failed = []
    for n, job in enumerate(jobs, 1):
        print(f"[{n}/{len(jobs)}] {job.path} ({job.reason})", flush=True)
        made, old = out / job.blob, read_meta(assets, job.blob)
        prev = job.prev_blob and (read_meta(out, job.prev_blob) or read_meta(assets, job.prev_blob))
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
            try:
                meta = _convert(job, repo, prev, made, Path(work), blender, timeout)
                meta |= {"error": None, "attempts": 0, "version": VERSION}
            except (Failed, subprocess.CalledProcessError, OSError, ValueError) as e:
                if not isinstance(e, Failed):
                    print(f"오류: {e!r}", flush=True)
                failed.append(job.path)
                shutil.rmtree(made, ignore_errors=True)
                meta = {"kind": job.kind, "deps": [], "stats": None, "camera": None, "images": [], "glb": False,
                        "glb_note": None, "before": False, "size_mb": None}
                if old:  # 이전 결과는 그대로 두고 실패만 표시
                    shutil.copytree(assets / job.blob, made)
                    meta = old
                made.mkdir(exist_ok=True)
                tried = old["attempts"] if old and old.get("error") and old.get("version") == VERSION else 0
                meta |= {"error": str(e) if isinstance(e, Failed) else UNKNOWN, "attempts": tried + 1, "version": VERSION}
        meta["converted_at"] = now
        _write(made, meta)
    (out / "failed.txt").write_text("".join(f"{p}\n" for p in failed), encoding="utf-8")
    return failed


def main():
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=("plan", "run"))
    p.add_argument("--repo", type=Path, required=True)
    p.add_argument("--assets", type=Path, required=True)
    p.add_argument("--out", type=Path)
    p.add_argument("--blender")
    p.add_argument("--force", action="store_true")
    args = p.parse_args()
    jobs = plan(args.repo, args.assets, args.force)
    if args.command == "plan":
        for job in jobs:
            print(f"{job.reason}: {job.path}{' (과거)' if job.images_only else ''}")
        print(f"count={len(jobs)}")
        return
    failed = run(jobs, args.repo, args.assets, args.out, args.blender)
    print(f"변환 {len(jobs) - len(failed)}개, 실패 {len(failed)}개")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
