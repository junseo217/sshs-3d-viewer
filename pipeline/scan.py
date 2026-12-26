"""Git에서 현재 blend, 이력, 최근 변경을 찾는다. 파일 내용은 내려받지 않는다."""
import subprocess
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from unicodedata import normalize

from .registry import Item, RegistryError, load

REGISTRY = "진행상황.yml"
BLENDS = ":(icase)*.blend"
NONE = "0" * 40


@dataclass
class Version:
    blob: str
    commit: str
    date: str
    subject: str
    path: str


@dataclass
class Entry:
    path: str
    branch: str
    merged: bool
    head: str  # 브랜치의 현재 커밋
    versions: list[Version] = field(default_factory=list)


@dataclass
class Event:
    commit: str
    date: str
    subject: str
    branch: str
    path: str
    action: str
    blob: str | None
    prev_blob: str | None


@dataclass
class _Change:
    status: str
    old: str
    new: str
    path: str


@dataclass
class _Commit:
    sha: str
    date: str
    subject: str
    changes: list[_Change]


def git(repo, *args, check=True) -> bytes:
    return subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=repo, check=check, capture_output=True).stdout


NO_TABLE = f"원본 저장소에 {REGISTRY}이 없습니다."


def ref(branch: str) -> str:
    return f"refs/remotes/origin/{branch}"


def nfc(text: str) -> str:
    return normalize("NFC", text)


def _name(path: str) -> str:
    return nfc(PurePosixPath(path).name)


def branches(repo, default="main") -> list[str]:
    names = git(repo, "for-each-ref", "--format=%(refname)", "refs/remotes/origin").decode().split()
    names = sorted(n.removeprefix("refs/remotes/origin/") for n in names if not n.endswith("/HEAD"))
    return [default, *(n for n in names if n != default)]


def blob_at(repo, commit: str, path: str) -> str | None:
    for line in git(repo, "ls-tree", "-z", commit, "--", f":(literal){path}", check=False).split(b"\0"):
        meta, _, name = line.partition(b"\t")
        if name.decode() == path and meta.split()[1] == b"blob":
            return meta.split()[2].decode()
    return None


def _raw(tokens: list[bytes]) -> list[_Change]:
    changes, tokens = [], [t.lstrip(b"\n") for t in tokens if t.strip()]
    for meta, path in zip(tokens[::2], tokens[1::2]):
        _, _, old, new, status = meta.decode().split()
        changes.append(_Change(status[0], old, new, path.decode()))
    return changes


def _log(repo, revision: str) -> list[_Commit]:
    out = git(repo, "log", "--topo-order", "--raw", "-z", "--no-abbrev", "--no-renames",
              "--format=%x01%H%x02%cs%x02%s", revision, "--", BLENDS)
    commits = []
    for chunk in out.split(b"\x01")[1:]:
        head, *tokens = chunk.split(b"\0")
        sha, date, subject = head.decode().split("\x02")
        commits.append(_Commit(sha, date, subject, _raw(tokens)))
    return commits


def _moved_from(commit: _Commit, added: _Change) -> _Change | None:
    """같은 커밋에서 지워진 파일 중 이 파일의 이전 모습. 내용이 같은 것, 이름이 같은 것 순서."""
    gone = [c for c in commit.changes if c.status == "D"]
    same_name = [c for c in gone if _name(c.path) == _name(added.path)]
    return next((c for c in same_name + gone if c.old == added.new), next(iter(same_name), None))


def _history(log: list[_Commit], path: str, blob: str) -> list[Version]:
    found = []
    for commit in log:
        change = next((c for c in commit.changes if c.path == path), None)
        if not change or change.status == "D":
            continue
        origin = _moved_from(commit, change) if change.status == "A" else None
        if not (origin and origin.old == change.new):
            found.append(Version(change.new, commit.sha, commit.date, commit.subject, path))
        if change.status == "A":
            if not origin:
                break
            path = origin.path
    # 병합에서 한쪽을 고른 경우, 지금 쓰는 내용부터 센다
    start = next((i for i, v in enumerate(found) if v.blob == blob), 0)
    return found[start:]


def _events(log: list[_Commit], branch: str) -> list[Event]:
    events = []
    for commit in log:
        used = set()
        for c in commit.changes:
            if c.status == "D":
                continue
            origin = _moved_from(commit, c) if c.status == "A" else None
            if origin:
                used.add(origin.path)
                if origin.old == c.new:
                    continue
            prev = origin.old if origin else (c.old if c.old != NONE else None)
            events.append(Event(commit.sha, commit.date, commit.subject, branch, c.path, "수정" if prev else "추가", c.new, prev))
        for c in commit.changes:
            if c.status == "D" and c.path not in used:
                events.append(Event(commit.sha, commit.date, commit.subject, branch, c.path, "삭제", None, c.old))
    return events


