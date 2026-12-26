"""Blender 안에서 실행: blend 하나를 사진과 웹용 glb로 바꾼다. 원본 파일은 저장하지 않는다.

blender -b --factory-startup --disable-autoexec --python-exit-code 1 <blend> -P convert.py --
        --out <폴더> --kind 공간|객체|건물 [--camera camera.json] [--images-only] [--only-before]
"""
import argparse
import json
import os
import struct
import sys

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

SIZE, CAM_SIZE, PROBE = (1280, 960), (960, 720), (64, 48)
MAX_TEXTURE = 2048
CUT = 0.8  # 천장을 못 찾은 공간은 전체 높이의 80%에서 자른다
CUT_ROOM = 0.85  # 찾았으면 바닥에서 천장까지의 85%
ROOM = (1.9, 6)  # 바닥에서 천장까지로 볼 수 있는 높이(m)
DARK = 0.05
OUTLIER = 20  # 빼면 전체 크기가 이만큼 줄어드는 물체는 하늘 구나 외딴 물체로 본다
SAME = 0.2


def arguments():
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True)
    p.add_argument("--kind", choices=("공간", "객체", "건물"), default="공간")
    p.add_argument("--camera")
    p.add_argument("--images-only", action="store_true")
    p.add_argument("--only-before", action="store_true")
    p.add_argument("--samples", type=int, default=24)
    p.add_argument("--quick", action="store_true", help="4분의 1 크기, 노이즈 제거 없이 (확인용)")
    return p.parse_args(sys.argv[sys.argv.index("--") + 1:])


# ---------- 읽기 ----------

def portable(ref):
    """공개해도 되는 경로 표기. PC의 절대 경로는 파일 이름만 남긴다."""
    ref = ref.replace("\\", "/")
    return ref if ref.startswith("//") else "abs:" + ref.rsplit("/", 1)[-1]


def dependencies():
    deps = {}
    for image in bpy.data.images:
        if image.source not in {"FILE", "TILED"} or image.packed_file or not image.filepath or not image.users:
            continue
        if "\\" in image.filepath:  # Windows에서 저장한 경로를 리눅스에서도 찾게
            image.filepath = image.filepath.replace("\\", "/")
        path = bpy.path.abspath(image.filepath, library=image.library)
        deps[portable(image.filepath)] = os.path.exists(path.replace("<UDIM>", "1001"))
    for library in bpy.data.libraries:
        deps[portable(library.filepath)] = os.path.exists(bpy.path.abspath(library.filepath).replace("\\", "/"))
    return [{"ref": ref, "found": found} for ref, found in sorted(deps.items())]


class Part:
    """화면에 나오는 메시 하나. 같은 메시를 쓰는 복제끼리는 mesh를 공유한다."""

    def __init__(self, name, mesh, matrix, corners):
        self.name, self.mesh, self.matrix = name, mesh, matrix
        points = [matrix @ c for c in corners]
        self.lo = Vector(min(p[i] for p in points) for i in range(3))
        self.hi = Vector(max(p[i] for p in points) for i in range(3))


def read_parts():
    # 렌더에 나오는 것 기준으로 모은다 (뷰포트에서만 숨긴 물체도 포함)
    for block in (*bpy.data.objects, *bpy.data.collections):
        block.hide_viewport = block.hide_render
    for o in bpy.context.view_layer.objects:
        o.hide_set(False)
    graph = bpy.context.evaluated_depsgraph_get()
    graph.update()
    meshes, parts, triangles = {}, [], 0
    for inst in graph.object_instances:
        o = inst.object
        if o.type not in {"MESH", "CURVE", "SURFACE", "FONT", "META"} or not inst.show_self or o.original.hide_render:
            continue
        key = o.original.name_full
        if key not in meshes:
            mesh = bpy.data.meshes.new_from_object(o, preserve_all_data_layers=True, depsgraph=graph)
            mesh.calc_loop_triangles()
            meshes[key] = (mesh, len(mesh.loop_triangles), [Vector(c) for c in o.bound_box])
        mesh, count, corners = meshes[key]
        if count:
            triangles += count
            parts.append(Part(key, mesh, inst.matrix_world.copy(), corners))
    if not parts:
        raise SystemExit("표시할 메시가 없습니다")
    return parts, triangles


