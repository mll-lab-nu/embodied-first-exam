"""Complete a partial reference trace (trace_reference.py stopped by its wall budget) without simulating the rest:
for the rows after the traced part the tool pose is the forward kinematics of the commanded joint targets on the source
robot (no physics), the gripper width is the commanded one, and a hand counts as holding while its command is at or below
the largest command it had while holding in the traced part. The traced rows are kept as they are.
  python trace_tail.py --family F --instance <source instance.json> --traj <reference> --partial <base>.npz --out <full>.npz
Prints the FK-versus-traced tool error on the traced rows (how good the stand-in is)."""
import argparse, json, os, sys
import numpy as np, mujoco
ap = argparse.ArgumentParser()
for k in ("family", "instance", "traj", "partial", "out"): ap.add_argument("--" + k, required=True)
a = ap.parse_args(); os.environ["RCB_SESSION_LOG"] = ""
from rcb_topogym import Session, load_trajectory
tr = dict(np.load(a.partial, allow_pickle=True)); inst = json.load(open(a.instance))
acts, _ = load_trajectory(a.traj, a.family, int(inst["action_dim"]), layout=inst["action_layout"]); acts = np.asarray(acts, np.float64)
s = Session(a.family, instance=a.instance); s.reset(); w = s.env._world; m, d = w.model, w.data; r = s.robot; arms = list(r.arms); layout = list(s.action_layout)
adr = {}
for i, n in enumerate(layout):
    j = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, n)
    if j >= 0: adr[i] = int(m.jnt_qposadr[j])
def fk(row):
    for i, q in adr.items(): d.qpos[q] = row[i]
    mujoco.mj_kinematics(m, d); mujoco.mj_comPos(m, d) if hasattr(mujoco, "mj_comPos") else None
    return {arm: s.ee_pose(arm) for arm in arms}
N0 = len(tr["t"]); n_traced = N0 - 1                     # row 0 = initial state, row i = after action i-1
err = {arm: [] for arm in arms}
for i in range(1, N0, max(1, N0 // 60)):
    p = fk(acts[i - 1])
    for arm in arms: err[arm].append(float(np.linalg.norm(np.asarray(p[arm][0]) - tr[f"{arm}__tcp_pos"][i])))
print("FK vs traced tool point on the traced rows, mm:", {arm: dict(mean=round(1e3 * float(np.mean(v)), 1), max=round(1e3 * float(np.max(v)), 1)) for arm, v in err.items()}, flush=True)
dt = 1. / float(tr["control_hz"]); add = {arm: dict(p=[], q=[], w=[], h=[], c=[]) for arm in arms}
for arm in arms:
    held = tr[f"{arm}__in_hand"] != ""; cmd = tr[f"{arm}__gripper_cmd"]
    add[arm]["thr"] = float(cmd[held].max()) + 1e-9 if held.any() else -1.; add[arm]["name"] = str(tr[f"{arm}__in_hand"][held][0]) if held.any() else ""
    wd, cm = tr[f"{arm}__gripper_width"][1:], cmd[1:]; add[arm]["fit"] = np.polyfit(cm, wd, 1) if np.ptp(cm) > 0 else np.array([0., float(wd.mean())])
for k in range(n_traced, len(acts)):
    p = fk(acts[k])
    for arm in arms:
        c = float(acts[k][r.grip_index[arm]]); A = add[arm]
        A["p"].append(np.asarray(p[arm][0], float)); A["q"].append(np.asarray(p[arm][1], float)); A["c"].append(c)
        A["w"].append(float(np.polyval(A["fit"], c))); A["h"].append(A["name"] if c <= A["thr"] else "")
out = {k: v for k, v in tr.items() if not any(k.startswith(arm + "__") for arm in arms) and k not in ("t", "q_all", "target_all", "effort_all", "physics_steps", "hold_row", "progress")}
n_add = len(acts) - n_traced; out["t"] = np.concatenate([tr["t"], tr["t"][-1] + dt * np.arange(1, n_add + 1)]); out["traced_rows"] = N0; out["tail"] = "forward kinematics of the commanded targets"
for arm in arms:
    A = add[arm]
    out[f"{arm}__tcp_pos"] = np.concatenate([tr[f"{arm}__tcp_pos"], np.asarray(A["p"]).reshape(-1, 3)])
    out[f"{arm}__tcp_quat_wxyz"] = np.concatenate([tr[f"{arm}__tcp_quat_wxyz"], np.asarray(A["q"]).reshape(-1, 4)])
    out[f"{arm}__gripper_width"] = np.concatenate([tr[f"{arm}__gripper_width"], np.asarray(A["w"])])
    out[f"{arm}__gripper_cmd"] = np.concatenate([tr[f"{arm}__gripper_cmd"], np.asarray(A["c"])])
    out[f"{arm}__in_hand"] = np.concatenate([tr[f"{arm}__in_hand"].astype(str), np.array(A["h"], dtype=str)]).astype(str)
    print(arm, "tail rows", n_add, "holding in the tail", int(sum(1 for x in A["h"] if x)), "hold threshold", A["thr"])
np.savez_compressed(a.out, **out); print("WROTE", a.out, len(out["t"]), "rows")
