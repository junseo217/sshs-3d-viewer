import json
import subprocess
from unicodedata import normalize

import pytest

from fake_github import BASE, TOKEN, FakeGitHub
from pipeline import receive as module
from pipeline.build_site import people
from pipeline.receive import GitHub, receive
from pipeline.registry import load
from pipeline.scan import registry_text, scan

TABLE = "예지관:\n  2F:\n    - 이름: 복도\n      상태: 진행중\n      파일: blender/예지관/복도/복도.blend\n    - 이름: 자습실\n      상태: 예정\n융합인재관:\n객체:\n"
NEW = {"mode": "new", "building": "예지관", "floor": "2F", "kind": "강의실", "name": "물리실", "status": "진행중", "hidden": False}
PATH = "blender/예지관/강의실/물리실.blend"
DATA = b"BLENDER-v503 new"


class World:
    """GitHub에 있는 저장소(bare)와, 자동 실행이 받는 부분 복제본, 받은 파일함."""

    def __init__(self, git_repo, tmp_path):
        self.origin, self.bare, self.repo, self.hub = git_repo, tmp_path / "bare.git", tmp_path / "clone", FakeGitHub()
        git_repo.commit("처음", {"진행상황.yml": TABLE, "blender/예지관/복도/복도.blend": b"BLENDER old", "사진/a.jpg": b"photo"})
        git_repo.commit("브랜치", {"blender/예지관/강의실/화학실.blend": b"BLENDER branch"}, branch="feature/새-방", create=True)
        git_repo.git("switch", "-q", "main")
        self.sh(tmp_path, "clone", "-q", "--bare", str(git_repo.path), str(self.bare))
        self.sh(self.bare, "config", "uploadpack.allowFilter", "true")
        self.sh(self.bare, "config", "uploadpack.allowAnySHA1InWant", "true")
        self.sh(tmp_path, "clone", "-q", "--filter=blob:none", "--no-checkout", self.bare.as_uri(), str(self.repo))
        self.sh(self.repo, "sparse-checkout", "set", ".github")  # 자동 실행과 같은 상태
        self.sh(self.repo, "checkout", "-q", "main")
        self.hub.open_inbox()

    def sh(self, cwd, *args):
        return subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=cwd, check=True, capture_output=True).stdout.decode().strip()

    def run(self):
        return receive(self.repo, GitHub("me/models", TOKEN, self.hub.url))

    def show(self, path, branch="main"):
        return subprocess.run(["git", "show", f"{branch}:{path}"], cwd=self.bare, capture_output=True).stdout

    def commits(self, branch="main"):
        return self.sh(self.bare, "log", "--format=%s", branch).splitlines()


@pytest.fixture
def world(git_repo, tmp_path):
    w = World(git_repo, tmp_path)
    yield w
    w.hub.close()


def test_new_model(world):
    world.hub.upload("a1", NEW, DATA)
    assert world.run()
    assert world.show(PATH) == DATA
    assert world.show("사진/a.jpg") == b"photo"
    text, error = registry_text(world.repo)
    assert error is None and [i.name for i in load(text)] == ["복도", "자습실", "물리실"]
    assert load(text)[2].file == PATH
    assert world.commits() == ["예지관 2F 물리실 올림", "처음"]
    assert world.hub.names == []
    result = world.hub.results["a1"]
    assert result["ok"] and result["blob"] == world.sh(world.bare, "rev-parse", f"main:{PATH}") and not result["hidden"]
    assert PATH in [e.path for e in scan(world.repo)[0]]  # 이어지는 변환이 바로 찾는다


def test_does_not_download_the_repository(world):
    world.hub.upload("a1", NEW, DATA)
    world.run()
    missing = world.sh(world.repo, "rev-list", "--objects", "--missing=print", "origin/main")
    photo = world.sh(world.bare, "rev-parse", "main:사진/a.jpg")
    assert f"?{photo}" in missing


def test_author_is_not_a_person(world):
    world.hub.upload("a1", NEW, DATA)
    world.run()
    assert sorted(people(world.repo)) == ["26000-작성자", "secret@example.com"]


def test_hidden_model_marked_in_same_commit(world):
    world.hub.upload("a1", {**NEW, "hidden": True}, DATA)
    world.run()
    assert "숨김: true" in world.show("진행상황.yml").decode()
    assert world.sh(world.bare, "show", "--name-only", "--format=", "main").splitlines() == [PATH, "진행상황.yml"]
    assert world.hub.results["a1"]["hidden"] is True


def test_object_goes_to_object_group(world):
    world.hub.upload("a1", {**NEW, "kind": "객체", "floor": "2F", "name": "의자"}, DATA)
    world.run()
    item = load(world.show("진행상황.yml").decode())[-1]
    assert (item.building, item.name, item.file) == (None, "의자", "blender/예지관/객체/의자.blend")