def bounds(parts):
    return (Vector(min(p.lo[i] for p in parts) for i in range(3)), Vector(max(p.hi[i] for p in parts) for i in range(3)))


def without_outliers(parts):
    middle = Vector(sorted(((p.lo + p.hi) / 2)[i] for p in parts)[len(parts) // 2] for i in range(3))
    order = sorted(parts, key=lambda p: max((p.lo - middle).length, (p.hi - middle).length), reverse=True)
    lo, hi = bounds(parts)
    for k in range(1, min(10, len(parts) - 3) + 1):
        a, b = bounds(order[k:])
        if (hi - lo).length > OUTLIER * max((b - a).length, 0.01):
            return order[k:]
    return parts


def ceiling_cut(parts, lo, hi):
    """방 안이 보이게 자를 높이. 가장 넓은 바닥과 그 위의 천장을 찾고, 못 찾으면 전체 높이의 80%."""
    step = 0.05
    levels = np.zeros(int((hi.z - lo.z) / step) + 2)
    floor_plan = (hi.x - lo.x) * (hi.y - lo.y)
    triangles = {}
    for p in parts:
        size = p.hi - p.lo
        if size.x * size.y < 0.002 * floor_plan:  # 가구와 소품은 건너뛴다
            continue
        if p.mesh.name not in triangles:
            points = np.empty(len(p.mesh.vertices) * 3, np.float32)
            p.mesh.vertices.foreach_get("co", points)
            corners = np.empty(len(p.mesh.loop_triangles) * 3, np.int32)
            p.mesh.loop_triangles.foreach_get("vertices", corners)
            triangles[p.mesh.name] = points.reshape(-1, 3), corners.reshape(-1, 3)
        points, corners = triangles[p.mesh.name]
        m = np.array(p.matrix)
        t = (points @ m[:3, :3].T + m[:3, 3])[corners]
        normal = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]) / 2
        area = np.linalg.norm(normal, axis=1)
        flat = np.abs(normal[:, 2]) > 0.95 * np.maximum(area, 1e-12)
        at = ((t[flat, :, 2].mean(axis=1) - lo.z) / step).astype(int)
        np.add.at(levels, np.clip(at, 0, len(levels) - 1), area[flat])
    wide = levels + np.append(levels[1:], 0)  # 칸 경계에 걸친 면도 한 높이로 센다
    near, far = round(ROOM[0] / step), round(ROOM[1] / step)
    best = max(range(len(wide)), key=lambda i: min(wide[i], wide[i + near:i + far].max(initial=0)))
    above = wide[best + near:best + far]
    if wide[best] < 0.03 * floor_plan or above.max(initial=0) < 0.15 * wide[best]:
        return lo.z + CUT * (hi.z - lo.z)
    ceiling = best + near + int(np.argmax(above >= 0.15 * wide[best]))
    return min(lo.z + (best + CUT_ROOM * (ceiling - best)) * step, hi.z)


# ---------- 사진 ----------

def prepare(scene, size, samples, extension="WEBP", quick=False):
    r = scene.render
    r.engine = "CYCLES"
    (r.resolution_x, r.resolution_y), r.resolution_percentage = size, 25 if quick else 100
    r.pixel_aspect_x = r.pixel_aspect_y = 1
    r.use_border = r.film_transparent = r.use_sequencer = r.use_compositing = False
    r.image_settings.file_format, r.image_settings.color_mode = extension, "RGB"
    if extension == "WEBP":
        r.image_settings.quality = 85
    scene.cycles.device, scene.cycles.samples = "CPU", samples
    scene.cycles.use_denoising, scene.cycles.max_bounces = not quick, 4


def shoot(scene, path):
    scene.render.use_file_extension = False
    scene.render.filepath = path
    bpy.ops.render.render(write_still=True, scene=scene.name)


def scene_camera_photo(scene, out, samples, quick):
    """장면의 카메라와 조명 그대로. 먼저 아주 작게 찍어 어두우면 그만둔다."""
    if not scene.camera or scene.camera.type != "CAMERA":
        return False
    probe = os.path.join(out, "probe.png")
    prepare(scene, PROBE, 8, "PNG")
    shoot(scene, probe)
    image = bpy.data.images.load(probe)
    pixels = image.pixels[:]
    os.remove(probe)
    if sum(sum(pixels[i::4]) for i in range(3)) / (len(pixels) / 4 * 3) < DARK:
        return False
    prepare(scene, CAM_SIZE, samples, quick=quick)
    shoot(scene, os.path.join(out, "cam.webp"))
    return True


