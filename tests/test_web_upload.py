import copy
import json
from urllib.parse import quote, unquote

import pytest
from playwright.sync_api import expect

from site_fixture import DATA, UPLOAD, key, site_url, variant  # noqa: F401

ROOM = "예지관/2F/지구과학 강의실1"
PASSWORD = "팀 비밀번호 열두 자"
BLOB = "9" * 40
BLEND = {"name": "새 방.blend", "mimeType": "application/octet-stream", "buffer": b"BLENDER-v503 data"}


class FakeServer:
    """업로드 서버의 대답을 정해 둔다. states는 /status가 차례로 하는 대답이다."""

    def __init__(self, page):
        self.page, self.sent, self.states, self.uploads = page, [], [{"state": "waiting"}, {"state": "done", "blob": BLOB, "hidden": False}], 0
        self.delayed = False
        page.route(f"{UPLOAD}/**", self.answer)

    def answer(self, route):
        r = route.request
        path = r.url.removeprefix(UPLOAD).split("?")[0]
        reply = lambda code, body: route.fulfill(status=code, json=body, headers={"Access-Control-Allow-Origin": "*"})
        if r.method == "OPTIONS":
            return route.fulfill(status=204, headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "authorization, x-upload, content-type"})
        if unquote(r.headers["authorization"]) != f"Bearer {PASSWORD}":
            return reply(401, {"error": "비밀번호가 맞지 않습니다."})
        if path == "/check":
            self.sent.append(json.loads(unquote(r.headers["x-upload"])))
            return reply(200, {"ok": True})
        if path == "/upload":
            assert json.loads(unquote(r.headers["x-upload"])) == self.sent[-1]
            self.uploads += 1
            return reply(202, {"id": f"id{self.uploads}", "delayed": self.delayed})
        return reply(200, self.states.pop(0) if len(self.states) > 1 else self.states[0])

    def publish(self, **more):
        """자동 실행이 끝나 새 모델이 자료에 들어간 상태."""
        data = copy.deepcopy(DATA)
        made = variant(1, "blender/예지관/강의실/새 방.blend", **more)
        made["history"][0]["blob"] = BLOB
        data["unsorted"].append({"id": "예지관/2F/새 방", "name": "새 방", "status": "진행중", "missing": False, "variants": [made]})
        self.page.route("**/data.json*", lambda r: r.fulfill(json=data))


@pytest.fixture
def server(page, site_url):
    page.set_default_timeout(8_000)
    fake = FakeServer(page)
    page.goto(site_url)
    return fake


def fill_new(page, **more):
    page.get_by_role("button", name="새 모델 올리기").click()
    box = page.get_by_role("dialog")
    box.get_by_label("blend 파일").set_input_files(more.get("file", BLEND))
    box.get_by_label("건물").select_option("예지관")
    box.get_by_label("종류").select_option(more.get("kind", "강의실"))
    if more.get("kind") != "객체" and more.get("floor", True):
        box.get_by_label("층").select_option("5F")
    box.get_by_label("팀 비밀번호").fill(more.get("password", PASSWORD))
    return box


def go(box):
    box.get_by_role("button", name="올리기", exact=True).click()


def panel(page):
    return page.get_by_role("status", name="올린 파일")


def test_new_model_until_visible(page, server):
    box = fill_new(page)
    expect(box.get_by_label("이름")).to_have_value("새 방")  # 파일 이름에서 가져온다
    box.get_by_label("층").select_option("2F")
    go(box)
    expect(box).to_be_hidden()
    expect(panel(page)).to_contain_text("변환 중")
    assert server.sent == [{"mode": "new", "building": "예지관", "floor": "2F", "kind": "강의실", "name": "새 방", "status": "진행중", "hidden": False}]
    server.publish()
    expect(panel(page)).to_contain_text("반영됐습니다")
    panel(page).get_by_role("button", name="보기").click()
    expect(page.get_by_role("heading", name="새 방")).to_be_visible()


