import json
from urllib.parse import quote, unquote

import pytest
from playwright.sync_api import expect

from site_fixture import DATA, key, site_url  # noqa: F401

ROOM = "예지관/2F/지구과학 강의실1"


def open_model(page, site_url, id):
    page.goto(f"{site_url}#/m/{quote(id)}")


def ready(page):
    expect(page.locator(".stage")).to_have_attribute("data-state", "ready", timeout=30_000)


def test_direct_link(page, site_url):
    open_model(page, site_url, ROOM)
    expect(page.get_by_role("heading", name="지구과학 강의실1")).to_be_visible()
    expect(page.locator("main")).to_contain_text("3,086,954")
    open_model(page, site_url, "예지관/2F/몰라")
    expect(page.locator("main")).to_contain_text("모델을 찾을 수 없습니다")
    expect(page.get_by_role("link", name="목록으로")).to_be_visible()


def test_glb_only_on_open(page, site_url):
    seen = []
    page.on("request", lambda r: seen.append(r.url) if ".glb" in r.url else None)
    page.goto(site_url)
    link = page.get_by_role("link", name="지구과학 강의실1").first
    expect(link).to_be_visible()
    assert seen == []
    link.click()
    ready(page)
    assert len(seen) == 1 and key(1) in seen[0]


def test_near_plane_follows_camera(page, site_url):
    """멀리서 볼 때 깊이가 뭉개지면 겹친 바닥 면이 줄무늬로 깜빡인다."""
    page.goto(site_url)
    far, inside = page.evaluate("""async () => {
      const { nearPlane } = await import("./viewer3d.js");
      const { Box3, Vector3 } = await import("three");
      const box = new Box3(new Vector3(-35, 0, -20), new Vector3(35, 9, 20));
      return [nearPlane(box, new Vector3(0, 0, 130)), nearPlane(box, new Vector3(0, 2, 0))];
    }""")
    assert 130 ** 2 / (far * 2 ** 24) < 0.001 and far < 110
    assert 0 < inside < 0.1


def test_cut_slider(page, site_url):
    open_model(page, site_url, ROOM)
    ready(page)
    canvas, cut = page.locator(".stage canvas"), page.get_by_label("천장 자르기")
    expect(cut).to_have_value("80")
    before = canvas.screenshot()
    cut.fill("30")
    page.wait_for_timeout(300)
    assert canvas.screenshot() != before


def test_object_starts_uncut(page, site_url):
    open_model(page, site_url, "객체/깨진 의자")
    expect(page.get_by_label("천장 자르기")).to_have_value("100")


def test_cut_starts_like_photo(page, site_url):
    """사진과 같은 높이에서 잘린 채로 열린다."""
    page.route("**/data.json*", lambda r: r.fulfill(json=json.loads(json.dumps(DATA).replace('"cut_z": 2.379999999701977', '"cut_z": 1.45'))))
    open_model(page, site_url, ROOM)
    expect(page.get_by_label("천장 자르기")).to_have_value("50")


def test_fallback_404(page, site_url):
    open_model(page, site_url, "객체/깨진 의자")
    expect(page.locator(".stage")).to_have_attribute("data-state", "failed", timeout=30_000)
    expect(page.locator(".stage img")).to_be_visible()
    expect(page.locator(".stage")).to_contain_text("3D를 열지 못해 사진을 보여 줍니다")


def test_fallback_no_webgl(page, site_url):
    page.add_init_script("HTMLCanvasElement.prototype.getContext = () => null")
    open_model(page, site_url, ROOM)
    expect(page.locator(".stage")).to_have_attribute("data-state", "failed", timeout=30_000)
    expect(page.locator(".stage img")).to_be_visible()


def test_notes(page, site_url):
    open_model(page, site_url, "예지관/2F/큰 방")
    expect(page.locator("main")).to_contain_text("3D 파일이 90MB를 넘어 사진만 보여 줍니다.")
    expect(page.locator("main")).to_contain_text("나무.png")
    open_model(page, site_url, "예지관/2F/망가진 방")
    expect(page.locator("main")).to_contain_text("표시할 메시가 없습니다.")
    open_model(page, site_url, "예지관/2F/자습실")
    expect(page.locator("main")).to_contain_text("아직 올라온 모델이 없습니다")


def test_compare_with_keyboard(page, site_url):
    open_model(page, site_url, ROOM)
    slider = page.get_by_label("이전과 이후 비교")
    slider.focus()
    before = page.locator(".compare").get_attribute("style")
    page.keyboard.press("ArrowRight")
    assert page.locator(".compare").get_attribute("style") != before


def test_photos(page, site_url):
    open_model(page, site_url, ROOM)
    page.get_by_role("button", name="실내 사진").click()
    expect(page.locator(".stage img")).to_be_visible()
    assert "/cam.webp" in page.locator(".stage img").get_attribute("src")


def test_variants(page, site_url):
    open_model(page, site_url, ROOM)
    page.get_by_label("버전").select_option(label="feature/새 책상 (아직 합치지 않음)")
    expect(page.locator(".stage")).to_have_attribute("data-key", key(3))


def test_upload_new_version(page, site_url):
    open_model(page, site_url, ROOM)
    link = page.get_by_role("link", name="새 버전 올리기")
    assert unquote(link.get_attribute("href")).endswith("/upload/main/blender/예지관/강의실")
    expect(page.locator("main")).to_contain_text("같은 이름으로 올려야 새 버전이 됩니다")
    expect(page.get_by_role("button", name="파일 이름 복사")).to_be_visible()
    big = page.get_by_text("25MB가 넘으면 git push나 GitHub Desktop으로 올려 주세요.")
    expect(big).to_be_hidden()
    page.get_by_label("버전").select_option(index=1)
    expect(big).to_be_visible()


def test_leaving_stops_viewer(page, site_url):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    open_model(page, site_url, ROOM)
    page.get_by_role("link", name="목록으로").click()
    expect(page.locator("[data-total]")).to_be_visible()
    page.wait_for_timeout(1500)
    assert page.locator("canvas").count() == 0 and errors == []


@pytest.mark.parametrize("width", [375, 1280])
def test_no_sideways_scroll(page, site_url, width):
    page.set_viewport_size({"width": width, "height": 800})
    open_model(page, site_url, ROOM)
    expect(page.get_by_role("heading", name="지구과학 강의실1")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= width