def white_world():
    world = bpy.data.worlds.new("현황판 배경")
    world.use_nodes = True
    tree = world.node_tree
    background = next((n for n in tree.nodes if n.type == "BACKGROUND"), None)
    if not background:
        background = tree.nodes.new("ShaderNodeBackground")
        tree.links.new(background.outputs[0], tree.nodes.new("ShaderNodeOutputWorld").inputs[0])
    background.inputs[0].default_value, background.inputs[1].default_value = (1, 1, 1, 1), 0.9
    return world


def cut_mesh(part, height):
    b = bmesh.new()
    b.from_mesh(part.mesh)
    b.transform(part.matrix)
    bmesh.ops.bisect_plane(b, geom=[*b.verts, *b.edges, *b.faces], plane_co=(0, 0, height), plane_no=(0, 0, 1), clear_outer=True)
    mesh = part.mesh.copy()  # 재질을 그대로 가져온다
    b.to_mesh(mesh)
    b.free()
    return mesh


def overview_scene(parts, cut):
    """천장을 실제로 잘라 낸 장면. 카메라만 자르면 천장이 빛을 막아 어두워진다."""
    scene = bpy.data.scenes.new("현황판 부감")
    scene.world, scene.view_settings.view_transform = white_world(), "Standard"
    for p in parts:
        if cut is not None and p.lo.z >= cut:
            continue
        sliced = cut is not None and p.hi.z > cut
        o = bpy.data.objects.new(p.name, cut_mesh(p, cut) if sliced else p.mesh)
        o.matrix_world = Matrix() if sliced else p.matrix
        scene.collection.objects.link(o)
    scene.camera = bpy.data.objects.new("현황판 카메라", bpy.data.cameras.new("현황판 카메라"))
    scene.collection.objects.link(scene.camera)
    scene.camera.data.clip_start, scene.camera.data.clip_end = 0.01, 1e5
    return scene


def aim(scene, kind, lo, hi, cut):
    """모델 전체가 화면에 꼭 차는 카메라."""
    top = hi.z if cut is None else cut
    wide, deep = hi.x - lo.x, hi.y - lo.y
    if kind != "공간":
        direction = Vector((-0.5, -0.85, 0.5))
    elif max(wide, deep) < 2 * min(wide, deep):
        direction = Vector((-0.45, -0.75, 1.15))
    else:  # 긴 복도는 긴 변을 가로로
        direction = Vector((-0.12, -0.6, 1)) if wide >= deep else Vector((-0.6, 0.12, 1))
    direction.normalize()
    camera = scene.camera
    camera.data.lens = 50
    camera.rotation_euler = (-direction).to_track_quat("-Z", "Y").to_euler()
    bpy.context.view_layer.update()
    corners = [v for x in (lo.x, hi.x) for y in (lo.y, hi.y) for z in (lo.z, top) for v in (x, y, z)]
    location, _ = camera.camera_fit_coords(bpy.context.evaluated_depsgraph_get(), corners)
    camera.location = location + direction * 0.04 * (hi - lo).length


def fits(camera, lo, hi):
    """이전 버전의 카메라로 찍어도 될 만큼 크기와 위치가 비슷한가."""
    a, b = (Vector(v) for v in camera["bounds"])
    limit = SAME * max((b - a).length, 1e-6)
    return all(abs((hi - lo)[i] - (b - a)[i]) <= limit for i in range(3)) and ((lo + hi) / 2 - (a + b) / 2).length <= limit


def use_camera(scene, saved):
    scene.camera.location, scene.camera.rotation_euler = saved["location"], saved["rotation"]
    scene.camera.data.lens = saved["lens"]


# ---------- glb ----------