def test_object_has_no_floor(page, server):
    box = fill_new(page, kind="객체")
    expect(box.get_by_label("층")).to_be_hidden()
    box.get_by_label("종류").select_option("복도")
    expect(box.get_by_label("층")).to_be_visible()
    box.get_by_label("종류").select_option("객체")
    go(box)
    expect(panel(page)).to_contain_text("새 방")
    assert server.sent[0]["kind"] == "객체" and server.sent[0]["floor"] is None


def test_choices(page, server):
    box = fill_new(page)
    options = lambda name: box.get_by_label(name).locator("option:not([value=''])").all_inner_texts()
    assert options("종류") == ["강의실", "복도", "객체", "기타", "실험동"]
    assert options("층") == ["전체", "5F", "2F"]
    box.get_by_label("건물").select_option("우암관")
    assert options("층") == ["전체", "5F", "4F", "3F", "2F", "1F"]
    assert options("상태") == ["진행중", "완료"]


def test_place_must_be_chosen(page, server):
    """미리 골라져 있으면 엉뚱한 층에 올리기 쉽고, 웹에서는 옮길 수 없다."""
    page.get_by_role("button", name="새 모델 올리기").click()
    box = page.get_by_role("dialog")
    for label in ("건물", "종류", "층"):
        expect(box.get_by_label(label)).to_have_value("")
    page.keyboard.press("Escape")
    box = fill_new(page, floor=False)
    go(box)
    expect(box).to_be_visible()
    assert server.sent == []


def test_hidden_model(page, server):
    server.states = [{"state": "done", "blob": BLOB, "hidden": True}]
    box = fill_new(page)
    box.get_by_label("웹에 보이지 않게").check()
    go(box)
    expect(panel(page)).to_contain_text("숨긴 모델이라 웹에는 나오지 않습니다")
    assert server.sent[0]["hidden"] is True


def test_wrong_password_keeps_form(page, server):
    box = fill_new(page, password="틀림")
    go(box)
    expect(box.get_by_role("alert")).to_have_text("비밀번호가 맞지 않습니다.")
    expect(box.get_by_label("이름")).to_have_value("새 방")
    assert server.uploads == 0
    box.get_by_label("팀 비밀번호").fill(PASSWORD)
    go(box)
    expect(box).to_be_hidden()


def test_password_asked_once(page, server):
    go(fill_new(page))
    expect(panel(page)).to_be_visible()
    page.get_by_role("button", name="새 모델 올리기").click()
    expect(page.get_by_role("dialog").get_by_label("팀 비밀번호")).to_have_value(PASSWORD)


@pytest.mark.parametrize("name, data, reason", [
    ("방.zip", b"PK", ".blend 파일만"), ("방.blend1", b"BLENDER", ".blend 파일만"), ("방.blend", b"PK\x03\x04", "Blender 파일이 아닙니다"), ("방.blend", b"", "비어")])
def test_wrong_file(page, server, name, data, reason):
    box = fill_new(page, file={"name": name, "mimeType": "", "buffer": data})
    expect(box.get_by_role("alert")).to_contain_text(reason)
    go(box)
    expect(box).to_be_visible()
    assert server.sent == []


def test_size_limit(page, server):
    ask = lambda size: page.evaluate("""async size => (await import('./upload.js')).problem(
      { name: 'a.blend', size, slice: () => new Blob(['BLENDER-']) })""", size)
    assert "100MB" in ask(100_000_000) and ask(99_999_999) == ""


def test_no_file(page, server):
    page.get_by_role("button", name="새 모델 올리기").click()
    box = page.get_by_role("dialog")
    for label, value in (("건물", "예지관"), ("종류", "복도"), ("층", "2F")):
        box.get_by_label(label).select_option(value)
    box.get_by_label("이름").fill("방")
    box.get_by_label("팀 비밀번호").fill(PASSWORD)
    go(box)
    expect(box.get_by_role("alert")).to_contain_text("파일을 골라 주세요")


