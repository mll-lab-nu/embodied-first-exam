"""Oracle (realtime mode, IKEA): solution/oracle_actions.npz `ctrl` (the standard reference's rows, one per control step)
as RoboARC's realtime oracle reads them (oracle_qpos.npy beside oracle_plan.py and oracle_meta.json, in a scratch
directory), then that oracle_plan.py. Uses no privileged information at run time (only the pre-recorded rows)."""
import os, runpy, shutil
import numpy as np
HERE, W = os.path.dirname(os.path.abspath(__file__)), "/tmp/oracle"
os.makedirs(W, exist_ok=True)
for f in ("oracle_plan.py", "oracle_meta.json"):
    shutil.copy(os.path.join(HERE, f), W)
np.save(os.path.join(W, "oracle_qpos.npy"), np.load(os.path.join(HERE, "oracle_actions.npz"))["ctrl"])
runpy.run_path(os.path.join(W, "oracle_plan.py"), run_name="__main__")
