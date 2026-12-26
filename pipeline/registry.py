"""진행상황.yml 읽기. 잘못된 곳은 줄 번호와 함께 알린다."""
import json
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


# ---------- 웹에서 올린 모델 적기 ----------

def _find(node, name):
    return next(((k, v) for k, v in _pairs(node, "") if k.value == name), (None, None))


def _last_line(node) -> int:
    """이 안에서 글자가 있는 마지막 줄. 뒤따르는 빈 줄과 주석은 세지 않는다."""
    if isinstance(node, yaml.ScalarNode):
        return node.end_mark.line if node.value else node.start_mark.line
    children = [c for pair in node.value for c in (pair if isinstance(pair, tuple) else (pair,)) if not _empty(c)]
    return max((_last_line(c) for c in children), default=node.start_mark.line)


def _quote(value: str) -> str:
    try:
        if yaml.safe_load(f"- 이름: {value}") == [{"이름": value}]:
            return value
    except yaml.YAMLError:
        pass
    return json.dumps(value, ensure_ascii=False)


def _edit(text, building, floor, item: Item) -> str:
    root, lines = _compose(text), text.split("\n")
    fields = [f"파일: {_quote(item.file)}"] + ["숨김: true"] * item.hidden
    block = [f"- 이름: {_quote(item.name)}", f"  상태: {item.status}", *(f"  {f}" for f in fields)]

    def insert(line, column, rows):
        lines[line + 1:line + 1] = [" " * column + row for row in rows]

    key, spot = _find(root, building or OBJECTS)
    if not key:  # 건물은 앞에서 걸렀으니 '객체'뿐이다
        return text.rstrip("\n") + "\n" + "\n".join([f"{OBJECTS}:", *("  " + b for b in block)]) + "\n"
    if building:
        if _empty(spot):
            insert(key.start_mark.line, key.start_mark.column + 2, [f"{_quote(floor)}:", *("  " + b for b in block)])
            return "\n".join(lines)
        group, (key, spot) = spot, _find(spot, floor)
        if not key:
            insert(max(_last_line(group), group.value[-1][0].start_mark.line), group.value[0][0].start_mark.column, [f"{_quote(floor)}:", *("  " + b for b in block)])
            return "\n".join(lines)
    if _empty(spot):
        insert(key.start_mark.line, key.start_mark.column + 2, block)
        return "\n".join(lines)
    planned = next((n for n in spot.value if _find(n, "이름")[1].value.strip() == item.name), None)
    if planned:
        state = _find(planned, "상태")[1]
        insert(_last_line(planned), planned.value[0][0].start_mark.column, fields)
        row = lines[state.start_mark.line]
        lines[state.start_mark.line] = row[:state.start_mark.column] + item.status + row[state.end_mark.column:]
    else:
        insert(_last_line(spot), spot.start_mark.column, block)
    return "\n".join(lines)


def add(text: str, building: str | None, floor: str | None, name: str, status: str, file: str, hidden: bool = False) -> str:
    """표에 모델 하나를 적는다. 주석과 순서는 그대로 둔다. '예정'으로 적어 둔 모델이면 그 줄을 채운다."""
    items = load(text)
    windows = "\r\n" in text
    text = normalize("NFC", text).replace("\r\n", "\n")
    if building and building not in buildings(text):
        raise ValueError(f"{building}은(는) 표에 없는 건물입니다.")
    old = next((i for i in items if (i.building, i.floor, i.name) == (building, floor, name)), None)
    if old and old.file:
        raise ValueError(f"'{name}'은(는) 이미 표에 있습니다. 고친 파일이면 그 모델 화면에서 올려 주세요.")
    new = Item(building, floor, name, status, file, hidden or bool(old and old.hidden), old and old.kind)
    result = _edit(text, building, floor, Item(building, floor, name, status, file, hidden and not (old and old.hidden)))
    try:
        found = load(result)
    except RegistryError:
        found = []
    if [i for i in found if i != new] != [i for i in items if i != old] or found.count(new) != 1:
        raise ValueError("표에 자동으로 적지 못했습니다. 표의 형식을 확인해 주세요.")
    return result.replace("\n", "\r\n") if windows else result