def test_refused_after_upload(page, server):
    server.states = [{"state": "failed", "reason": "'새 방'은(는) 이미 있습니다."}]
    go(fill_new(page))
    expect(panel(page)).to_contain_text("'새 방'은(는) 이미 있습니다.")
    panel(page).get_by_role("button", name="닫기").click()
    expect(panel(page)).to_be_hidden()


def test_conversion_failure(page, server):
    go(fill_new(page))
    server.publish(error="표시할 메시가 없습니다.")
    expect(panel(page)).to_contain_text("변환하지 못했습니다: 표시할 메시가 없습니다.")


def test_still_waiting_while_pending(page, server):
    server.publish(pending=True)
    go(fill_new(page))
    expect(panel(page)).to_contain_text("변환 중")
    page.wait_for_timeout(500)
    expect(panel(page)).not_to_contain_text("반영됐습니다")


def test_delayed(page, server):
    server.delayed, server.states = True, [{"state": "waiting"}]
    go(fill_new(page))
    expect(panel(page)).to_contain_text("늦어도 내일 새벽")


def drop(page, zone, name="아무 이름.blend", text="BLENDER-v503"):
    data = page.evaluate_handle("([name, text]) => { const d = new DataTransfer(); d.items.add(new File([text], name)); return d; }", [name, text])
    zone.dispatch_event("dragover", {"dataTransfer": data})
    zone.dispatch_event("drop", {"dataTransfer": data})


def test_new_version_by_drop(page, server, site_url):
    page.goto(f"{site_url}#/m/{quote(ROOM)}")
    form = page.get_by_role("form", name="고친 파일 올리기")
    drop(page, form.locator(".drop"))
    expect(form).to_contain_text("아무 이름.blend")
    form.get_by_label("팀 비밀번호").fill(PASSWORD)
    form.get_by_role("button", name="새 버전 올리기").click()
    expect(panel(page)).to_contain_text("지구과학 강의실1")
    assert server.sent == [{"mode": "replace", "branch": "main", "path": "blender/예지관/강의실/지구과학 강의실1.blend"}]


def test_new_version_on_branch(page, server, site_url):
    page.goto(f"{site_url}#/m/{quote(ROOM)}")
    page.get_by_label("버전").select_option(index=1)
    form = page.get_by_role("form", name="고친 파일 올리기")
    form.get_by_label("blend 파일").set_input_files(BLEND)
    form.get_by_label("팀 비밀번호").fill(PASSWORD)
    form.get_by_role("button", name="새 버전 올리기").click()
    expect(panel(page)).to_be_visible()
    assert server.sent[0]["branch"] == "feature/새 책상"


def test_drop_outside_does_not_leave_page(page, server):
    expect(page.get_by_role("button", name="새 모델 올리기")).to_be_visible()
    assert page.evaluate("""() => { const e = new DragEvent('drop', { cancelable: true, bubbles: true }); document.body.dispatchEvent(e); return e.defaultPrevented; }""")


def test_progress_survives_moving_around(page, server):
    server.states = [{"state": "waiting"}]
    go(fill_new(page))
    expect(panel(page)).to_be_visible()
    page.get_by_role("link", name="지구과학 강의실1").first.click()
    expect(page.get_by_role("link", name="목록으로")).to_be_visible()
    expect(panel(page)).to_contain_text("새 방")


def test_not_set_up_yet(page, site_url):
    page.route("**/config.js", lambda r: r.fulfill(content_type="text/javascript", body='export const UPLOAD = ""; export const POLL = 1;'))
    page.goto(site_url)
    expect(page.locator("[data-total]")).to_be_visible()
    expect(page.get_by_role("button", name="새 모델 올리기")).to_have_count(0)
    page.goto(f"{site_url}#/m/{quote(ROOM)}")
    expect(page.get_by_role("heading", name="정보")).to_be_visible()
    expect(page.get_by_role("form")).to_have_count(0)


def test_mobile(page, server):
    page.set_viewport_size({"width": 375, "height": 700})
    server.states = [{"state": "waiting"}]
    box = fill_new(page)
    assert box.evaluate("d => d.scrollWidth <= d.clientWidth")
    go(box)
    expect(panel(page)).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= 375