def export_glb(parts, path):
    for image in bpy.data.images:
        if image.users and image.source == "FILE" and max(image.size) > MAX_TEXTURE:
            k = MAX_TEXTURE / max(image.size)
            image.scale(max(1, round(image.size[0] * k)), max(1, round(image.size[1] * k)))
    # 복제를 모두 펼친 장면만 내보낸다. 원래 장면을 내보내면 묶음 속 묶음이 여러 번 들어간다
    scene = bpy.data.scenes.new("현황판 glb")
    for p in parts:
        o = bpy.data.objects.new(p.name, p.mesh)
        o.matrix_world = p.matrix
        scene.collection.objects.link(o)
    bpy.context.window.scene = scene
    bpy.ops.export_scene.gltf(
        filepath=path, export_format="GLB", use_active_scene=True, export_apply=False,
        export_draco_mesh_compression_enable=True, export_draco_position_quantization=16, export_image_format="WEBP",
        export_cameras=False, export_lights=False, export_extras=False, export_animations=False)
    recolor(path)


def base_color_linked(material):
    return any(n.type == "BSDF_PRINCIPLED" and n.inputs["Base Color"].links for n in material.node_tree.nodes)


def drop_textures(node, broken):
    """그림을 찾지 못한 텍스처를 쓰는 곳을 지운다. 남겨 두면 화면이 3D 전체를 열지 못한다."""
    for key, value in list(node.items()):
        if isinstance(value, dict):
            if key.endswith("Texture") and value.get("index") in broken:
                del node[key]
            else:
                drop_textures(value, broken)


def recolor(path):
    """glb에 담기지 못한 노드 무늬는 흰색이 된다. 그 재질에는 뷰포트 색을 넣는다."""
    with open(path, "rb") as f:
        data = f.read()
    length = struct.unpack("<I", data[12:16])[0]
    js, rest = json.loads(data[20:20 + length]), data[20 + length:]
    broken = {i for i, t in enumerate(js.get("textures", [])) if "source" not in t and not any("source" in e for e in t.get("extensions", {}).values())}
    for m in js.get("materials", []):
        drop_textures(m, broken)
        source = bpy.data.materials.get(m.get("name", ""))
        pbr = m.setdefault("pbrMetallicRoughness", {})
        if source and source.node_tree and "baseColorTexture" not in pbr and "baseColorFactor" not in pbr and base_color_linked(source):
            pbr["baseColorFactor"] = [*(round(c, 4) for c in source.diffuse_color[:3]), 1]
    text = json.dumps(js, ensure_ascii=False, separators=(",", ":")).encode()
    text += b" " * (-len(text) % 4)
    with open(path, "wb") as f:
        f.write(struct.pack("<4sII", b"glTF", 2, 20 + len(text) + len(rest)) + struct.pack("<I4s", len(text), b"JSON") + text + rest)


def main():
    args = arguments()
    os.makedirs(args.out, exist_ok=True)
    out = os.path.abspath(args.out)
    scene = bpy.context.scene
    if not any(o.type == "MESH" for o in scene.objects):
        scene = max(bpy.data.scenes, key=lambda s: len(s.objects))
        bpy.context.window.scene = scene
    saved = None
    if args.camera:
        with open(args.camera, encoding="utf-8") as f:
            saved = json.load(f)
    deps = dependencies()
    parts, triangles = read_parts()
    core = without_outliers(parts)
    lo, hi = bounds(core)
    reuse = bool(saved) and (args.only_before or fits(saved, lo, hi))
    cut = None
    if args.kind == "공간":
        cut = saved["cut_z"] if reuse and saved["cut_z"] is not None else ceiling_cut(core, lo, hi)

    images = []
    view = overview_scene(core, cut)
    bpy.context.window.scene = view
    prepare(view, SIZE, args.samples, quick=args.quick)
    use_camera(view, saved) if reuse else aim(view, args.kind, lo, hi, cut)
    name = "before" if args.only_before else "top" if args.kind == "공간" else "iso"
    shoot(view, os.path.join(out, name + ".webp"))
    if args.only_before:
        return
    images.append(name)
    bpy.context.window.scene = scene
    if scene_camera_photo(scene, out, min(args.samples, 16), args.quick):
        images.append("cam")
    if not args.images_only:
        export_glb(parts, os.path.join(out, "model.glb"))
    camera = view.camera
    meta = {
        "kind": args.kind, "deps": deps, "images": images, "glb": not args.images_only, "camera_reused": reuse,
        "stats": {"objects": len(parts), "triangles": triangles, "size_m": [round(v, 2) for v in hi - lo]},
        "camera": {"location": list(camera.location), "rotation": list(camera.rotation_euler), "lens": camera.data.lens,
                   "cut_z": cut, "bounds": [list(lo), list(hi)]},
    }
    with open(os.path.join(out, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=1)


main()
