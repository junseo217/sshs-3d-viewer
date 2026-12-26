"""처음부터 끝까지: 브라우저 → 업로드 서버(workerd) → 가짜 GitHub → 받기 → 진짜 Blender 변환 → 사이트 → 브라우저."""
import os
import subprocess
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest
from playwright.sync_api import expect

from fake_github import TOKEN
from pipeline.build_site import build
from pipeline.receive import GitHub, receive
from pipeline.run_convert import plan, run
from site_fixture import Quiet
from test_receive import World
from upload_server import PASSWORD, Server

BLENDER = os.environ.get("BLENDER")
HERE = Path(__file__).parent
pytestmark = [pytest.mark.skipif(not BLENDER, reason="BLENDER 환경 변수가 없습니다"), pytest.mark.xdist_group("flow")]


class Live:
    """공개된 사이트. 새로 만들 때마다 폴더를 바꿔 낀다."""

    def __init__(self, root: Path):
        self.root, self.n, self.now, live = root, 0, None, self

        class Handler(Quiet):
            def __init__(self, *args):
                super().__init__(*args, directory=str(live.now))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.origin = f"http://127.0.0.1:{self.server.server_port}"


def test_upload_reaches_the_site(page, git_repo, tmp_path):
    models = tmp_path / "models"
    subprocess.run([BLENDER, "-b", "--factory-startup", "--python-exit-code", "1", "-P", HERE / "make_fixture.py", "--", models], check=True, capture_output=True)
    world, live = World(git_repo, tmp_path), Live(tmp_path)
    server = Server(tmp_path / "upload", live.origin)
    server.hub.release = None  # 첫 업로드가 파일함을 만든다
    assets = tmp_path / "assets"
    assets.mkdir()

    def publish():
        """viewer.yml의 convert와 publish가 하는 일."""
        live.n += 1
        new, out = tmp_path / f"new{live.n}", tmp_path / f"site{live.n}"
        run(plan(world.repo, assets), world.repo, assets, new, [BLENDER, "-t", "4"])
        for made in [d for d in new.iterdir() if d.is_dir()]:
            made.rename(assets / made.name)
        assert build(world.repo, assets, HERE.parent / "web", out) == []
        (out / "config.js").write_text(f'export const UPLOAD = "{server.url}";\nexport const POLL = 1000;\n', encoding="utf-8")
        live.now = out

    def workflow():
        assert [d["event_type"] for d in server.hub.dispatched] == ["upload"]
        server.hub.dispatched.clear()
        assert receive(world.repo, GitHub("me/models", TOKEN, server.hub.url))
        assert server.hub.names == []
        publish()

    try:
        # 원래 있던 가짜 blend는 변환하지 않게 치운다
        world.origin.commit("비움", delete=["blender/예지관/복도/복도.blend"], files={"진행상황.yml": "예지관:\n  2F:\n"})
        world.sh(world.origin.path, "push", "-q", str(world.bare), "main", ":feature/새-방")
        world.sh(world.repo, "fetch", "-q", "--prune", "origin")
        publish()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: print("화면:", m.type, m.text))
        page.goto(live.origin)
        status = page.get_by_role("status", name="올린 파일")

        def new(name, file, hidden=False):
            page.get_by_role("button", name="새 모델 올리기").click()
            box = page.get_by_role("dialog")
            box.get_by_label("blend 파일").set_input_files(models / file)
            box.get_by_label("건물").select_option("예지관")
            box.get_by_label("종류").select_option("강의실")
            box.get_by_label("층").select_option("2F")
            box.get_by_label("이름").fill(name)
            if hidden:
                box.get_by_label("웹에 보이지 않게").check()
            box.get_by_label("팀 비밀번호").fill(PASSWORD)
            box.get_by_role("button", name="올리기", exact=True).click()
            expect(status).to_contain_text("순서를 기다리는 중")

        new("물리 실험실", "room.blend")
        workflow()
        expect(status).to_contain_text("반영됐습니다", timeout=15_000)
        status.get_by_role("button", name="보기").click()
        expect(page.get_by_role("heading", name="물리 실험실")).to_be_visible()
        expect(page.locator(".stage")).to_have_attribute("data-state", "ready", timeout=30_000)

        form = page.get_by_role("form", name="고친 파일 올리기")
        form.get_by_label("blend 파일").set_input_files(models / "tower.blend")
        form.get_by_label("팀 비밀번호").fill(PASSWORD)
        form.get_by_role("button", name="새 버전 올리기").click()
        expect(status).to_contain_text("순서를 기다리는 중")
        workflow()
        expect(status).to_contain_text("반영됐습니다", timeout=15_000)
        status.get_by_role("button", name="보기").click()
        expect(page.locator(".log li")).to_have_count(2)
        expect(page.locator(".compare")).to_be_visible()

        page.get_by_role("link", name="목록으로").click()
        new("비밀 창고", "big.blend", hidden=True)
        workflow()
        expect(status).to_contain_text("숨긴 모델이라 웹에는 나오지 않습니다", timeout=15_000)
        assert "비밀 창고" not in (live.now / "data.json").read_text(encoding="utf-8")
        assert "비밀 창고" in world.show("진행상황.yml").decode()
        assert world.commits()[:3] == ["예지관 2F 비밀 창고 올림", "물리 실험실 새 버전 올림", "예지관 2F 물리 실험실 올림"]
        assert errors == []
    finally:
        server.close()
        world.hub.close()
        live.server.shutdown()
