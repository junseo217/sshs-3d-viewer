import json
import subprocess
from urllib.parse import quote

import pytest

from fake_github import BASE
from upload_server import ORIGIN, UPLOAD, upload_server  # noqa: F401

pytestmark = pytest.mark.xdist_group("upload")
NEW = {"mode": "new", "building": "예지관", "floor": "2F", "kind": "강의실", "name": "물리실", "status": "진행중", "hidden": False}
FIX = {"mode": "replace", "branch": "main", "path": "blender/예지관/복도/복도.blend"}
DATA = b"BLENDER-v503 data"


@pytest.fixture
def server(upload_server):
    hub = upload_server.hub
    hub.open_inbox()
    hub.files, hub.dispatched, hub.fail, hub.log = {}, [], set(), []
    return upload_server


def test_upload(server):
    code, answer, headers = server.call("POST", "/upload", DATA, NEW)
    assert code == 202 and answer["delayed"] is False
    assert headers["Access-Control-Allow-Origin"] == ORIGIN
    files = {m["name"]: data for m, data in server.hub.files.values()}
    assert files[f"{answer['id']}.blend"] == DATA
    assert json.loads(files[f"{answer['id']}.json"]) == NEW
    assert [d["event_type"] for d in server.hub.dispatched] == ["upload"]


def test_large_file_passes_through(server):
    data = b"BLENDER" + bytes(range(256)) * 160_000
    code, answer, _ = server.call("POST", "/upload", data, FIX)
    assert code == 202
    assert next(d for m, d in server.hub.files.values() if m["name"].endswith(".blend")) == data


def test_first_upload_makes_inbox(server):
    server.hub.release = None
    assert server.call("POST", "/upload", DATA, NEW)[0] == 202
    assert server.hub.release["tag_name"] == "upload-inbox" and server.hub.release["prerelease"] is True


@pytest.mark.parametrize("path, method", [("/upload", "POST"), ("/check", "GET"), ("/status?id=x", "GET")])
def test_wrong_password(server, path, method):
    for password in ("틀린 비밀번호", "", "시험용 비밀번호 2026"):
        code, answer, headers = server.call(method, path, DATA if method == "POST" else None, NEW, password=password)
        assert code == 401 and "비밀번호" in answer["error"] and headers["Access-Control-Allow-Origin"] == ORIGIN
    assert server.hub.log == []


def test_other_site_refused(server):
    for origin in ("https://evil.example", "null", ""):
        code, _, headers = server.call("POST", "/upload", DATA, NEW, origin=origin)
        assert code == 403 and headers["Access-Control-Allow-Origin"] is None
    assert server.hub.log == []


def test_preflight(server):
    code, _, headers = server.call("OPTIONS", "/upload", password="")
    assert code == 204 and headers["Access-Control-Allow-Origin"] == ORIGIN
    assert {"authorization", "x-upload"} <= set(headers["Access-Control-Allow-Headers"].lower().split(", "))


def test_check_before_sending(server):
    assert server.call("GET", "/check", meta=NEW)[0] == 200
    assert server.call("GET", "/check", meta=FIX)[0] == 200


@pytest.mark.parametrize("meta, reason", [
    ({**NEW, "name": "../x"}, "이름"), ({**NEW, "name": ""}, "이름"), ({**NEW, "kind": "a/b"}, "종류"), ({**NEW, "building": 3}, "건물"),
    ({**FIX, "path": "blender/a.txt"}, "모델"), ({"mode": "delete"}, "정보"), ("이건 JSON이 아님", "정보"), ("null", "정보"), ({**FIX, "path": "가" * 3000 + ".blend"}, "정보")])
def test_bad_information(server, meta, reason):
    code, answer, _ = server.call("POST", "/upload", DATA, meta)
    assert code == 400 and reason in answer["error"]
    assert server.hub.log == []


def test_empty_file(server):
    assert server.call("POST", "/upload", b"", NEW)[0] == 400
    assert server.hub.log == []


def test_github_trouble(server):
    server.hub.fail = {f"POST {BASE}/releases/7/assets"}
    code, answer, _ = server.call("POST", "/upload", DATA, NEW)
    assert code == 502 and "저장하지 못했습니다" in answer["error"] and server.hub.dispatched == []
    server.hub.fail = {f"POST {BASE}/dispatches"}
    code, answer, _ = server.call("POST", "/upload", DATA, NEW)
    assert code == 202 and answer["delayed"] is True


def test_status(server):
    server.hub.open_inbox(json.dumps({"results": {"ok1": {"ok": True, "blob": "b" * 40, "hidden": False, "at": "x"}, "no1": {"ok": False, "reason": "이미 있습니다", "at": "x"}}}))
    server.hub.upload("wait1", NEW)
    server.hub.put("half1.blend", DATA)
    ask = lambda id: server.call("GET", f"/status?id={id}")[1]
    assert ask("ok1") == {"state": "done", "blob": "b" * 40, "hidden": False}
    assert ask("no1") == {"state": "failed", "reason": "이미 있습니다"}
    assert ask("wait1") == {"state": "waiting"}
    assert ask("half1") == ask("constructor") == ask("") == {"state": "unknown"}


def test_unknown_address(server):
    assert server.call("GET", "/")[0] == 404
    assert server.call("GET", "/upload", meta=NEW)[0] == 404


def direct(env, headers="", path="check", init=""):
    """실행기 없이 함수만 부른다. 비밀 값이 잘못된 경우처럼 따로 띄워야 하는 상황용."""
    code = f"""import worker from {json.dumps((UPLOAD / 'worker.js').as_uri())};
const env = {{ ORIGIN: "o", REPO: "me/models", LIMIT: {{ limit: async () => ({{ success: true }}) }}, ...({env}) }};
const r = await worker.fetch(new Request("http://x/{path}", {{ {init} headers: {{ Origin: "o", {headers} }} }}), env);
console.log(JSON.stringify([r.status, await r.json()]));"""
    done = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, check=True)
    return json.loads(done.stdout)


def test_unsafe_settings_refused():
    for env in ("{}", "{ PASSWORD: '짧은비번', GITHUB_TOKEN: 't' }", "{ PASSWORD: '충분히 긴 비밀번호입니다' }"):
        code, answer = direct(env, 'Authorization: "Bearer "')
        assert code == 500 and "설정" in answer["error"]


def test_size_limit():
    """크기만 보고 거절한다. 100MB를 실제로 받지 않는다."""
    password, meta = quote("충분히 긴 비밀번호입니다"), quote(json.dumps(NEW))
    for size, code in ((100_000_000, 413), (99_999_999, 502)):  # 502: 크기는 통과하고 (없는) GitHub로 간다
        answer = direct("{ PASSWORD: '충분히 긴 비밀번호입니다', GITHUB_TOKEN: 't', GITHUB_API: 'http://127.0.0.1:9' }",
                        f'Authorization: "Bearer {password}", "X-Upload": "{meta}", "Content-Length": "{size}"', "upload", 'method: "POST", body: "BLENDER",')
        assert answer[0] == code, answer


def test_too_many_tries():
    code, answer = direct("{ PASSWORD: '충분히 긴 비밀번호입니다', GITHUB_TOKEN: 't', LIMIT: { limit: async () => ({ success: false }) } }")
    assert code == 429 and "잠시 뒤" in answer["error"]


def test_limit_really_counts(server):
    """마지막에 돌아야 한다. 이 뒤로는 1분 동안 막힌다."""
    codes = [server.call("GET", "/check", password="틀린 비밀번호")[0] for _ in range(70)]
    assert codes[-1] == 429
