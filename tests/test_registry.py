from unicodedata import normalize

import pytest

from pipeline.registry import RegistryError, load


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
