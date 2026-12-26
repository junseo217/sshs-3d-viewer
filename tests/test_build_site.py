import json
import struct
from pathlib import Path

import pytest

from pipeline.build_site import BOT, build, check_public

DONE = {"kind": "공간", "converted_at": "2026-01-01T00:00:00Z", "attempts": 0, "error": None, "deps": [],
        "stats": {"objects": 1, "triangles": 12, "size_m": [1, 1, 1]}, "camera": {}, "camera_reused": False,
        "images": ["top"], "glb": True, "glb_note": None, "before": False, "size_mb": 1.5}


def glb(js):
    text = json.dumps(js, ensure_ascii=False).encode()
    text += b" " * (-len(text) % 4)
    return struct.pack("<4sII", b"glTF", 2, 20 + len(text)) + struct.pack("<I4s", len(text), b"JSON") + text


class Site:
    def __init__(self, repo, root):
        self.repo, self.assets, self.web, self.out = repo, root / "assets", root / "web", root / "site"
        self.assets.mkdir()
        self.web.mkdir()
        (self.web / "index.html").write_text("<!doctype html>", encoding="utf-8")

    def asset(self, blob, **meta):
        d = self.assets / blob
        d.mkdir()
        m = {**DONE, **meta}
        (d / "meta.json").write_text(json.dumps(m), encoding="utf-8")
        for name in m["images"]:
            (d / f"{name}.webp").write_text("그림")
        if m["glb"]:
            (d / "model.glb").write_bytes(glb({"asset": {}}))
        if m["before"]:
            (d / "before.webp").write_text("전")

    def build(self):
        problems = build(self.repo.path, self.assets, self.web, self.out)
        assert problems == []
        return json.loads((self.out / "data.json").read_text(encoding="utf-8"))


@pytest.fixture
def site(git_repo, tmp_path):
    return Site(git_repo, tmp_path)


def test_counts_and_structure(site):
    site.repo.commit("첫", {"a.blend": "1", "b.blend": "2", "c.blend": "3", "진행상황.yml": (
        "예지관:\n  5F:\n  2F:\n    - {이름: 가, 상태: 완료, 파일: a.blend}\n    - {이름: 나, 상태: 예정}\n"
        "우암관:\n객체:\n  - {이름: 다, 상태: 완료, 파일: b.blend, 숨김: true}\n")})
    data = site.build()
    assert (data["done"], data["total"]) == (1, 2)
    assert [b["name"] for b in data["buildings"]] == ["예지관", "우암관"]
    assert [(f["name"], [i["name"] for i in f["items"]]) for f in data["buildings"][0]["floors"]] == [("5F", []), ("2F", ["가", "나"])]
    assert data["buildings"][0]["floors"][1]["items"][0]["id"] == "예지관/2F/가"
    assert [i["id"] for i in data["unsorted"]] == ["파일/c.blend"] and data["registry_error"] is None


def test_broken_table_holds_unlisted(site):
    table = "객체:\n  - {이름: 가, 상태: 완료, 파일: a.blend}\n"
    site.repo.commit("첫", {"a.blend": "1", "진행상황.yml": table})
    site.repo.commit("둘", {"비밀.blend": "2", "진행상황.yml": table + "  - {이름: 나, 상태: 완로, 파일: 비밀.blend, 숨김: true}\n"})
    site.asset(site.repo.blob("비밀.blend"))
    data = site.build()
    assert data["unsorted"] == [] and [i["name"] for i in data["objects"]] == ["가"]
    assert "비밀" not in json.dumps(data, ensure_ascii=False) and not (site.out / "assets" / site.repo.blob("비밀.blend")).exists()
    assert "3번째 줄" in data["registry_error"] and "표에 없는 모델은 숨깁니다" in data["registry_error"]


def test_missing_file(site):
    site.repo.commit("첫", {"진행상황.yml": "객체:\n  - {이름: 가, 상태: 진행중, 파일: 없음.blend}\n"})
    item = site.build()["objects"][0]
    assert item["missing"] is True and item["variants"] == []


def test_variant_fields(site):
    site.repo.commit("옛 커밋", {"b/a.blend": "1"})
    old = site.repo.blob("b/a.blend")
    site.repo.commit("새 커밋", {"b/a.blend": "2"})
    new = site.repo.blob("b/a.blend")
    site.asset(old, glb=False)
    site.asset(new, before=True, deps=[{"ref": "//x/나무.png", "sha": None}, {"ref": "//y.png", "sha": "1" * 40}])
    data = site.build()
    v = data["unsorted"][0]["variants"][0]
    assert (v["key"], v["path"], v["branch"], v["merged"], v["size_mb"]) == (new, "b/a.blend", "main", True, 1.5)
    assert v["images"] == ["top"] and v["glb"] is True and v["missing_textures"] == ["나무.png"] and v["rev"]
    rev = "?v=2026-01-01T00:00:00Z"
    assert [(h["subject"], h["image"], h["prev_image"]) for h in v["history"]] == [
        ("새 커밋", f"assets/{new}/top.webp{rev}", f"assets/{new}/before.webp{rev}"), ("옛 커밋", f"assets/{old}/top.webp{rev}", None)]
    e = data["events"][0]
    assert (e["action"], e["name"], e["item_id"], e["image"], e["prev_image"]) == (
        "수정", "a", "파일/b/a.blend", f"assets/{new}/top.webp{rev}", f"assets/{new}/before.webp{rev}")


