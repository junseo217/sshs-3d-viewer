from playwright.sync_api import expect

from site_fixture import DATA, site_url  # noqa: F401


def card(page, name):
    return page.locator(".card", has=page.get_by_text(name, exact=True))


def test_list(page, site_url):
    page.goto(site_url)
    expect(page.locator("[data-total]")).to_have_text("완료 3 / 전체 12")
    expect(page.get_by_role("navigation")).to_contain_text("예지관의행관우암관객체미분류")
    expect(card(page, "지구과학 강의실1")).to_contain_text("완료")
    expect(card(page, "자습실")).to_contain_text("예정")
    expect(page.locator(".floor", has_text="5F")).to_contain_text("아직 없음")
    expect(page.locator("section", has=page.get_by_role("heading", name="우암관"))).to_contain_text("아직 없음")


def test_filter(page, site_url):
    page.goto(site_url)
    page.get_by_role("navigation").get_by_role("button", name="의행관").click()
    expect(page.get_by_role("heading", name="의행관")).to_be_visible()
    expect(page.get_by_role("heading", name="예지관")).to_be_hidden()
    page.get_by_role("navigation").get_by_role("button", name="전체").click()
    expect(page.get_by_role("heading", name="예지관")).to_be_visible()


def test_badges(page, site_url):
    page.goto(site_url)
    expect(card(page, "3층")).to_contain_text("아직 합치지 않음")
    expect(card(page, "망가진 방")).to_contain_text("변환 실패")
    expect(card(page, "없는 방")).to_contain_text("파일을 찾을 수 없음")
    expect(card(page, "<b>이름.blend")).to_contain_text("변환 대기")


def test_events_compare(page, site_url):
    page.goto(site_url)
    event = page.locator(".event", has_text="지구과학 강의실1")
    expect(event.get_by_alt_text("이전")).to_be_visible()
    expect(event.get_by_alt_text("이후")).to_be_visible()
    expect(page.locator(".event", has_text="옛 모델")).to_contain_text("삭제")


def test_registry_error(page, site_url):
    page.route("**/data.json*", lambda r: r.fulfill(json={**DATA, "registry_error": "진행상황.yml 3번째 줄: 이름이 없습니다."}))
    page.goto(site_url)
    expect(page.get_by_role("alert")).to_contain_text("진행상황.yml 3번째 줄")


def test_data_failure_explained(page, site_url):
    page.route("**/data.json*", lambda r: r.fulfill(status=404))
    page.goto(site_url)
    expect(page.get_by_role("alert")).to_contain_text("자료를 불러오지 못했습니다")


def test_mobile(page, site_url):
    page.set_viewport_size({"width": 375, "height": 800})
    page.goto(site_url)
    expect(card(page, "지구과학 강의실1")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth") <= 375


def test_no_outside_requests(page, site_url):
    seen = []
    page.on("request", lambda r: seen.append(r.url))
    page.goto(site_url)
    expect(card(page, "지구과학 강의실1")).to_be_visible()
    assert all(u.startswith((site_url, "data:", "blob:")) for u in seen), seen
