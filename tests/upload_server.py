"""업로드 서버를 Cloudflare와 같은 실행기(workerd)로 이 PC에서 띄운다. GitHub는 가짜를 쓴다."""
import http.client
import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

import pytest

from fake_github import TOKEN, FakeGitHub

UPLOAD = Path(__file__).parent.parent / "upload"
PASSWORD = "시험용 비밀번호 2026!"
ORIGIN = "http://viewer.test"


class Server:
    def __init__(self, folder: Path, origin: str):
        self.hub, self.origin = FakeGitHub(), origin
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        folder.mkdir(parents=True, exist_ok=True)
        secrets = folder / "secrets.env"
        secrets.write_text(f'PASSWORD="{PASSWORD}"\nGITHUB_TOKEN="{TOKEN}"\n', encoding="utf-8")
        values = {"ORIGIN": origin, "REPO": "me/models", "GITHUB_API": self.hub.url, "GITHUB_UPLOADS": self.hub.url}
        self.out = open(folder / "wrangler.log", "wb")
        self.process = subprocess.Popen(
            [shutil.which("node"), str(UPLOAD / "node_modules/wrangler/bin/wrangler.js"), "dev", "--ip", "127.0.0.1", "--port", str(self.port),
             "--inspector-port", "0", "--env-file", str(secrets), "--persist-to", str(folder / "state"), "--show-interactive-dev-session=false",
             *(x for k, v in values.items() for x in ("--var", f"{k}:{v}"))],
            cwd=UPLOAD, stdout=self.out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env={**os.environ, "WRANGLER_SEND_METRICS": "false", "CI": "1"})
        for _ in range(240):
            try:
                self.call("OPTIONS", "/upload")
                return
            except OSError:
                if self.process.poll() is not None:
                    break
                time.sleep(0.25)
        self.close()
        raise RuntimeError((folder / "wrangler.log").read_text(encoding="utf-8", errors="replace")[-3000:])

    def close(self):
        if os.name == "nt":  # 자식(workerd)까지 끝낸다
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.process.pid)], capture_output=True)
        else:
            self.process.terminate()
        self.process.wait(20)
        self.out.close()
        self.hub.close()

    def call(self, method, path, body=None, meta=None, password=PASSWORD, origin=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", urlsplit(self.url).port, timeout=30)
        head = {"Origin": self.origin if origin is None else origin, "Authorization": f"Bearer {quote(password)}", **{k.replace("_", "-"): v for k, v in headers.items()}}
        if meta is not None:
            head["X-Upload"] = quote(meta if isinstance(meta, str) else json.dumps(meta, ensure_ascii=False))
        connection.request(method, path, body, {k: v for k, v in head.items() if v})
        answer = connection.getresponse()
        data = answer.read()
        connection.close()
        return answer.status, json.loads(data) if data[:1] == b"{" else data, answer.headers


@pytest.fixture(scope="module")
def upload_server(tmp_path_factory):
    server = Server(tmp_path_factory.mktemp("upload"), ORIGIN)
    yield server
    server.close()