def test_variants_main_first(site):
    site.repo.commit("첫", {"a.blend": "1"})
    site.repo.commit("가지", {"a.blend": "2"}, branch="a-feature", create=True)
    item = site.build()["unsorted"][0]
    assert [(v["branch"], v["merged"]) for v in item["variants"]] == [("main", True), ("a-feature", False)]


def test_unconverted_has_no_images(site):
    site.repo.commit("첫", {"a.blend": "1"})
    v = site.build()["unsorted"][0]["variants"][0]
    assert v["images"] == [] and v["glb"] is False and v["error"] is None and v["pending"] is True


def test_failed_keeps_previous(site):
    site.repo.commit("첫", {"a.blend": "1"})
    old = site.repo.blob("a.blend")
    site.asset(old, glb=False)
    site.repo.commit("둘", {"a.blend": "2"})
    site.asset(site.repo.blob("a.blend"), images=[], glb=False, error="표시할 메시가 없습니다.")
    v = site.build()["unsorted"][0]["variants"][0]
    assert v["error"] == "표시할 메시가 없습니다." and v["images"] == ["top"] and v["key"] == old and v["from_previous"] is True


def test_hidden_gone(site):
    site.repo.commit("첫", {"비밀/몰래.blend": "1", "a.blend": "2"})
    hidden = [site.repo.blob("비밀/몰래.blend")]
    site.repo.commit("표", {"비밀/몰래.blend": "3", "진행상황.yml": "객체:\n  - {이름: 비밀방, 상태: 완료, 파일: 비밀/몰래.blend, 숨김: true}\n"})
    hidden.append(site.repo.blob("비밀/몰래.blend"))
    for b in hidden:
        site.asset(b)
    site.asset(site.repo.blob("a.blend"))
    site.build()
    files = [p for p in site.out.rglob("*") if p.is_file()]
    text = "".join(map(str, files)) + "".join(p.read_text(encoding="utf-8", errors="replace") for p in files)
    assert not any(s in text for s in ["몰래", "비밀방", *hidden])


def test_events_of_hidden_old_path_gone(site):
    site.repo.commit("첫", {"옛이름/몰래.blend": "1"})
    site.repo.commit("옮김", {"새/몰래.blend": "22222", "진행상황.yml": "객체:\n  - {이름: 비, 상태: 완료, 파일: 새/몰래.blend, 숨김: true}\n"}, delete=["옛이름/몰래.blend"])
    assert site.build()["events"] == []


def test_prune(site):
    site.repo.commit("첫", {"a.blend": "1"})
    site.asset(site.repo.blob("a.blend"))
    site.asset("f" * 40)
    site.build()
    assert [d.name for d in (site.out / "assets").iterdir()] == [site.repo.blob("a.blend")]


def test_author_removed_from_subject_and_branch(site):
    site.repo.commit("첫", {"x.txt": "1"})
    site.repo.commit("Merge pull request #1 from 26000-작성자/b", {"a.blend": "1"}, branch="26000-작성자-patch-1", create=True)
    data = site.build()
    v = data["unsorted"][0]["variants"][0]
    assert data["events"][0]["subject"] == "Merge pull request #1 from (팀원)/b"
    assert v["branch"] == "(팀원)-patch-1" and v["uploadable"] is False


def test_hidden_model_moved_stays_hidden(site):
    table = "객체:\n  - {이름: 비, 상태: 완료, 파일: 가/몰래.blend, 숨김: true}\n"
    site.repo.commit("첫", {"가/몰래.blend": "1", "진행상황.yml": table})
    site.repo.commit("옮김", {"나/새이름.blend": "1"}, delete=["가/몰래.blend"])
    data = site.build()
    assert data["unsorted"] == [] and data["events"] == []


HIDE = "객체:\n  - {이름: 비, 상태: 완료, 파일: 몰래.blend, 숨김: true}\n"
EMPTY = "객체:\n"


def names(data):
    return [(e["action"], e["name"]) for e in data["events"]]


def test_deleted_hidden_model_leaves_no_trace(site):
    """파일과 표의 줄을 함께 지워도 숨겼던 이름과 커밋 제목이 드러나지 않는다."""
    site.repo.commit("첫", {"옛/몰래.blend": "0", "공개.blend": "9"})
    site.repo.commit("옮기고 숨김", {"몰래.blend": "1", "진행상황.yml": HIDE}, delete=["옛/몰래.blend"])
    site.repo.commit("고침", {"몰래.blend": "2"})
    site.repo.commit("지움", {"진행상황.yml": EMPTY}, delete=["몰래.blend"])
    assert names(site.build()) == [("추가", "공개")]


