import json
import shutil
import sys
from pathlib import Path

import pytest

from pipeline.run_convert import default_kind, plan, run

FAKE = [sys.executable, str(Path(__file__).parent / "fake_blender.py")]


def blend(id, **do):
    return json.dumps({"id": id, **do})


class Bench:
    def __init__(self, repo, root, monkeypatch):
        self.repo, self.assets, self.log = repo, root / "assets", root / "log.txt"
        monkeypatch.setenv("FAKE_LOG", str(self.log))
        self.assets.mkdir()

    def plan(self, **kw):
        return plan(self.repo.path, self.assets, **kw)

    def run(self, **kw):
        out = self.assets.parent / "out"
        shutil.rmtree(out, ignore_errors=True)
        failed = run(self.plan(), self.repo.path, self.assets, out, FAKE, **kw)
        for d in out.iterdir():
            if d.is_dir():
                shutil.rmtree(self.assets / d.name, ignore_errors=True)
                shutil.copytree(d, self.assets / d.name)
        return failed

    def meta(self, blob):
        return json.loads((self.assets / blob / "meta.json").read_text(encoding="utf-8"))

    def calls(self):
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()]


@pytest.fixture
def bench(git_repo, tmp_path, monkeypatch):
    return Bench(git_repo, tmp_path, monkeypatch)


def test_default_kind():
    assert default_kind("blender/예지관/객체/의자.blend") == "객체"
    assert default_kind("blender/예지관/전체 구조.blend") == "건물"
    assert default_kind("blender/예지관/강의실/방.blend") == "공간"


def test_plan_skips_done(bench):
    bench.repo.commit("첫", {"a.blend": blend(1)})
    assert [(j.path, j.images_only) for j in bench.plan()] == [("a.blend", False)]
    assert bench.run() == []
    assert bench.plan() == [] and len(bench.plan(force=True)) == 1
    meta = bench.meta(bench.repo.blob("a.blend"))
    assert meta["error"] is None and meta["converted_at"].endswith("Z") and meta["size_mb"] >= 0


def test_plan_texture_changed(bench):
    bench.repo.commit("첫", {"b/a.blend": blend(1, refs=["//../textures/t.png"]), "b/other.blend": blend(2), "textures/t.png": "1"})
    bench.run()
    assert bench.meta(bench.repo.blob("b/a.blend"))["deps"] == [{"ref": "//../textures/t.png", "sha": bench.repo.blob("textures/t.png")}]
    bench.repo.commit("텍스처", {"textures/t.png": "2"})
    assert [j.path for j in bench.plan()] == ["b/a.blend"]


def test_plan_moved_breaks_texture(bench):
    body = blend(1, refs=["//../textures/t.png"])
    bench.repo.commit("첫", {"b/a.blend": body, "textures/t.png": "1"})
    bench.run()
    bench.repo.commit("이동", {"b/c/a.blend": body}, delete=["b/a.blend"])
    assert [j.path for j in bench.plan()] == ["b/c/a.blend"]
    bench.run()
    assert bench.meta(bench.repo.blob("b/c/a.blend"))["deps"] == [{"ref": "//../textures/t.png", "sha": None}]
    assert bench.plan() == []


def test_plan_history_images_only(bench):
    bench.repo.commit("첫", {"a.blend": blend(1)})
    old = bench.repo.blob("a.blend")
    bench.repo.commit("둘", {"a.blend": blend(2)})
    jobs = bench.plan()
    assert [(j.blob == old, j.images_only, j.prev_blob) for j in jobs] == [(True, True, None), (False, False, old)]


def test_plan_head_wins(bench):
    bench.repo.commit("첫", {"a.blend": blend(1)})
    bench.repo.commit("둘", {"a.blend": blend(2), "copy.blend": blend(1)})
    jobs = bench.plan()
    assert sorted((j.path, j.images_only) for j in jobs) == [("a.blend", False), ("copy.blend", False)]


def test_plan_reverted_model_gets_glb(bench):
    bench.repo.commit("첫", {"a.blend": blend(1)})
    bench.repo.commit("둘", {"a.blend": blend(2)})
    bench.run()
    bench.repo.commit("되돌림", {"a.blend": blend(1)})
    assert [(j.path, j.images_only) for j in bench.plan()] == [("a.blend", False)]


def test_plan_kind_changed(bench):
    table = "예지관:\n  1F:\n    - {이름: 가, 상태: 완료, 파일: a.blend%s}\n"
    bench.repo.commit("첫", {"a.blend": blend(1), "진행상황.yml": table % ""})
    bench.run()
    bench.repo.commit("종류", {"진행상황.yml": table % ", 종류: 객체"})
    assert [j.kind for j in bench.plan()] == ["객체"]


def test_plan_converter_changed(bench, monkeypatch):
    bench.repo.commit("첫", {"a.blend": blend(1)})
    bench.repo.commit("둘", {"a.blend": blend(2)})
    bench.run()
    monkeypatch.setattr("pipeline.run_convert.VERSION", 999)
    assert len(bench.plan()) == 2


def test_plan_retry_limit(bench):
    bench.repo.commit("첫", {"a.blend": blend(1, say="펑")})
    assert bench.run() == ["a.blend"] and len(bench.plan()) == 1
    assert bench.run() == ["a.blend"] and bench.meta(bench.repo.blob("a.blend"))["attempts"] == 2
    assert bench.plan() == [] and len(bench.plan(force=True)) == 1