def test_new_version(world):
    world.hub.upload("a1", {"mode": "replace", "branch": "main", "path": "blender/예지관/복도/복도.blend"}, DATA)
    world.run()
    assert world.show("blender/예지관/복도/복도.blend") == DATA
    assert world.show("진행상황.yml").decode() == TABLE
    assert world.commits()[0] == "복도 새 버전 올림"


def test_new_version_on_branch(world):
    path = "blender/예지관/강의실/화학실.blend"
    world.hub.upload("a1", {"mode": "replace", "branch": "feature/새-방", "path": path}, DATA)
    world.run()
    assert world.show(path, "feature/새-방") == DATA and len(world.commits()) == 1


def test_same_file_again_is_not_a_commit(world):
    world.hub.upload("a1", {"mode": "replace", "branch": "main", "path": "blender/예지관/복도/복도.blend"}, b"BLENDER old")
    world.run()
    assert world.hub.results["a1"]["ok"] and len(world.commits()) == 1


def test_path_written_in_other_unicode_form(git_repo, tmp_path):
    path = normalize("NFD", "blender/예지관/복도/나눠쓴 방.blend")
    git_repo.commit("맥에서 올림", {path: b"BLENDER mac"})
    w = World(git_repo, tmp_path)
    w.hub.upload("a1", {"mode": "replace", "branch": "main", "path": normalize("NFC", path)}, DATA)
    w.hub.upload("a2", {**NEW, "kind": "복도", "name": "나눠쓴 방"}, DATA)
    w.run()
    assert w.show(path) == DATA
    assert "이미" in w.hub.results["a2"]["reason"]
    w.hub.close()


@pytest.mark.parametrize("meta, data, reason", [
    (NEW, b"PK\x03\x04 zip", "blend 파일이 아닙니다"),
    ({**NEW, "name": "../../x"}, DATA, "이름"),
    ({**NEW, "name": "a/b"}, DATA, "이름"),
    ({**NEW, "name": ".git"}, DATA, "이름"),
    ({**NEW, "name": "방."}, DATA, "이름"),
    ({**NEW, "name": "방\n숨김"}, DATA, "이름"),
    ({**NEW, "name": "가" * 61}, DATA, "이름"),
    ({**NEW, "name": 3}, DATA, "이름"),
    ({**NEW, "name": "26000-작성자 방"}, DATA, "팀원 이름"),
    ({**NEW, "kind": ".."}, DATA, "종류"),
    ({**NEW, "building": "없는관"}, DATA, "건물"),
    ({**NEW, "floor": "지하실/.."}, DATA, "층"),
    ({**NEW, "status": "끝"}, DATA, "상태"),
    ({**NEW, "hidden": "no"}, DATA, "공개"),
    ({**NEW, "name": "복도", "kind": "복도"}, DATA, "이미"),
    ({**NEW, "name": "복도"}, DATA, "이미"),
    ({"mode": "replace", "branch": "main", "path": "사진/a.jpg"}, DATA, "모델을 찾을 수 없습니다"),
    ({"mode": "replace", "branch": "main", "path": "blender/없음.blend"}, DATA, "모델을 찾을 수 없습니다"),
    ({"mode": "replace", "branch": "--all", "path": "blender/예지관/복도/복도.blend"}, DATA, "브랜치"),
    ({"mode": "delete"}, DATA, "올리기 정보"),
    ([], DATA, "올리기 정보"),
])
def test_refused(world, meta, data, reason):
    world.hub.upload("a1", meta, data)
    assert world.run()
    result = world.hub.results["a1"]
    assert not result["ok"] and reason in result["reason"]
    assert len(world.commits()) == 1 and world.hub.names == []


@pytest.mark.parametrize("data", [b"BLENDER17-01v0503", b"\x28\xb5\x2f\xfd zstd", b"\x1f\x8b gzip"])
def test_blend_kinds(world, data):
    world.hub.upload("a1", NEW, data)
    world.run()
    assert world.hub.results["a1"]["ok"]


def test_planned_model_is_filled(world):
    world.hub.upload("a1", {**NEW, "name": "자습실"}, DATA)
    world.run()
    item = load(world.show("진행상황.yml").decode())[1]
    assert (item.name, item.status, item.file) == ("자습실", "진행중", "blender/예지관/강의실/자습실.blend")


