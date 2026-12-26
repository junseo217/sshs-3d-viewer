"""가짜 GitHub: 릴리스(받은 파일함)와 자동 실행 호출만 흉내 낸다. 주소가 하나라서 api와 uploads를 함께 받는다."""
import json
import re
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

TOKEN = "test-token"
BASE = "/repos/me/models"


class WebServer(ThreadingHTTPServer):
    request_queue_size = 128  # 기본값 5는 PC가 바쁠 때 브라우저의 동시 요청을 거절한다


class FakeGitHub:
    def __init__(self):
        self.release = None
        self.files: dict[int, tuple[dict, bytes]] = {}
        self.dispatched = []
        self.fail: set[str] = set()  # "POST /repos/me/models/dispatches"처럼 적으면 500
        self.log = []
        self.next = 100
        self.lock = threading.Lock()
        hub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def handle_any(self):
                hub.handle(self)

            do_GET = do_POST = do_PATCH = do_DELETE = handle_any

        self.server = WebServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    # ----- 시험에서 쓰는 것 -----
    def open_inbox(self, body=""):
        self.release = {"id": 7, "tag_name": "upload-inbox", "body": body, "prerelease": True}

    def put(self, name, data, state="uploaded", hours_ago=0):
        self.next += 1
        at = datetime.now(timezone.utc) - timedelta(hours=hours_ago) + timedelta(milliseconds=self.next)
        meta = {"id": self.next, "name": name, "size": len(data), "state": state, "created_at": at.strftime("%Y-%m-%dT%H:%M:%SZ")}
        self.files[self.next] = (meta, data)
        return meta

    def upload(self, id, meta, data=b"BLENDER-v503 data", **more):
        self.put(f"{id}.blend", data, **more)
        self.put(f"{id}.json", json.dumps(meta, ensure_ascii=False).encode(), **more)

    @property
    def names(self):
        return sorted(m["name"] for m, _ in self.files.values())

    @property
    def results(self):
        return json.loads(self.release["body"] or '{"results": {}}')["results"]

    # ----- 응답 -----
    def handle(self, h):
        url = urlsplit(h.path)
        size = h.headers.get("Content-Length")
        body = h.rfile.read(int(size)) if size else b""
        route = f"{h.command} {url.path}"
        self.log.append(route)

        def answer(code, data=None, **headers):
            out = data if isinstance(data, bytes) else b"" if data is None else json.dumps(data).encode()
            h.send_response(code)
            for k, v in headers.items():
                h.send_header(k, v)
            h.send_header("Content-Length", str(len(out)))
            h.end_headers()
            h.wfile.write(out)

        if url.path.startswith("/signed/"):  # 실제 저장소처럼 인증 헤더가 따라오면 거절한다
            if h.headers.get("Authorization"):
                return answer(400)
            return answer(200, self.files[int(url.path.split("/")[-1])][1])
        if h.headers.get("Authorization") != f"Bearer {TOKEN}":
            return answer(401, {"message": "Bad credentials"})
        if not h.headers.get("User-Agent"):
            return answer(403, {"message": "User-Agent required"})
        if route in self.fail:
            return answer(500, {"message": "boom"})
        with self.lock:
            if route == f"POST {BASE}/dispatches":
                self.dispatched.append(json.loads(body))
                return answer(204)
            if route == f"GET {BASE}/releases/tags/upload-inbox":
                return answer(200, {**self.release, "assets": [m for m, _ in self.files.values()]}) if self.release else answer(404, {})
            if route == f"POST {BASE}/releases":
                if self.release:
                    return answer(422, {"errors": [{"code": "already_exists"}]})
                self.open_inbox()
                self.release |= json.loads(body)
                return answer(201, {**self.release, "assets": []})
            if route == f"PATCH {BASE}/releases/7":
                self.release |= json.loads(body)
                return answer(200, self.release)
            if route == f"GET {BASE}/releases/7/assets":
                q = parse_qs(url.query)
                per, page = int(q.get("per_page", ["30"])[0]), int(q.get("page", ["1"])[0])
                return answer(200, [m for m, _ in self.files.values()][per * (page - 1):per * page])
            if route == f"POST {BASE}/releases/7/assets":
                if size is None:
                    return answer(411)
                name = parse_qs(url.query)["name"][0]
                if name in self.names:
                    return answer(422, {"errors": [{"code": "already_exists"}]})
                return answer(201, self.put(name, body))
            m = re.fullmatch(f"{BASE}/releases/assets/(\\d+)", url.path)
            if m and int(m[1]) in self.files:
                if h.command == "DELETE":
                    del self.files[int(m[1])]
                    return answer(204)
                return answer(302, Location=f"{self.url}/signed/{m[1]}")
        answer(404, {"message": "Not Found"})
