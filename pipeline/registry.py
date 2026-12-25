"""진행상황.yml 읽기. 잘못된 곳은 줄 번호와 함께 알린다."""
from dataclasses import dataclass
from unicodedata import normalize

import yaml

STATUSES = ("예정", "진행중", "완료")
KINDS = ("공간", "객체", "건물")
KEYS = ("이름", "상태", "파일", "종류", "숨김")
OBJECTS = "객체"


@dataclass
class Item:
    building: str | None
    floor: str | None
    name: str
    status: str
    file: str | None = None
    hidden: bool = False
    kind: str | None = None


class RegistryError(Exception):
    def __init__(self, line: int, message: str):
        super().__init__(f"{line}번째 줄: {message}")
        self.line, self.message = line, message


def _fail(node, message):
    raise RegistryError(node.start_mark.line + 1, message)


def _empty(node):
    return node is None or (isinstance(node, yaml.ScalarNode) and node.tag.endswith(":null"))


def _pairs(node, what):
    if _empty(node):
        return []
    if not isinstance(node, yaml.MappingNode):
        _fail(node, f"형식이 다릅니다. {what}")
    return node.value


def _compose(text):
    try:
        return yaml.compose(normalize("NFC", text), Loader=yaml.SafeLoader)
    except yaml.MarkedYAMLError as e:
        mark = e.problem_mark or e.context_mark
        raise RegistryError(mark.line + 1 if mark else 1, "YAML 형식이 잘못됐습니다.") from None


def _item(node, building, floor):
    values = {}
    for key, value in _pairs(node, "'- 이름: …' 아래에 상태와 파일을 적어 주세요."):
        if key.value not in KEYS:
            _fail(key, f"'{key.value}'은(는) 모르는 항목입니다. 쓸 수 있는 항목: {', '.join(KEYS)}")
        if not isinstance(value, yaml.ScalarNode):
            _fail(value, f"형식이 다릅니다. '{key.value}'에는 값 하나만 적어 주세요.")
        values[key.value] = value
    text = {k: v.value.strip() for k, v in values.items() if not _empty(v)}
    if not text.get("이름"):
        _fail(node, "'이름'이 없습니다.")
    if text.get("상태") not in STATUSES:
        _fail(values.get("상태", node), f"'상태'는 {', '.join(STATUSES)} 중 하나여야 합니다.")
    if "종류" in text and text["종류"] not in KINDS:
        _fail(values["종류"], f"'종류'는 {', '.join(KINDS)} 중 하나여야 합니다.")
    if "숨김" in values and not values["숨김"].tag.endswith(":bool"):
        _fail(values["숨김"], "'숨김'에는 true나 false를 적어 주세요.")
    hidden = text.get("숨김", "").lower() in ("true", "yes", "on")
    return Item(building, floor, text["이름"], text["상태"], text.get("파일"), hidden, text.get("종류"))


def _items(node, building, floor):
    if _empty(node):
        return []
    if not isinstance(node, yaml.SequenceNode):
        _fail(node, "형식이 다릅니다. 모델은 '- 이름: …'처럼 한 줄씩 적어 주세요.")
    found = []
    for child in node.value:
        item = _item(child, building, floor)
        if any(item.name == other.name for other in found):
            _fail(child, f"'{item.name}'이(가) 같은 자리에 두 번 있습니다.")
        found.append(item)
    return found


def load(text: str) -> list[Item]:
    items = []
    for group, value in _pairs(_compose(text), "맨 앞에는 건물 이름이나 '객체:'를 적어 주세요."):
        if group.value == OBJECTS:
            items += _items(value, None, None)
        else:
            for floor, models in _pairs(value, "건물 아래에는 '2F:'처럼 층을 적어 주세요."):
                items += _items(models, group.value, floor.value)
    return items


def buildings(text: str) -> dict[str, list[str]]:
    """적힌 순서대로의 건물과 층. 모델이 없는 층과 건물도 들어 있다."""
    return {
        group.value: [floor.value for floor, _ in _pairs(value, "")]
        for group, value in _pairs(_compose(text), "") if group.value != OBJECTS
    }