def test_already_hidden_in_table(world):
    """표에 숨김으로 적어 둔 모델은 양식에서 안 골라도 숨김이다. 화면이 끝없이 기다리지 않게 알려 준다."""
    table = TABLE.replace("상태: 예정", "상태: 예정\n      숨김: true").replace("blender/예지관/복도/복도.blend", "blender/예지관/복도/복도.blend\n      숨김: true")
    world.origin.commit("숨김", {"진행상황.yml": table})
    world.sh(world.origin.path, "push", "-q", str(world.bare), "main")
    world.hub.upload("a1", {**NEW, "name": "자습실"}, DATA)
    world.hub.upload("a2", {"mode": "replace", "branch": "main", "path": "blender/예지관/복도/복도.blend"}, DATA)
    world.run()
    assert [world.hub.results[k]["hidden"] for k in ("a1", "a2")] == [True, True]


def test_two_people_same_name(world):
    world.hub.upload("a1", NEW, DATA)
    world.hub.upload("a2", NEW, b"BLENDER other")
    world.hub.upload("a3", {**NEW, "name": "화학실2"}, b"BLENDER third")
    world.run()
    assert [world.hub.results[k]["ok"] for k in ("a1", "a2", "a3")] == [True, False, True]
    assert world.show(PATH) == DATA


def test_broken_table(world):
    world.origin.commit("오타", {"진행상황.yml": "예지관:\n  2F:\n    - 이름: 복도\n"})
    world.sh(world.origin.path, "push", "-q", str(world.bare), "main")
    world.hub.upload("a1", NEW, DATA)
    world.hub.upload("a2", {"mode": "replace", "branch": "main", "path": "blender/예지관/복도/복도.blend"}, DATA)
    world.run()
    assert "3번째 줄" in world.hub.results["a1"]["reason"]
    assert world.hub.results["a2"]["ok"]


def test_someone_pushes_meanwhile(world, monkeypatch):
    real, pushed = module.git, []

    def git(repo, *args, **more):
        if args[0] == "push" and not pushed:
            pushed.append(1)
            world.origin.commit("그 사이", {"메모.txt": "남의 작업"})
            world.sh(world.origin.path, "push", "-q", str(world.bare), "main")
        return real(repo, *args, **more)

    monkeypatch.setattr(module, "git", git)
    world.hub.upload("a1", NEW, DATA)
    world.run()
    assert world.commits() == ["예지관 2F 물리실 올림", "그 사이", "처음"]
    assert world.show("메모.txt").decode() == "남의 작업"


def test_interrupted_after_commit(world):
    """커밋한 뒤 결과를 적기 전에 끊기면, 다음 실행이 같은 업로드를 성공으로 적는다."""
    world.hub.upload("a1", NEW, DATA)
    world.hub.fail = {f"PATCH {BASE}/releases/7"}
    assert not world.run()
    world.hub.fail = set()
    assert world.run()
    assert world.hub.results["a1"]["ok"] and len(world.commits()) == 2 and world.hub.names == []


def test_interrupted_before_cleanup_does_not_undo_newer(world):
    path = "blender/예지관/복도/복도.blend"
    meta = {"mode": "replace", "branch": "main", "path": path}
    world.hub.upload("a1", meta, b"BLENDER 1")
    kept = dict(world.hub.files)
    world.run()
    world.hub.upload("a2", meta, b"BLENDER 2")
    world.run()
    world.hub.files.update(kept)  # a1이 지워지지 않고 남아 있던 상황
    world.run()
    assert world.show(path) == b"BLENDER 2" and world.hub.names == []


def test_unfinished_uploads(world):
    world.hub.put("b1.blend", DATA)  # 아직 올리는 중
    world.hub.put("b2.blend", b"", state="starter")
    world.hub.put("b3.blend", DATA, hours_ago=30)
    world.hub.put("b4.json", b"{}", hours_ago=30)
    assert world.run()
    assert world.hub.names == ["b1.blend", "b2.blend"] and world.hub.results == {}


def test_many_files(world):
    for n in range(120):
        world.hub.put(f"x{n}.blend", DATA)
    world.hub.upload("a1", NEW, DATA)
    world.run()
    assert world.hub.results["a1"]["ok"]


def test_one_download_failure_does_not_stop_others(world):
    world.hub.upload("a1", NEW, DATA)
    first = min(world.hub.files)
    world.hub.fail = {f"GET {BASE}/releases/assets/{first}"}
    world.hub.upload("a2", {**NEW, "name": "화학실2"}, DATA)
    assert not world.run()  # 다음 실행에서 다시 한다
    assert list(world.hub.results) == ["a2"] and world.hub.names == ["a1.blend", "a1.json"]


def test_results_are_limited(world):
    old = {f"o{n}": {"ok": True, "at": f"2026-01-01T00:{n // 60:02d}:{n % 60:02d}Z"} for n in range(150)}
    world.hub.open_inbox(json.dumps({"results": old}))
    world.hub.upload("a1", NEW, DATA)
    world.run()
    assert len(world.hub.results) == 100 and "a1" in world.hub.results and "o0" not in world.hub.results


def test_no_inbox_yet(world):
    world.hub.release = None
    assert world.run()
