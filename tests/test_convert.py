import json
import os
import shutil
import struct
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from PIL import Image

BLENDER = os.environ.get("BLENDER")
HERE = Path(__file__).parent
pytestmark = [pytest.mark.skipif(not BLENDER, reason="BLENDER 환경 변수가 없습니다"), pytest.mark.xdist_group("blender")]


def blender(*args):
    return subprocess.run([BLENDER, "-b", "--factory-startup", "--disable-autoexec", "--python-exit-code", "1", "-t", "2", *map(str, args)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def convert(blend, out, *args):
    return blender(blend, "-P", HERE.parent / "pipeline/convert.py", "--", "--out", out, "--samples", "4", *args)  # 크기를 재는 lit 말고는 --quick


def glb_json(path):
    data = Path(path).read_bytes()
    assert data[:4] == b"glTF" and struct.unpack("<I", data[8:12])[0] == len(data)
    return json.loads(data[20:20 + struct.unpack("<I", data[12:16])[0]])


def glb_triangles(js):
    per_mesh = [sum(js["accessors"][p["indices"]]["count"] // 3 for p in m["primitives"]) for m in js["meshes"]]
    return sum(per_mesh[n["mesh"]] for n in js["nodes"] if "mesh" in n)


def reds(path):
    px = Image.open(path).convert("RGB").resize((320, 240)).get_flattened_data()
    return sum(r > 90 and g < 70 and b < 70 for r, g, b in px)


class Results:
    def __init__(self, root, runs):
        self.root, self.runs = root, runs

    def meta(self, name):
        assert self.runs[name].returncode == 0, self.runs[name].stdout[-3000:] + self.runs[name].stderr[-3000:]
        return json.loads((self.root / name / "meta.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    root = tmp_path_factory.mktemp("convert")
    made = blender("-P", HERE / "make_fixture.py", "--", root / "src")
    assert (root / "src/empty.blend").exists(), made.stdout[-2000:] + made.stderr[-2000:]
    (root / "alone").mkdir()
    shutil.copy(root / "src/room.blend", root / "alone/room.blend")
    src = root / "src"
    shutil.copy(src / "linked/main.blend", root / "alone/main.blend")
    (root / "alone/broken.blend").write_bytes((src / "room.blend").read_bytes()[:2000])
    jobs = {
        "broken": (root / "alone/broken.blend", "--kind", "공간"),
        "room": (src / "room.blend", "--kind", "공간"),
        "lit": (src / "lit.blend", "--kind", "공간", "--images-only"),
        "dome": (src / "dome.blend", "--kind", "공간", "--images-only"),
        "empty": (src / "empty.blend", "--kind", "공간"),
        "uvs": (src / "uvs.blend", "--kind", "객체"),
        "shared": (src / "shared.blend", "--kind", "객체"),
        "linked": (src / "linked/main.blend", "--kind", "객체", "--stop-if-missing"),
        "unlinked": (root / "alone/main.blend", "--kind", "객체", "--stop-if-missing"),
        "missing": (root / "alone/room.blend", "--kind", "공간"),
        "tower": (src / "tower.blend", "--kind", "공간", "--images-only"),
        "wide": (src / "wide.blend", "--kind", "공간", "--images-only"),
        "object": (src / "room.blend", "--kind", "객체", "--images-only"),
    }
    with ThreadPoolExecutor(5) as pool:
        runs = dict(zip(jobs, pool.map(lambda n: convert(jobs[n][0], root / n, *jobs[n][1:], *([] if n == "lit" else ["--quick"])), jobs)))
        camera = json.loads((root / "room/meta.json").read_text(encoding="utf-8"))["camera"] if (root / "room/meta.json").exists() else {}
        if camera:
            camera["location"][0] += 0.05
        (root / "camera.json").write_text(json.dumps(camera), encoding="utf-8")
        later = {
            "same": (src / "lit.blend", "--kind", "공간", "--images-only", "--camera", root / "camera.json"),
            "bigger": (src / "big.blend", "--kind", "공간", "--images-only", "--camera", root / "camera.json"),
            "before": (src / "room.blend", "--kind", "공간", "--only-before", "--camera", root / "camera.json"),
        }
        runs |= dict(zip(later, pool.map(lambda n: convert(later[n][0], root / n, *later[n][1:], "--quick"), later)))
    return Results(root, runs)


def test_room_outputs(results):
    meta = results.meta("room")
    results.meta("lit")
    assert Image.open(results.root / "lit/top.webp").size == (1280, 960)
    assert meta["glb"] is True and "top" in meta["images"] and meta["kind"] == "공간"
    assert meta["stats"]["size_m"] == pytest.approx([4.1, 3.1, 3.1], abs=0.05)


def test_ceiling_removed(results):
    results.meta("room")
    assert reds(results.root / "room/top.webp") > 200


def test_ceiling_found_next_to_tower(results):
    meta = results.meta("tower")
    assert 1.8 < meta["camera"]["cut_z"] < 2.9 and reds(results.root / "tower/top.webp") > 100


def test_ceiling_found_when_floor_is_small_part(results):
    assert 1.8 < results.meta("wide")["camera"]["cut_z"] < 2.9


def test_triangles_kept(results):
    meta, js = results.meta("room"), glb_json(results.root / "room/model.glb")
    assert meta["stats"]["triangles"] == glb_triangles(js) == 12 * 11


def test_shared_shape_stored_once(results):
    meta, js = results.meta("shared"), glb_json(results.root / "shared/model.glb")
    mesh = {n["name"].split(".")[0]: n["mesh"] for n in js["nodes"] if "mesh" in n}
    assert len(mesh) == 6 and mesh["상자"] == mesh["같은 상자"]
    assert mesh["깎은 상자"] == mesh["똑같이 깎은 상자"] != mesh["더 깎은 상자"]
    assert len(js["meshes"]) == len(set(mesh.values())) == 4  # 재질이 다른 것도 따로
    red = js["materials"][js["meshes"][mesh["빨간 상자"]]["primitives"][0]["material"]]
    assert red["name"] == "빨강"
    assert meta["stats"]["triangles"] == glb_triangles(js) > 12 * 6


def test_unused_uv_dropped(results):
    results.meta("uvs")
    js = glb_json(results.root / "uvs/model.glb")
    uv = {js["materials"][p["material"]]["name"]: [a for a in p["attributes"] if a.startswith("TEXCOORD")] for m in js["meshes"] for p in m["primitives"]}
    assert uv["하나만"] == ["TEXCOORD_0"]
    assert "baseColorTexture" in js["materials"][0]["pbrMetallicRoughness"] and uv["둘 다"]
    used = next(m for m in js["materials"] if m["name"] == "둘 다")["pbrMetallicRoughness"]["baseColorTexture"].get("texCoord", 0)
    assert f"TEXCOORD_{used}" in uv["둘 다"]


def test_linked_blend_and_its_image(results):
    meta = results.meta("linked")
    assert {d["ref"]: d["found"] for d in meta["deps"]} == {"//부품/part.blend": True, "//부품/t.png": True}
    assert meta["stats"]["objects"] == 2 and len(glb_json(results.root / "linked/model.glb")["images"]) == 1


def test_stops_before_photo_when_linked_blend_missing(results):
    assert results.meta("unlinked") == {"deps": [{"ref": "//부품/part.blend", "found": False}]}
    assert [p.name for p in (results.root / "unlinked").iterdir()] == ["meta.json"]


def test_glb_is_compressed_with_small_webp(results):
    results.meta("room")
    js = glb_json(results.root / "room/model.glb")
    assert "KHR_draco_mesh_compression" in js["extensionsUsed"]
    assert [i["mimeType"] for i in js["images"]] == ["image/webp"]
    data = (results.root / "room/model.glb").read_bytes()
    view = js["bufferViews"][js["images"][0]["bufferView"]]
    start = 20 + struct.unpack("<I", data[12:16])[0] + 8 + view.get("byteOffset", 0)
    (results.root / "tex.webp").write_bytes(data[start:start + view["byteLength"]])
    assert Image.open(results.root / "tex.webp").size[0] == 2048


def test_procedural_color(results):
    results.meta("room")
    mats = {m["name"]: m.get("pbrMetallicRoughness", {}) for m in glb_json(results.root / "room/model.glb")["materials"]}
    assert mats["나무"]["baseColorFactor"][:3] == pytest.approx([0.3, 0.2, 0.1], abs=0.01)
    assert "baseColorTexture" in mats["타일"] and "baseColorFactor" not in mats["타일"]


def test_dark_camera_skipped(results):
    assert results.meta("room")["images"] == ["top"] and results.meta("lit")["images"] == ["top", "cam"]
    assert Image.open(results.root / "lit/cam.webp").size == (960, 720)
    assert sorted(p.name for p in (results.root / "room").iterdir()) == ["meta.json", "model.glb", "top.webp"]


def test_sky_dome_ignored(results):
    lo, hi = results.meta("dome")["camera"]["bounds"]
    assert all(b - a <= 10 for a, b in zip(lo, hi))
    assert reds(results.root / "dome/top.webp") > 200


def test_empty_scene(results):
    run = results.runs["empty"]
    assert run.returncode == 1 and "표시할 메시가 없습니다" in run.stdout + run.stderr


def test_broken_file_is_not_default_cube(results):
    run = results.runs["broken"]
    assert run.returncode == 1 and "Failed to read blend file" in run.stdout + run.stderr
    assert not (results.root / "broken/top.webp").exists()


def test_missing_texture(results):
    assert results.meta("missing")["deps"] == [{"ref": "//textures/tile.png", "found": False}]
    assert results.meta("room")["deps"] == [{"ref": "//textures/tile.png", "found": True}]


def test_missing_texture_still_opens_in_3d(results):
    """그림 없는 텍스처가 하나라도 남으면 화면이 3D 전체를 열지 못한다. 그 재질은 뷰포트 색으로."""
    results.meta("missing")
    js = glb_json(results.root / "missing/model.glb")
    tile = next(m for m in js["materials"] if m["name"] == "타일")
    assert "Texture" not in json.dumps(js["materials"]) and len(tile["pbrMetallicRoughness"]["baseColorFactor"]) == 4
    assert "baseColorTexture" in json.dumps(glb_json(results.root / "room/model.glb")["materials"])


def test_object_is_not_cut(results):
    meta = results.meta("object")
    assert meta["images"] == ["iso"] and reds(results.root / "object/iso.webp") == 0


def test_images_only(results):
    assert results.meta("dome")["glb"] is False and not (results.root / "dome/model.glb").exists()


def test_reuse_camera(results):
    given = json.loads((results.root / "camera.json").read_text(encoding="utf-8"))
    same, bigger = results.meta("same"), results.meta("bigger")
    assert same["camera_reused"] is True and same["camera"]["location"] == pytest.approx(given["location"], abs=1e-4)
    assert bigger["camera_reused"] is False and bigger["camera"]["bounds"][1][0] > 5


def test_only_before(results):
    assert results.runs["before"].returncode == 0
    assert [p.name for p in (results.root / "before").iterdir()] == ["before.webp"]


def test_no_local_paths(results):
    text = json.dumps(glb_json(results.root / "room/model.glb")) + (results.root / "room/meta.json").read_text(encoding="utf-8")
    assert not any(s in text for s in (":\\", ":/", "/home/", "/Users/"))
