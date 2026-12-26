"""화면 시험용 사이트: 실제 web/ 폴더에 작은 가짜 자료를 붙인다."""
import json
import shutil
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler
from pathlib import Path

import pytest
from PIL import Image

from fake_github import WebServer

HERE = Path(__file__).parent
REV = "2026-12-26T04:00:00Z"
UPLOAD = "http://upload.test"


def key(n):
    return f"{n:040x}"


def history(n, prev=None, date="2026-12-02", subject="정리"):
    return {"blob": key(n), "date": date, "subject": subject, "image": f"assets/{key(n)}/top.webp?v=1", "prev_image": prev and f"assets/{key(prev)}/top.webp?v=1"}


def variant(n, path, **more):
    camera = json.loads((HERE / "fixtures/room_camera.json").read_text())
    return {"branch": "main", "merged": True, "uploadable": True, "path": path, "size_mb": 4.1, "key": key(n), "rev": REV,
            "images": ["top"], "glb": True, "glb_note": None, "kind": "공간", "camera": camera,
            "stats": {"objects": 11, "triangles": 3086954, "size_m": [9.1, 7.2, 3.0]}, "missing_textures": [], "error": None,
            "pending": False, "from_previous": False, "history": [history(n)], **more}


def item(id, status, variants, missing=False):
    return {"id": id, "name": id.split("/")[-1], "status": status, "missing": missing, "variants": variants}


ROOM = item("예지관/2F/지구과학 강의실1", "완료", [
    variant(1, "blender/예지관/강의실/지구과학 강의실1.blend", images=["top", "cam"],
            history=[history(1, 2), history(2, None, "2026-11-25", "지구과학 강의실 모델링")]),
    variant(3, "blender/예지관/강의실/지구과학 강의실1.blend", branch="feature/새 책상", merged=False, size_mb=23.7)])
DATA = {
    "updated": REV, "registry_error": None, "done": 3, "total": 12, "size_mb": 20,
    "buildings": [
        {"name": "예지관", "floors": [
            {"name": "5F", "items": []},
            {"name": "2F", "items": [
                ROOM,
                item("예지관/2F/망가진 방", "진행중", [variant(4, "blender/예지관/강의실/망가진 방.blend", images=[], glb=False, error="표시할 메시가 없습니다.", stats=None, camera=None, history=[])]),
                item("예지관/2F/큰 방", "진행중", [variant(5, "blender/예지관/강의실/큰 방.blend", glb=False, glb_note="3D 파일이 90MB를 넘어 사진만 보여 줍니다.", missing_textures=["나무.png"])]),
                item("예지관/2F/없는 방", "진행중", [], missing=True),
                item("예지관/2F/자습실", "예정", [])]}]},
        {"name": "의행관", "floors": [{"name": "3F", "items": [item("의행관/3F/3층", "진행중", [variant(6, "메타버스/blender/의행관 3층.blend", branch="metaverse", merged=False)])]}]},
        {"name": "우암관", "floors": []}],
    "objects": [item("객체/깨진 의자", "완료", [variant(7, "blender/예지관/객체/깨진 의자.blend", kind="객체", camera={**json.loads((HERE / "fixtures/room_camera.json").read_text()), "cut_z": None})])],
    "unsorted": [item("파일/blender/<b>이름.blend", None, [variant(8, "blender/<b>이름.blend", pending=True, images=[], glb=False, stats=None, camera=None, history=[])])],
    "events": [
        {"date": "2026-12-24", "subject": "3층 추가", "branch": "metaverse", "action": "추가", "name": "3층", "item_id": "의행관/3F/3층", "image": f"assets/{key(6)}/top.webp", "prev_image": None},
        {"date": "2026-12-02", "subject": "정리", "branch": "main", "action": "수정", "name": "지구과학 강의실1", "item_id": "예지관/2F/지구과학 강의실1", "image": f"assets/{key(1)}/top.webp", "prev_image": f"assets/{key(2)}/top.webp"},
        {"date": "2026-11-24", "subject": "옛 파일 정리", "branch": "main", "action": "삭제", "name": "옛 모델", "item_id": None, "image": None, "prev_image": None}],
    "kinds": ["강의실", "객체", "실험동"],
}


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="session")
def site_url(tmp_path_factory):
    root = tmp_path_factory.mktemp("web") / "sshs-3d-viewer"
    shutil.copytree(HERE.parent / "web", root)
    (root / "config.js").write_text(f'export const UPLOAD = "{UPLOAD}";\nexport const POLL = 100;\n', encoding="utf-8")
    (root / "data.json").write_text(json.dumps(DATA, ensure_ascii=False), encoding="utf-8")
    for n in range(1, 9):
        d = root / "assets" / key(n)
        d.mkdir(parents=True)
        for name in ("top", "cam"):
            Image.new("RGB", (1280, 960), (242, 242 - n * 20, 200)).save(d / f"{name}.webp")
        if n != 7:  # 7번은 glb가 없다 (404)
            shutil.copy(HERE / "fixtures/room.glb", d / "model.glb")
    server = WebServer(("127.0.0.1", 0), partial(Quiet, directory=str(root.parent)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/sshs-3d-viewer/"
    server.shutdown()
