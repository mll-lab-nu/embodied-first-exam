"""Rebuild a rope birth archive from a released instance's own start state (instance.json soft_state: the FEM vertex
positions at reset). The release image keeps only the birth manifest of some rope bases, not its arrays. A new scene
build (another robot) needs the vertices again.  usage: make_birth.py <released instance dir> <out dir> [--check <manifest>]"""
import json, sys
from pathlib import Path
import numpy as np
from topogym.world.initial_state import save_numeric_archive, load_numeric_archive
src, out = Path(sys.argv[1]), Path(sys.argv[2])
inst = json.loads((src / "instance.json").read_text())
fem = {k: np.asarray(v["position_m"], dtype=np.float64) for k, v in inst["soft_state"].items()}
if "--check" in sys.argv:
    payload, _ = load_numeric_archive(Path(sys.argv[sys.argv.index("--check") + 1]))
    for k, v in fem.items():
        ref = np.asarray(payload["fem"][k], dtype=np.float64)
        print("CHECK", k, v.shape, ref.shape, "max abs diff m", float(np.abs(v - ref).max()) if v.shape == ref.shape else None)
m = save_numeric_archive(out, {"fem": fem}, dict(codec="soft_state_birth_v1", source="released instance soft_state at reset",
    released_state_sha=inst["state_sha"], task=inst["task"], variation_id=inst["variation_id"], seed=inst["seed"]))
print("WROTE", m, {k: list(v.shape) for k, v in fem.items()})
