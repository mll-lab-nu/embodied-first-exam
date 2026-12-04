#!/usr/bin/env python3
"""make-instance for a YAM port of a rope base (knot_untying, rope_threading), keeping the released rope volume.

usage: python make_instance_frozen.py <released instance dir> make-instance ... (the arguments of ../make_instance.py)

The rope's volume mesh comes from tetgen, whose interior points depend on the CPU's instruction-set class, so a released
rope instance carries the mesh it was frozen with (instance_assets/frozen_assets/rope_volume.npz) and the tooling installs
it when it loads the instance. A new build for another robot must use the same mesh: this entry installs the released
instance's frozen assets before the build (the tooling's own _install_frozen_assets) and copies them next to the new
instance, so the YAM instance builds the same rope on every CPU, as the released one does.
"""
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, "/opt/robotangle/yam")
import make_instance  # noqa: F401,E402  (adds robot_id / robot_mount to the tooling's build options)
import rcb_topogym as tooling  # noqa: E402

src = Path(sys.argv.pop(1)).resolve()
released = json.loads((src / "instance.json").read_text())
tooling._install_frozen_assets(src, released.get("asset_identity") or {})
rc = tooling.main()
if not rc and hasattr(make_instance, "record_station"):
    make_instance.record_station(sys.argv[1:])     # the puzzle's place on the YAMLab table, as ../make_instance.py records it
frozen = src / "instance_assets" / "frozen_assets"
if "--out" in sys.argv and frozen.is_dir():
    out = Path(sys.argv[sys.argv.index("--out") + 1]).resolve()
    new = json.loads(out.read_text())
    for p in sorted(frozen.iterdir()):
        if p.is_file():
            if new["asset_identity"].get(p.name) != released["asset_identity"].get(p.name):
                raise SystemExit(f"{p.name}: the new instance was not built from the released frozen asset")
            (out.parent / "instance_assets" / "frozen_assets").mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, out.parent / "instance_assets" / "frozen_assets" / p.name)
if not rc:
    make_instance.record_station(sys.argv[1:])     # the puzzle placement on the YAMLab table (yamlab_station), as ../make_instance.py
sys.exit(rc)
