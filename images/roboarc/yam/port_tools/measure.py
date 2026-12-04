"""Facts for the task texts, measured on the YAM instance: wall clock per control step, fingertip reach beyond the TCP.
  python measure.py <family> <instance.json> <out.json>"""
import sys, os, json, time, numpy as np, mujoco
os.environ.setdefault("RCB_SESSION_LOG", "")
from rcb_topogym import Session

def _frozen(instance):      # a rope instance carries its volume mesh (instance_assets/frozen_assets): install it as a bound load does
    import json as _json, pathlib as _pathlib, rcb_topogym as _tooling
    _dir = _pathlib.Path(instance).resolve().parent
    _tooling._install_frozen_assets(_dir, _json.loads((_dir / "instance.json").read_text()).get("asset_identity") or {})
fam, inst, out = sys.argv[1:4]
_frozen(inst)
s = Session(fam, instance=inst); s.reset()
t = time.time(); n = 400
for _ in range(n):
    s.step(s.hold_action())
sec = (time.time() - t) / n
w = s.env._world; m, d = w.model, w.data
res = dict(sec_per_control_step=round(sec, 4), steps=n, cpus=os.cpu_count(), omp=os.environ.get("OMP_NUM_THREADS"), control_hz=float(s.control_hz))
for arm in s.robot.arms:
    p, q = s.ee_pose(arm); p = np.asarray(p)
    b6 = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, f"{arm}/link_6"); R6 = d.xmat[b6].reshape(3, 3)
    a_l = np.asarray(s.robot.axes[arm][0], float)
    w_, x, y, z = q
    Rt = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w_), 2 * (x * z + y * w_)], [2 * (x * y + z * w_), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w_)],
                   [2 * (x * z - y * w_), 2 * (y * z + x * w_), 1 - 2 * (x * x + y * y)]])
    ap = Rt @ a_l; far = -9.
    for g in range(m.ngeom):
        bn = mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_BODY, m.geom_bodyid[g]) or ""
        if bn.startswith(arm + "/") and ("finger" in bn or "pad" in bn) and m.geom_type[g] == mujoco.mjtGeom.mjGEOM_BOX and m.geom_contype[g]:
            Rg = d.geom_xmat[g].reshape(3, 3); sz = m.geom_size[g]
            for sx in (-1, 1):
                for sy in (-1, 1):
                    for sz_ in (-1, 1):
                        c = d.geom_xpos[g] + Rg @ (np.array([sx, sy, sz_]) * sz)
                        far = max(far, float((c - p) @ ap))
    res[f"{arm}_fingertip_reach_mm"] = round(far * 1e3, 1)
json.dump(res, open(out, "w"), indent=1); print(json.dumps(res))
