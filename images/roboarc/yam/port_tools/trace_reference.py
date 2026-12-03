"""Replay a RoboARC reference like the grader (grade.py: Session.replay(grading=True)) and log the tool pose per control row.
usage (in the release image, /tests staged as tests/Dockerfile does):
  python trace.py --family F --instance /tests/instance.json --traj T --base B --out /out [--no-log]
"""
import argparse, json, os, sys, time, traceback
import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument("--family", required=True); ap.add_argument("--instance", required=True); ap.add_argument("--traj", required=True)
ap.add_argument("--base", required=True); ap.add_argument("--out", required=True)
ap.add_argument("--no-log", action="store_true"); ap.add_argument("--budget-s", type=float, default=1620.)
a = ap.parse_args()
os.environ["RCB_SESSION_LOG"] = ""
T0 = time.time()
sys.path.insert(0, "/tests")
import rcb_topogym as R
from rcb_topogym import Session, load_trajectory, MAX_STEPS

res = {"base": a.base, "family": a.family, "errors": []}
inst = json.load(open(a.instance))
acts, _ = load_trajectory(a.traj, a.family, int(inst["action_dim"]), layout=inst["action_layout"])
s = Session(a.family, instance=a.instance, strict=True, max_steps=MAX_STEPS + 1000)
res.update(instance_matches=bool(s.instance_matches), instance_exact=bool(s.instance_exact),
           instance_generated=bool(getattr(s, "instance_generated", False)), setup_wall_s=round(time.time() - T0, 1))
r = s.robot; arms = list(r.arms); layout = s.action_layout
rows = {k: [] for k in ("t", "physics_steps", "q_all", "effort_all", "target_all", "hold", "progress")}
per = {arm: {k: [] for k in ("tcp_pos", "tcp_quat_wxyz", "gripper_width", "in_hand")} for arm in arms}

def in_hands():
    g = s.env._world.read_state().get("grasp") or {}
    out = {}
    for arm in arms:
        b = ((g.get("hands") or {}).get(arm) or {}).get("binding")
        out[arm] = str(b["target"][0]) if b else ""
    return out

def log(hold=0):
    if a.no_log:
        return
    rows["t"].append(s.sim_time_s); rows["physics_steps"].append(s.physics_steps); rows["hold"].append(hold)
    rows["progress"].append(s._reward)
    rows["q_all"].append(s.joint_positions())
    try:
        rows["effort_all"].append(s.joint_efforts())
    except Exception as exc:  # noqa: BLE001
        if not rows["effort_all"] and "effort" not in str(res["errors"]):
            res["errors"].append("effort: " + repr(exc)[:200])
    rows["target_all"].append(np.asarray(s._targets, dtype=np.float64).copy())
    ih = in_hands()
    for arm in arms:
        p, q = s.ee_pose(arm)
        per[arm]["tcp_pos"].append(p); per[arm]["tcp_quat_wxyz"].append(q)
        per[arm]["gripper_width"].append(s.gripper_width(arm)); per[arm]["in_hand"].append(ih[arm])

s.reset()
objects0 = s.objects()
try:
    spec = s.robot_spec()
except Exception as exc:  # noqa: BLE001
    spec = {"error": repr(exc)[:200]}
table_z = s.table_z()
log()            # row 0 = the frozen initial state, before any action
policy = R._GradingReplay(s) if a.family in R.REPLAY_TOLERANCES else None
t0 = time.time(); stopped = None
try:
    try:
        for i, row in enumerate(np.asarray(acts, dtype=np.float32)):
            done = s.step(row)
            log()
            if done:
                break
            if time.time() - T0 > a.budget_s:
                stopped = f"wall budget {a.budget_s:.0f} s reached at row {i + 1} of {len(acts)}"; break
        n_rows = s.n_steps
        if policy is not None and stopped is None and not (s.episode_end is not None or s.episode_done):
            for t in policy.thresholds.values():
                R._set_parameter(policy.task.config, t["parameter"], t["replay"])
            policy.relaxed = True
            while s.episode_end is None and not s.episode_done and policy.hold_steps < policy.hold_limit:
                s.step(s.hold_action()); policy.hold_steps += 1
                log(1)
    finally:
        if policy is not None:
            policy.remove()
    st = s.status()
    if policy is not None:
        st["grading"] = policy.record(n_rows)
