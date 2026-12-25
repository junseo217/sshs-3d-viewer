"""Blender 안에서 실행: 시험용 blend를 한 번에 만든다. 사용: blender -b -P make_fixture.py -- <폴더>"""
import os
import sys

import bpy

out = sys.argv[sys.argv.index("--") + 1]
os.makedirs(os.path.join(out, "textures"), exist_ok=True)


def material(name, color, image=None, procedural=False):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    m.diffuse_color = (*color, 1)
    bsdf = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    node = None
    if image:
        node = m.node_tree.nodes.new("ShaderNodeTexImage")
        node.image = image
    elif procedural:
        node = m.node_tree.nodes.new("ShaderNodeTexNoise")
    if node:
        m.node_tree.links.new(node.outputs["Color"], bsdf.inputs["Base Color"])
    return m


def box(name, size, at, mat, collection=None):
    bpy.ops.mesh.primitive_cube_add(size=1, location=at)
    o = bpy.context.object
    o.name, o.scale = name, size
    o.data.materials.append(mat)
    if collection:
        for c in list(o.users_collection):
            c.objects.unlink(o)
        collection.objects.link(o)
    return o


def room(light=False, dome=False, tower=False, far=False, scale=1.0):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    path = os.path.join(out, "textures", "tile.png")
    img = bpy.data.images.new("tile", 3000, 8)
    img.filepath_raw, img.file_format = path, "PNG"
    img.save()
    bpy.data.images.remove(img)
    tile = bpy.data.images.load(path)
    white = material("흰 벽", (0.8, 0.8, 0.8))
    box("바닥", (4, 3, 0.1), (0, 0, -0.05), material("타일", (0.5, 0.5, 0.5), image=tile))
    box("천장", (4, 3, 0.1), (0, 0, 2.95), white)
    for i, (size, at) in enumerate([((4, 0.1, 3), (0, 1.5, 1.5)), ((4, 0.1, 3), (0, -1.5, 1.5)),
                                    ((0.1, 3, 3), (2, 0, 1.5)), ((0.1, 3, 3), (-2, 0, 1.5))]):
        box(f"벽{i}", size, at, material("나무", (0.3, 0.2, 0.1), procedural=True) if i == 0 else white)
    box("빨간 상자", (1, 1, 1), (0, 0, 0.5), material("빨강", (0.9, 0.01, 0.01)))
    # 묶음 속 묶음을 복제: glb 내보내기가 중복하던 구조
    chair, seat = bpy.data.collections.new("의자"), bpy.data.collections.new("좌판")
    chair.children.link(seat)
    box("좌판", (0.3, 0.3, 0.1), (0, 0, 0.4), white, seat)
    box("다리", (0.1, 0.1, 0.4), (0, 0, 0.2), white, chair)
    for x in (-1.4, 1.4):
        e = bpy.data.objects.new(f"의자{x}", None)
        e.instance_type, e.instance_collection, e.location = "COLLECTION", chair, (x, 1, 0)
        bpy.context.scene.collection.objects.link(e)
    cam = bpy.data.objects.new("카메라", bpy.data.cameras.new("카메라"))
    cam.location, cam.rotation_euler = (1.7, -1.2, 1.6), (1.3, 0, 0.9)
    bpy.context.scene.collection.objects.link(cam)
    bpy.context.scene.camera = cam
    if light:
        lamp = bpy.data.objects.new("전등", bpy.data.lights.new("전등", "POINT"))
        lamp.data.energy, lamp.location = 200, (0, 0, 2.6)
        bpy.context.scene.collection.objects.link(lamp)
    if dome:
        bpy.ops.mesh.primitive_uv_sphere_add(radius=500, segments=16, ring_count=8)
    if tower:  # 옆에 솟은 계단실: 전체 높이의 80%는 천장보다 높다
        box("계단실", (0.8, 0.8, 7), (2.6, 0, 3.5), white)
    if far:  # ㄱ자 층처럼 바닥이 전체 네모의 일부만 차지한다
        box("먼 벽", (0.1, 0.1, 1), (14, 10, 0.5), white)
    if scale != 1:
        for o in bpy.context.scene.objects:
            if not o.parent:
                o.location *= scale
                o.scale *= scale


def save(name):
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(out, name), relative_remap=True)


room(); save("room.blend")
room(light=True); save("lit.blend")
room(dome=True); save("dome.blend")
room(tower=True); save("tower.blend")
room(tower=True, far=True); save("wide.blend")
room(scale=3); save("big.blend")
bpy.ops.wm.read_factory_settings(use_empty=True); save("empty.blend")