def test_plan_retries_failed_when_converter_changed(bench, monkeypatch):
    bench.repo.commit("첫", {"a.blend": blend(1, say="펑")})
    bench.run(), bench.run()
    assert bench.plan() == []
    monkeypatch.setattr("pipeline.run_convert.VERSION", 999)
    assert len(bench.plan()) == 1
    bench.run()
    assert bench.meta(bench.repo.blob("a.blend"))["attempts"] == 1
    bench.run()
    assert bench.plan() == []


def test_plan_broken_table_holds_unlisted(bench):
    """숨김을 적다가 표를 망가뜨려도, 표에 없는 새 모델을 공개하지 않는다."""
    table = "객체:\n  - {이름: 가, 상태: 완료, 파일: a.blend}\n"
    bench.repo.commit("첫", {"a.blend": blend(1), "진행상황.yml": table})
    bench.repo.commit("둘", {"b.blend": blend(2), "진행상황.yml": table + "  - {이름: 나, 상태: 완로, 파일: b.blend, 숨김: true}\n"})
    assert [j.path for j in bench.plan()] == ["a.blend"]


def test_plan_hidden_skipped(bench):
    bench.repo.commit("첫", {"a.blend": blend(1), "진행상황.yml": "객체:\n  - {이름: 가, 상태: 완료, 파일: a.blend, 숨김: true}\n"})
    bench.repo.commit("둘", {"a.blend": blend(2)})
    assert bench.plan() == []


def test_plan_deleted_skipped(bench):
    bench.repo.commit("첫", {"a.blend": blend(1)})
    bench.repo.commit("삭제", delete=["a.blend"])
    assert bench.plan() == []


def test_run_continues_after_failure(bench):
    bench.repo.commit("첫", {"a.blend": blend(1, say="C:\\Users\\secret 펑"), "b.blend": blend(2)})
    assert bench.run() == ["a.blend"]
    assert (bench.assets / bench.repo.blob("b.blend") / "top.webp").exists()
    error = bench.meta(bench.repo.blob("a.blend"))["error"]
    assert "Actions" in error and "secret" not in error
    assert (bench.assets.parent / "out/failed.txt").read_text(encoding="utf-8") == "a.blend\n"


@pytest.mark.parametrize("say,shown", [("표시할 메시가 없습니다", "표시할 메시가 없습니다"), ("ERROR Failed to read blend file 'x': 이유", "blend 파일을 열 수 없습니다")])
def test_run_explains_known_errors(bench, say, shown):
    bench.repo.commit("첫", {"a.blend": blend(1, say=say)})
    bench.run()
    assert shown in bench.meta(bench.repo.blob("a.blend"))["error"]


def test_run_timeout(bench):
    bench.repo.commit("첫", {"a.blend": blend(1, sleep=30)})
    assert bench.run(timeout=1) == ["a.blend"]
    assert bench.meta(bench.repo.blob("a.blend"))["error"].startswith("변환 시간 초과")


def test_failure_keeps_old_result(bench, monkeypatch):
    bench.repo.commit("첫", {"b/a.blend": blend(1, refs=["//../textures/t.png"]), "textures/t.png": "1"})
    bench.run()
    bench.repo.commit("텍스처", {"textures/t.png": "2"})
    out = bench.assets.parent / "o2"
    assert run(bench.plan(), bench.repo.path, bench.assets, out, [sys.executable, "-c", "raise SystemExit(1)"]) == ["b/a.blend"]
    made = out / bench.repo.blob("b/a.blend")
    meta = json.loads((made / "meta.json").read_text(encoding="utf-8"))
    assert (made / "top.webp").exists() and meta["images"] == ["top"] and meta["error"]


def test_run_fetches_missing_dep(bench):
    bench.repo.commit("첫", {"b/a.blend": blend(1, refs=["//그림/t.png"]), "b/그림/t.png": "1"})
    bench.run()
    assert bench.meta(bench.repo.blob("b/a.blend"))["deps"][0]["sha"] == bench.repo.blob("b/그림/t.png")
    assert len(bench.calls()) == 2


def test_run_fetches_what_linked_blend_needs(bench):
    bench.repo.commit("첫", {"b/a.blend": blend(1, refs=["//부품.blend"]), "b/부품.blend": blend(2, refs=["//그림/t.png"]), "b/그림/t.png": "1",
                            "진행상황.yml": "객체:\n  - {이름: 부품, 상태: 완료, 파일: b/부품.blend, 숨김: true}\n"})
    assert bench.run() == []
    head = bench.repo.blob("b/a.blend")
    assert [d["sha"] for d in bench.meta(head)["deps"]] == [bench.repo.blob("b/부품.blend"), bench.repo.blob("b/그림/t.png")]
    assert bench.calls()[-1]["lost"] == [] and bench.plan() == []


def test_camera_passed_from_previous(bench):
    bench.repo.commit("첫", {"a.blend": blend(1)})
    bench.repo.commit("둘", {"a.blend": blend(2)})
    bench.run()
    assert "--camera" in bench.calls()[1]["args"] and len(bench.calls()) == 2
    assert bench.meta(bench.repo.blob("a.blend"))["before"] is False


def test_before_rendered_when_size_changes(bench):
    bench.repo.commit("첫", {"a.blend": blend(1)})
    bench.repo.commit("둘", {"a.blend": blend(2, size=5)})
    bench.run()
    head = bench.repo.blob("a.blend")
    assert bench.meta(head)["before"] is True
    assert (bench.assets / head / "before.webp").read_text() == "1"


def test_big_glb_dropped(bench):
    bench.repo.commit("첫", {"a.blend": blend(1, glb=90_000_001)})
    assert bench.run() == []
    head = bench.repo.blob("a.blend")
    assert bench.meta(head)["glb"] is False and "90MB" in bench.meta(head)["glb_note"]
    assert not (bench.assets / head / "model.glb").exists() and bench.plan() == []