def test_deleted_hidden_model_when_table_was_broken(site):
    site.repo.commit("첫", {"몰래.blend": "1", "진행상황.yml": "객체:\n  - {이름: 비, 상태: 완로, 파일: 몰래.blend, 숨김: true}\n"})
    site.repo.commit("지움", {"진행상황.yml": EMPTY}, delete=["몰래.blend"])
    assert names(site.build()) == []


def test_deleted_public_model_still_listed(site):
    site.repo.commit("첫", {"공개.blend": "1", "진행상황.yml": HIDE})
    site.repo.commit("지움", {"진행상황.yml": EMPTY}, delete=["공개.blend"])
    assert names(site.build()) == [("삭제", "공개"), ("추가", "공개")]


def test_new_public_model_at_a_deleted_hidden_path(site):
    site.repo.commit("숨김", {"몰래.blend": "1", "진행상황.yml": HIDE})
    site.repo.commit("지움", {"진행상황.yml": EMPTY}, delete=["몰래.blend"])
    site.repo.commit("새로", {"몰래.blend": "2"})
    assert [e["subject"] for e in site.build()["events"]] == ["새로"]


def test_public_copy_of_a_deleted_hidden_model_keeps_its_events(site):
    site.repo.commit("숨김", {"몰래.blend": "1", "진행상황.yml": HIDE})
    site.repo.commit("복사", {"공개.blend": "1"})
    site.repo.commit("지움", {"진행상황.yml": EMPTY}, delete=["몰래.blend"])
    assert names(site.build()) == [("추가", "공개")]


def test_hidden_kept_when_table_deleted(site):
    site.repo.commit("첫", {"몰래.blend": "1", "진행상황.yml": "객체:\n  - {이름: 비, 상태: 완료, 파일: 몰래.blend, 숨김: true}\n"})
    site.repo.commit("표 삭제", delete=["진행상황.yml"])
    data = site.build()
    assert data["unsorted"] == [] and "진행상황.yml" in data["registry_error"]


def test_leak_stops_build(site):
    site.repo.commit("첫", {"26000-작성자.blend": "1"})
    problems = build(site.repo.path, site.assets, site.web, site.out)
    assert any("26000-작성자" in p for p in problems)


@pytest.mark.parametrize("name,body,word", [
    ("data.json", b'{"x": "someone@school.kr"}', "이메일"),
    ("data.json", r'{"x": "C:\\Users\\kim"}'.encode(), "PC 경로"),
    ("a.html", b"/home/runner/x", "PC 경로"),
    ("a.blend", b"x", "허용하지 않는 파일"),
    ("사진.jpg", b"x", "허용하지 않는 파일"),
    ("t.webp", b"RIFF....WEBP File /home/runner/work/a.blend", "PC 경로"),
    ("m.glb", glb({"images": [{"name": "C:\\Users\\kim\\a.png"}]}), "PC 경로"),
    ("m.glb", glb({"nodes": [{"name": "26000-작성자"}]}), "26000-작성자"),
])
def test_check_public_finds(tmp_path, name, body, word):
    (tmp_path / name).write_bytes(body)
    assert any(word in p for p in check_public(tmp_path, ["26000-작성자"]))


def test_common_word_as_author_name(tmp_path):
    """작성자 이름이 'main'이나 'kim' 같은 흔한 글자여도 화면 파일 때문에 멈추지 않는다."""
    (tmp_path / "index.html").write_text("<main>kim</main>", encoding="utf-8")
    assert check_public(tmp_path, ["main", "kim"]) == []


def test_check_public_allows_normal(tmp_path):
    (tmp_path / "data.json").write_text('{"path": "blender/a.blend", "url": "https://github.com/x/y"}', encoding="utf-8")
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor/lib.js").write_text("// contact: author@example.org", encoding="utf-8")
    (tmp_path / ".nojekyll").write_text("")
    assert check_public(tmp_path, ["26000-작성자"]) == []


def test_history_has_file_ids(site):
    """화면이 방금 올린 파일이 반영됐는지 알아보는 데 쓴다."""
    site.repo.commit("첫", {"a.blend": "1"})
    site.repo.commit("둘", {"a.blend": "2"})
    v = site.build()["unsorted"][0]["variants"][0]
    assert [h["blob"] for h in v["history"]] == [site.repo.blob("a.blend"), site.repo.blob("a.blend", "HEAD~1")]


def test_kinds(site):
    site.repo.commit("첫", {"blender/예지관/복도/a.blend": "1", "blender/의행관/복도/b.blend": "2", "blender/예지관/c.blend": "3", "메타버스/blender/d.blend": "4"})
    assert site.build()["kinds"] == ["복도"]


def test_web_uploads_are_not_a_person(site):
    """웹에서 올린 커밋의 작성자 이름이 자료에 나와도 사이트가 멈추지 않는다."""
    site.repo.commit("첫", {"sshs-3d-viewer.blend": "1"})
    site.repo.git("-c", "user.name=x", "commit", "-q", "--allow-empty", "-m", "올림", GIT_AUTHOR_NAME=BOT[0], GIT_AUTHOR_EMAIL=BOT[1])
    site.repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    assert site.build()["unsorted"][0]["name"] == "sshs-3d-viewer"
