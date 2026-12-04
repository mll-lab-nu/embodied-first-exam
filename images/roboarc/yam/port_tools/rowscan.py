"""rowscan.py FAMILY INSTANCE TRAJECTORY OUT.json [--every N] [--hold H]: replay a rope reference, per sampled row: rope box and
rope end points in the pair frame, tool points, finger openings, the task's own metrics (planar_clear, on_table, quiet), success."""
import json, os, sys, pathlib, dataclasses as dc
import numpy as np, mujoco
os.environ.setdefault("RCB_SESSION_LOG", "")
import rcb_topogym as T
from rcb_topogym import Session, load_trajectory
fam, inst_p, traj, out = sys.argv[1:5]
every = int(sys.argv[sys.argv.index("--every") + 1]) if "--every" in sys.argv else 20
hold = int(sys.argv[sys.argv.index("--hold") + 1]) if "--hold" in sys.argv else 0
inst = json.load(open(inst_p)); T._install_frozen_assets(pathlib.Path(inst_p).resolve().parent, inst.get("asset_identity") or {})
acts, _ = load_trajectory(traj, fam, int(inst["action_dim"]), layout=inst["action_layout"])
s = Session(fam, instance=inst_p); s.reset(); w = s.env._world; m, d = w.model, w.data
nm = lambda b: mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_BODY, b) or ""
rb = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, "robot")
kids = {s_: [b for b in range(m.nbody) if nm(b).startswith(s_ + "/") and m.body_parentid[b] == rb] for s_ in ("left", "right")}
bl, br = d.xpos[kids["left"][0]].copy(), d.xpos[kids["right"][0]].copy()
org = 0.5 * (bl + br)[:2]; lat = (bl - br)[:2] / np.linalg.norm((bl - br)[:2]); fwd = np.array([lat[1], -lat[0]])
Rx = d.xmat[rb].reshape(3, 3)[:2, 0]
if fwd @ Rx < 0: fwd = -fwd
tb = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, "table"); tg = int(m.body_geomadr[tb]); ztab = float(d.geom_xpos[tg][2] + m.geom_size[tg][2])
rg = np.array([g for g in range(m.ngeom) if "rope" in nm(m.geom_bodyid[g])]); rad = float(m.geom_size[rg[0]][0])
P = lambda xy: np.stack([(xy - org) @ fwd, (xy - org) @ lat], axis=1)
task = s.env._task if hasattr(s.env, "_task") else s.env.task
def metrics():
    try:
        r = dc.asdict(task.result).get("metrics") or {}
        return {k: r.get(k) for k in ("planar_clear", "on_table", "quiet", "max_speed_m_s", "min_clearance_m", "crossings") if k in r}
    except Exception as e:
        return {"err": repr(e)[:80]}
def snap(i):
    q = P(d.geom_xpos[rg][:, :2]); z = d.geom_xpos[rg][:, 2] - ztab
    tcp = {a: P(np.asarray(s.ee_pose(a)[0])[None, :2])[0].round(3).tolist() + [round(float(s.ee_pose(a)[0][2] - ztab), 3)] for a in s.robot.arms}
    return dict(row=i, lo=(q.min(0) - rad).round(4).tolist(), hi=(q.max(0) + rad).round(4).tolist(), end0=q[0].round(3).tolist(), end1=q[-1].round(3).tolist(),
                zmax=round(float(z.max()), 4), zmin=round(float(z.min()), 4), tcp=tcp, grip={a: round(float(s.gripper_width(a)), 4) for a in s.robot.arms},
                success=bool(s.success()), m=metrics())
rows = []; LIM = ((0.057, -0.54), (0.739, 0.54)); first = None
A = np.asarray(acts, np.float32)
for i, row in enumerate(A, 1):
    s.step(row)
    q = P(d.geom_xpos[rg][:, :2]); lo = q.min(0) - rad; hi = q.max(0) + rad
    if first is None and not (lo[0] >= LIM[0][0] and lo[1] >= LIM[0][1] and hi[0] <= LIM[1][0] and hi[1] <= LIM[1][1]): first = i
    if i % every == 0 or i == len(A): rows.append(snap(i))
    if s.episode_end is not None: break
for k in range(hold):
    if s.episode_end is not None: break
    s.step(A[-1]); 
    if (k + 1) % every == 0: rows.append(snap(len(A) + k + 1))
st = s.status()
res = dict(n=len(A), success=bool(st.get("success")), episode_end=st.get("episode_end"), state_sha=st.get("state_sha"), first_row_out=first, rows=rows)
json.dump(res, open(out, "w")); print("ROWSCAN", json.dumps({k: res[k] for k in ("n", "success", "episode_end", "state_sha", "first_row_out")}))