def _tree(repo, revision: str) -> dict[str, str]:
    files = {}
    for line in git(repo, "ls-tree", "-r", "-z", revision).split(b"\0"):
        meta, _, path = line.partition(b"\t")
        if path.lower().endswith(b".blend"):
            files[path.decode()] = meta.split()[2].decode()
    return files


def scan(repo: Path, default: str = "main") -> tuple[list[Entry], list[Event]]:
    main_log = _log(repo, ref(default))
    head = git(repo, "rev-parse", ref(default)).decode().strip()
    tree = _tree(repo, ref(default))
    entries = [Entry(p, default, True, head, _history(main_log, p, b)) for p, b in tree.items()]
    events = _events(main_log, default)
    in_main = {c.new for commit in main_log for c in commit.changes} | set(tree.values())
    seen_commits = {c.sha for c in main_log}
    seen = set()
    for branch in branches(repo, default)[1:]:
        if not git(repo, "merge-base", ref(default), ref(branch), check=False).strip():
            continue
        diff = git(repo, "diff", "--raw", "-z", "--no-abbrev", "--no-renames", f"{ref(default)}...{ref(branch)}", "--", BLENDS)
        changed = [c for c in _raw(diff.split(b"\0")) if c.status != "D" and c.new not in in_main and (c.path, c.new) not in seen]
        if changed:
            log = _log(repo, ref(branch))
            head = git(repo, "rev-parse", ref(branch)).decode().strip()
            for c in changed:
                seen.add((c.path, c.new))
                entries.append(Entry(c.path, branch, False, head, _history(log, c.path, c.new)))
        own = [c for c in _log(repo, f"{ref(default)}..{ref(branch)}") if c.sha not in seen_commits]
        seen_commits |= {c.sha for c in own}
        events += [e for e in _events(own, branch) if e.blob is None or e.blob not in in_main]
    events.sort(key=lambda e: e.date, reverse=True)
    return entries, events


def hidden_entries(entries: list[Entry], items: list[Item], error: str | None = None) -> list[Entry]:
    """숨긴 모델. 파일을 옮기고 표를 안 고쳤어도 계속 숨긴다.

    표가 망가졌으면 숨기려던 모델을 알 수 없으니, 마지막 표에 없는 모델도 모두 숨긴다.
    """
    if error and error != NO_TABLE:
        listed = {i.file for i in items if not i.hidden}
        unknown = [e for e in entries if nfc(e.path) not in listed]
    else:
        unknown = []
    files = {i.file for i in items if i.hidden and i.file}
    here = {nfc(e.path) for e in entries}
    lost = {_name(f) for f in files - here}
    return [e for e in entries if e in unknown or _name(e.path) in lost or files & {nfc(e.path), *(nfc(v.path) for v in e.versions)}]


def _hidden_before(repo, commit: str, path: str) -> bool:
    """그 커밋 직전의 표에서 숨긴 파일이었나. 표를 읽을 수 없으면 숨긴 것으로 본다."""
    blob = blob_at(repo, f"{commit}^", REGISTRY)
    if not blob:
        return False
    try:
        items = load(git(repo, "cat-file", "blob", blob).decode("utf-8-sig", "replace"))
    except RegistryError:
        return True
    return any(i.hidden and i.file == nfc(path) for i in items)


def without_deleted_hidden(repo, events: list[Event], shown: set[str]) -> list[Event]:
    """숨긴 채로 지운 모델의 기록을 뺀다. 지금 표에는 없으니 지울 때의 표를 본다.

    events는 최근 것부터. shown은 지금 보이는 모델의 내용으로, 같은 내용이라도 기록을 남긴다.
    """
    gone, blobs = set(), set()
    for i, e in enumerate(events):
        if e.action == "삭제" and _hidden_before(repo, e.commit, e.path):
            gone |= {j for j in range(i, len(events)) if events[j].path == e.path}
    while True:
        blobs |= {b for j in gone for b in (events[j].blob, events[j].prev_blob) if b} - shown
        more = {j for j, e in enumerate(events) if {e.blob, e.prev_blob} & blobs} - gone  # 옮기기 전 경로
        if not more:
            return [e for j, e in enumerate(events) if j not in gone]
        gone |= more


def registry_text(repo, default="main") -> tuple[str, str | None]:
    """main의 표. 잘못됐으면 마지막으로 올바랐던 표와 오류 문장."""
    commits = git(repo, "log", "--format=%H", ref(default), "--", REGISTRY).decode().split()
    error = None
    for commit in commits:
        blob = blob_at(repo, commit, REGISTRY)
        if not blob:
            error = error or f"{REGISTRY}이 지워져 마지막 표를 보여 줍니다."
            continue
        text = git(repo, "cat-file", "blob", blob).decode("utf-8-sig", "replace")
        try:
            load(text)
            return text, error
        except RegistryError as e:
            error = error or f"{REGISTRY} {e.line}번째 줄: {e.message}"
    return "", error or NO_TABLE


def load_registry(repo, default="main") -> tuple[list[Item], str | None]:
    text, error = registry_text(repo, default)
    return load(text), error
