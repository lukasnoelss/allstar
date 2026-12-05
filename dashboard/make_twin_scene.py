"""Export the real board layout for the dashboard's 3D twin, from the Atech SDK.

    python dashboard/make_twin_scene.py

Uses the SDK's own placement (atech.view.scene.build_scene, the code behind `atech view`) on
firmware/stepbeat/project.yaml, so the twin shows exactly our board: screen 1+2, button 3,
speaker 4+5, light grid 6, orientation sensor 7 (back), USB-C 10. Writes
dashboard/models/twin_scene.json and copies the needed .glb models next to it.
Re-run after changing modules in project.yaml.
"""

import json
import shutil
from pathlib import Path

from atech.view.scene import build_scene, glb_dir

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "dashboard" / "models"

scene = build_scene(ROOT / "firmware" / "stepbeat")
entries = [{"name": scene["board"]["name"], "glb": scene["board"]["glb"], "pos": [0, 0, 0], "quat": [1, 0, 0, 0], "kind": "board"}]
entries += [{"name": m["name"], "glb": m["glb"], "pos": m["pos"], "quat": m["quat"], "ports": m["ports"], "kind": "module"}
            for m in scene["modules"]]
entries += [{"name": f["name"], "glb": f["glb"], "pos": f["pos"], "quat": f["quat"], "ports": f["ports"], "kind": "fixed"}
            for f in scene["fixed"]]
OUT.mkdir(exist_ok=True)
for e in entries:
    name = Path(e["glb"]).name
    shutil.copyfile(glb_dir() / name, OUT / name)
    e["glb"] = f"models/{name}"
(OUT / "twin_scene.json").write_text(json.dumps({"board": scene["board"]["id"], "entries": entries}, indent=1))
print(f"wrote {OUT / 'twin_scene.json'}: " + ", ".join(f"{e['name']} {'+'.join(p[5:] for p in e.get('ports', []))}" for e in entries))
