from unicodedata import normalize

import pytest

from pipeline.registry import Item, RegistryError, add, buildings, load


def test_load():
    a, b, c = load(
        "예지관:\n  2F:\n    - {이름: 강의실1, 상태: 완료, 파일: blender/a.blend}\n"
        "    - {이름: 자습실, 상태: 예정}\n객체:\n  - {이름: 의자, 상태: 진행중, 파일: b.blend, 숨김: true}\n"
    )
    assert (a.building, a.floor, a.name, a.status, a.file) == ("예지관", "2F", "강의실1", "완료", "blender/a.blend")
    assert b.file is None and b.hidden is False
    assert c.building is None and c.floor is None and c.hidden is True


@pytest.mark.parametrize("text,line,word", [
    ("예지관:\n  2F:\n    - {이름: 가, 상태: 다됨}\n", 3, "예정, 진행중, 완료"),
    ("예지관:\n  2F:\n    - {상태: 완료}\n", 3, "이름"),
    ("예지관:\n  2F: [\n", 3, "형식"),
    ("예지관:\n  2F: 완료\n", 2, "형식"),
    ("객체:\n  - {이름: 가, 상태: 완료}\n  - {이름: 가, 상태: 예정}\n", 3, "두 번"),
    # 오타 난 '숨김'을 무시하면 감추려던 모델이 공개된다
    ("객체:\n  - {이름: 가, 상태: 완료, 숨긴: true}\n", 2, "숨긴"),
    ("객체:\n  - {이름: 가, 상태: 완료, 숨김: 네}\n", 2, "true"),
    ("객체:\n  - {이름: 가, 상태: 완료, 종류: 방}\n", 2, "공간, 객체, 건물"),
])
def test_error_line(text, line, word):
    with pytest.raises(RegistryError) as e:
        load(text)
    assert e.value.line == line and word in e.value.message


def test_empty():
    assert load("예지관:\n  5F:\n") == [] and load("") == [] and load("우암관:\n") == []


def test_nfd_file():
    text = normalize("NFD", "객체:\n  - {이름: 가, 상태: 완료, 파일: 가.blend}\n")
    assert load(text)[0].file == normalize("NFC", "가.blend")


def test_buildings_keep_empty_ones():
    from pipeline.registry import buildings
    assert buildings("예지관:\n  5F:\n  2F:\n    - {이름: 가, 상태: 예정}\n우암관:\n객체:\n") == {"예지관": ["5F", "2F"], "우암관": []}


# ---------- 웹에서 올린 모델 적기 ----------

TABLE = """# 안내
예지관:
  전체:
    - 이름: 전체 구조
      상태: 진행중
      파일: a.blend
  5F:
  2F:
    # 2층 메모
    - 이름: 복도
      상태: 진행중   # 거의 끝
      파일: b.blend

    - 이름: 자습실
      상태: 예정

융합인재관:

객체:
  - 이름: 의자
    상태: 완료
    파일: c.blend
"""


def added(text, *args, **more):
    new = add(text, *args, **more)
    kept = [i for i in load(new) if i in load(text)]
    return new, [i for i in load(new) if i not in kept]


def test_add_after_last_item():
    new, items = added(TABLE, "예지관", "전체", "옥상", "완료", "d.blend")
    assert items == [Item("예지관", "전체", "옥상", "완료", "d.blend")]
    assert new == TABLE.replace("파일: a.blend\n", "파일: a.blend\n    - 이름: 옥상\n      상태: 완료\n      파일: d.blend\n")


def test_add_to_empty_floor_building_and_objects():
    _, items = added(TABLE, "예지관", "5F", "실험실", "진행중", "d.blend", hidden=True)
    assert items == [Item("예지관", "5F", "실험실", "진행중", "d.blend", True)]
    _, items = added(TABLE, "융합인재관", "3F", "로비", "진행중", "d.blend")
    assert items == [Item("융합인재관", "3F", "로비", "진행중", "d.blend")]
    new, items = added(TABLE, "예지관", "1F", "로비", "진행중", "d.blend")
    assert items == [Item("예지관", "1F", "로비", "진행중", "d.blend")]
    assert buildings(new)["예지관"] == ["전체", "5F", "2F", "1F"]
    _, items = added(TABLE.rstrip("\n"), None, None, "책상", "진행중", "d.blend")
    assert items == [Item(None, None, "책상", "진행중", "d.blend")]
    _, items = added("예지관:\n", None, None, "책상", "진행중", "d.blend")
    assert items == [Item(None, None, "책상", "진행중", "d.blend")]


def test_add_fills_planned_item():
    new, items = added(TABLE, "예지관", "2F", "자습실", "진행중", "d.blend")
    assert items == [Item("예지관", "2F", "자습실", "진행중", "d.blend")]
    assert len(load(new)) == len(load(TABLE)) and "# 거의 끝" in new and "# 2층 메모" in new
    hidden = TABLE.replace("상태: 예정", "상태: 예정\n      숨김: true")
    assert added(hidden, "예지관", "2F", "자습실", "진행중", "d.blend")[1][0].hidden


def test_add_refuses():
    with pytest.raises(ValueError, match="이미"):
        add(TABLE, "예지관", "2F", "복도", "진행중", "d.blend")
    with pytest.raises(ValueError, match="건물"):
        add(TABLE, "없는관", "2F", "복도", "진행중", "d.blend")
    with pytest.raises(ValueError, match="자동으로 적지"):
        add("예지관: {2F: [{이름: 복도, 상태: 예정}]}\n", "예지관", "2F", "로비", "진행중", "d.blend")
    with pytest.raises(RegistryError):
        add("예지관:\n  2F:\n    - 이름: 복도\n", "예지관", "2F", "로비", "진행중", "d.blend")


@pytest.mark.parametrize("name", ["null", "1.5", "true", "2026-01-01", "- 방", "방, 둘", "~"])
def test_add_odd_names(name):
    assert added(TABLE, "예지관", "2F", name, "진행중", f"{name}.blend")[1] == [Item("예지관", "2F", name, "진행중", f"{name}.blend")]


def test_add_keeps_windows_lines():
    new = add(TABLE.replace("\n", "\r\n"), "예지관", "2F", "로비", "진행중", "d.blend")
    assert new.count("\n") == new.count("\r\n") and load(new)[2].name in ("자습실", "로비")