except Exception as exc:  # noqa: BLE001
    traceback.print_exc()
    res["errors"].append("replay: " + repr(exc)[:300]); st = {"success": False}; n_rows = s.n_steps
wall = time.time() - t0
goal = R.strict_goal([st])
res.update(robot=s.env._robot.description.robot_id, arms=arms, action_layout=layout, gripper_space=r.gripper_space,
           control_hz=float(s.control_hz), n_actions=int(len(acts)), n_rows=int(n_rows), hold_steps=int(policy.hold_steps) if policy else 0,
           sim_seconds=float(s.sim_time_s), wall_seconds=round(wall, 1), success=bool(st.get("success")),
           strict_goal=bool(goal is not None), episode_end=st.get("episode_end"), state_sha=st.get("state_sha"),
           review=bool(st.get("review")), forcing=bool(st.get("forcing")), table_z=table_z, stopped=stopped, logged=not a.no_log)
if stopped:
    res["errors"].append("skipped: " + stopped)

if not a.no_log:
    N = len(rows["t"])
    q_all = np.asarray(rows["q_all"]); tgt = np.asarray(rows["target_all"])
    eff = np.asarray(rows["effort_all"]) if len(rows["effort_all"]) == N else None
    out = dict(base=a.base, family=a.family, robot=res["robot"], arms=np.array(arms), control_hz=res["control_hz"],
               action_layout=np.array(layout), gripper_space=r.gripper_space, success=res["success"],
               strict_goal=res["strict_goal"], t=np.asarray(rows["t"]), physics_steps=np.asarray(rows["physics_steps"]),
               hold_row=np.asarray(rows["hold"], dtype=np.int8), progress=np.asarray(rows["progress"], dtype=np.float32),
               q_all=q_all, target_all=tgt, objects0=json.dumps(objects0), robot_spec=json.dumps(R._plain(spec) if hasattr(R, "_plain") else spec, default=str),
               table_z=np.nan if table_z is None else table_z, row0_is_initial_state=True, tcp_frame="world")
    if eff is not None:
        out["effort_all"] = eff
    summ = {}
    for arm in arms:
        sl, gi = r.arm_slice[arm], r.grip_index[arm]
        P = np.asarray(per[arm]["tcp_pos"]); W = np.asarray(per[arm]["gripper_width"]); H = np.array(per[arm]["in_hand"], dtype=str)
        out[f"{arm}__tcp_pos"] = P; out[f"{arm}__tcp_quat_wxyz"] = np.asarray(per[arm]["tcp_quat_wxyz"])
        out[f"{arm}__gripper_width"] = W; out[f"{arm}__in_hand"] = H
        out[f"{arm}__q"] = q_all[:, sl]; out[f"{arm}__q_target"] = tgt[:, sl]; out[f"{arm}__gripper_cmd"] = tgt[:, gi]
        out[f"{arm}__joint_names"] = np.array(layout[sl])
        if eff is not None:
            out[f"{arm}__effort"] = eff[:, sl]; out[f"{arm}__gripper_effort"] = eff[:, gi]
        held = H != ""
        summ[arm] = dict(tcp_min=P.min(0).round(4).tolist(), tcp_max=P.max(0).round(4).tolist(),
                         gripper_cmd_min=float(tgt[:, gi].min()), gripper_cmd_max=float(tgt[:, gi].max()),
                         gripper_width_min=float(W.min()), gripper_width_max=float(W.max()),
                         min_width_while_holding=float(W[held].min()) if held.any() else None,
                         rows_holding=int(held.sum()), held_objects=sorted(set(H[held].tolist())),
                         max_abs_effort=None if eff is None else np.abs(eff[:, sl]).max(0).round(3).tolist(),
                         max_abs_gripper_effort=None if eff is None else float(np.abs(eff[:, gi]).max()),
                         q_min=q_all[:, sl].min(0).round(4).tolist(), q_max=q_all[:, sl].max(0).round(4).tolist())
    res["per_arm"] = summ; res["logged_rows"] = N
    np.savez_compressed(os.path.join(a.out, a.base + ".npz"), **out)
json.dump(res, open(os.path.join(a.out, a.base + (".nolog" if a.no_log else "") + ".json"), "w"), indent=1, default=str)
print(json.dumps({k: res[k] for k in ("base", "robot", "n_rows", "hold_steps", "sim_seconds", "wall_seconds", "success", "strict_goal", "state_sha", "errors")}), flush=True)
try:
    s.close()
except Exception:  # noqa: BLE001
    pass
