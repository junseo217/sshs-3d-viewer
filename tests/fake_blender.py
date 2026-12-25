"""가짜 Blender: blend 파일에 적힌 JSON대로 행동한다. {"refs": [...], "say": "…", "exit": 1, "sleep": 9, "glb": 바이트, "size": 배율}"""
import json
import os
import sys
import time
from pathlib import Path

args = sys.argv[1:]
blend = next(Path(a) for a in args if a.endswith(".blend"))
own = args[args.index("--") + 1:]
opt = {own[i]: own[i + 1] for i in range(len(own) - 1) if own[i].startswith("--")}
do = json.loads(blend.read_text(encoding="utf-8"))
out = Path(opt["--out"])
out.mkdir(parents=True, exist_ok=True)
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps({"blend": blend.name, "id": do.get("id"), "args": own}, ensure_ascii=False) + "\n")
time.sleep(do.get("sleep", 0))
if "say" in do:
    print(do["say"])
    sys.exit(do.get("exit", 1))
if "--only-before" in own:
    (out / "before.webp").write_text(str(do.get("id")))
    sys.exit()
saved = json.loads(Path(opt["--camera"]).read_text(encoding="utf-8")) if "--camera" in opt else None
size = do.get("size", 1)
reused = bool(saved) and saved["size"] == size
(out / "top.webp").write_text(str(do.get("id")))
glb = "--images-only" not in own
if glb:
    with open(out / "model.glb", "wb") as f:
        f.truncate(do.get("glb", 10))
deps = [{"ref": r, "found": (blend.parent / r[2:]).exists()} for r in do.get("refs", [])]
(out / "meta.json").write_text(json.dumps({
    "kind": opt["--kind"], "deps": deps, "images": ["top"], "glb": glb, "camera_reused": reused,
    "stats": {"objects": 1, "triangles": 12, "size_m": [size] * 3}, "camera": saved if reused else {"size": size}}), encoding="utf-8")
