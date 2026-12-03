"""Make a YAM reference for one base by retargeting the source reference's tool path (runs/tcp/<base>.npz) to the YAM pair.
Runs in the simulator image (YAM overlay), tooling on PYTHONPATH, on the YAM instance frozen at the planned mount.

  python retarget.py --family F --instance <yam instance.json> --trace <base>.npz --assign arm:left[,right:right] --flips 0[,1]
         --out DIR [--slow 1] [--lead 80] [--hold 240] [--first-q "q1,..,q6[;...]"]

Plan (kinematic, on a copy of the scene model): per source arm, one continuous IK branch along every source row from the
first working row on; an approach from the YAM home through a backed-off / lifted via pose chosen so that no robot geom
enters the fixed scene. Then the rows are run in the simulator: joint targets + gripper command mapped by opening width; the
other YAM arm keeps its home targets. Writes DIR/trajectory.npz (Session.save_trajectory), retarget.json, rows.npz.
"""
import argparse, json, os, sys, time
import numpy as np
ap = argparse.ArgumentParser()
ap.add_argument("--family", required=True); ap.add_argument("--instance", required=True); ap.add_argument("--trace", required=True)
ap.add_argument("--assign", required=True); ap.add_argument("--flips", default=""); ap.add_argument("--out", required=True)
ap.add_argument("--slow", type=int, default=1); ap.add_argument("--lead", type=int, default=80); ap.add_argument("--hold", type=int, default=240)
ap.add_argument("--approach-steps", type=int, default=100); ap.add_argument("--first-q", default="")
ap.add_argument("--tcp-shift", type=float, default=0.0062, help="m: the YAM TCP is held this far behind the source TCP along the approach axis, so the pad centres (6.2 mm beyond the YAM TCP) sit on the source grasp point")
ap.add_argument("--tool-shift", default="0,0", help="m: extra offset x,y of the hand in the SOURCE tool frame (x = closing x approach, y = closing), constant over the path: grasp a little further along the part")
ap.add_argument("--ki", type=float, default=0.05, help="per row: integral gain on the joint tracking error (the YAM's soft PD drives sag under a payload); 0 = off")
ap.add_argument("--ki-max", type=float, default=0.06, help="rad: bound of the integral offset per joint")
ap.add_argument("--close-extra", type=float, default=0.0, help="m: close this much further than the source's opening width")
a = ap.parse_args()
os.makedirs(a.out, exist_ok=True); os.environ.setdefault("RCB_SESSION_LOG", "")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rcb_topogym import Session
import yamkin as Y
SRC_OPEN = {"panda_robotiq": (0.085, 0.8)}     # opening width (m) at native command 0, the native command that closes it

tr = np.load(a.trace, allow_pickle=True)
SHIFT = np.array([float(v) for v in a.tool_shift.split(",")] + [-a.tcp_shift])
src_robot = str(tr["robot"])
assign = dict(x.split(":") for x in a.assign.split(","))
flips = [int(x) for x in a.flips.split(",")] if a.flips else [0] * len(assign)
first_q = [np.array([float(v) for v in x.split(",")]) for x in a.first_q.split(";")] if a.first_q else [None] * len(assign)
t0 = time.time()
s = Session(a.family, instance=a.instance); s.reset()
r = s.robot; K = Y.Kin(s)
res = dict(family=a.family, instance=a.instance, trace=a.trace, assign=assign, flips=flips, slow=a.slow, action_layout=list(s.action_layout),
           control_hz=float(s.control_hz), src_control_hz=float(tr["control_hz"]), setup_wall_s=round(time.time() - t0, 1))
assert abs(res["control_hz"] - res["src_control_hz"]) < 1e-9, "control rates differ: resample the source first"
N = len(tr["t"]); home = s.hold_action().copy(); rng = np.random.default_rng(0)

paths, plan = {}, {}
for (sa, ya), fl, fq in zip(assign.items(), flips, first_q):
    w = np.flatnonzero(Y.working_rows(tr, sa, a.lead)); i0 = int(w[0])
    P = tr[f"{sa}__tcp_pos"]; F = Y.FLIP if fl else np.eye(3)
    qs = np.full((N, 6), np.nan); prev = fq; bad = 0; hits = {}; hit_rows = 0
    for i in range(i0, N):
        Rs = Y.source_tool(tr, sa, i)
        q = K.ik(ya, P[i] + Rs @ SHIFT, Rs @ F, K.seeds(ya, P[i], prev, rng if prev is None else None), iters=80 if prev is None else 40)
        if q is None:
            bad += 1; qs[i] = prev if prev is not None else K.home[ya]
            continue
        qs[i] = q; prev = q
        if i % 4 == 0:
            cs = K.collisions({ya: q})
            hit_rows += bool(cs)
            for b1, b2, dp in cs:
                hits[f"{b1} x {b2}"] = max(hits.get(f"{b1} x {b2}", 0.), round(dp, 4))
    # approach: home -> via -> first pose; via = the first pose backed off along its approach axis and lifted
    q1 = qs[i0]; p1, R1 = K.fk(ya, q1)
    def seg_hits(qa, qb, n=24):
        return sum(bool(K.collisions({ya: qa + (qb - qa) * u})) for u in np.linspace(0., 1., n))
    options = [("direct", None, seg_hits(K.home[ya], q1))]
    for back in (0.05, 0.10, 0.15):
        for lift in (0.0, 0.05, 0.10, 0.15):
            qv = K.ik(ya, p1 - back * R1[:, 2] + np.array([0., 0., lift]), R1, [q1], iters=60)
            if qv is not None:
                options.append((f"back {back} lift {lift}", qv, seg_hits(K.home[ya], qv) + seg_hits(qv, q1, 12)))
    options.sort(key=lambda o: o[2])
    via = options[0]
    paths[ya] = (sa, i0, qs, via[1])
    d = np.abs(np.diff(qs[i0:], axis=0))
    plan[sa] = dict(yam_arm=ya, flip=fl, first_row=i0, ik_failed_rows=bad, collided_rows_of_every_4th=hit_rows, worst=hits, approach=via[0], approach_hits=via[2],
                    dq_row_max=float(d.max()), q_min=np.nanmin(qs[i0:], 0).round(4).tolist(), q_max=np.nanmax(qs[i0:], 0).round(4).tolist(),
                    margin_rad=float(np.min(np.minimum(qs[i0:] - K.lo[ya], K.hi[ya] - qs[i0:]))), first_q=q1.round(4).tolist())
res["plan"] = plan
print("PLAN", json.dumps(plan), flush=True)


def grip_cmd(sa, ya, i):
    gi = r.grip_index[ya]; lo, hi = r.limits[gi]
    cmd = float(tr[f"{sa}__gripper_cmd"][i])
    if str(tr["gripper_space"]) == "native":
        full, closed = SRC_OPEN[src_robot]; width = full * (1. - cmd / closed)
    else:
        width = cmd
    width = max(0., width - (a.close_extra if width < 0.5 * 0.085 else 0.))
    return float(np.clip(r.width_to_native(ya, width) if r.gripper_space == "native" else width, lo, hi))


def ramp(cur, goal, n):
    for k in range(1, n + 1):
        u = k / n; s.step(cur + (goal - cur) * (u * u * (3 - 2 * u)))
    return goal.copy()


s.record_start()
cur = home.copy()
via_goal = cur.copy(); goal = cur.copy()
for ya, (sa, i0, qs, qv) in paths.items():
    via_goal[r.arm_slice[ya]] = qs[i0] if qv is None else qv
    goal[r.arm_slice[ya]] = qs[i0]
    via_goal[r.grip_index[ya]] = goal[r.grip_index[ya]] = grip_cmd(sa, ya, i0)
cur = ramp(cur, via_goal, a.approach_steps)
if not np.allclose(via_goal, goal):
    cur = ramp(cur, goal, max(20, a.approach_steps // 3))
for _ in range(20):
    s.step(goal)
n_approach = s.n_steps
start = min(i0 for (_, i0, _, _) in paths.values())
track, prev, ended_at, done = [], goal.copy(), None, False
integ = {ya: np.zeros(6) for ya in paths}
for i in range(start, N):
    row = prev.copy()
    for ya, (sa, i0, qs, _) in paths.items():
        if i >= i0:
            if a.ki > 0 and i > i0:
                integ[ya] = np.clip(integ[ya] + a.ki * (qs[i - 1] - np.asarray(s.joint_positions())[r.arm_slice[ya]]), -a.ki_max, a.ki_max)
            row[r.arm_slice[ya]] = np.clip(qs[i] + integ[ya], K.lo[ya], K.hi[ya]); row[r.grip_index[ya]] = grip_cmd(sa, ya, i)
    for k in range(1, a.slow + 1):
        done = s.step(prev + (row - prev) * (k / a.slow))
        if done:
            break
    prev = row
    e = [float(np.linalg.norm(np.asarray(s.ee_pose(ya)[0]) - (tr[f"{sa}__tcp_pos"][i] + Y.source_tool(tr, sa, i) @ SHIFT))) for ya, (sa, _, _, _) in paths.items()]
    h = [1. if s.object_in_hand(ya) else 0. for ya in paths]
    track.append([i] + e + h)
    if done or s.episode_end is not None:
        ended_at = i; break
holds = 0
while s.episode_end is None and not s.episode_done and holds < a.hold:
    s.step(s.hold_action()); holds += 1
st = s.status(); actions = s.record_stop(); track = np.asarray(track); na = len(paths)
res.update(n_actions=int(len(actions)), approach_rows=int(n_approach), ended_at_source_row=ended_at, hold_rows=holds, success=bool(st.get("success")),
           episode_end=st.get("episode_end"), state_sha=st.get("state_sha"), forcing=bool(st.get("forcing")), review=bool(st.get("review")),
           progress=st.get("progress"), tcp_err_max_mm=(track[:, 1:1 + na].max(0) * 1e3).round(2).tolist(),
           tcp_err_mean_mm=(track[:, 1:1 + na].mean(0) * 1e3).round(2).tolist(), held_rows=track[:, 1 + na:].sum(0).tolist(),
           src_held_rows={sa: int((tr[f"{sa}__in_hand"] != "").sum()) for sa in assign},
           safety=json.loads(json.dumps(s.safety(), default=str)), wall_s=round(time.time() - t0, 1))
s.save_trajectory(actions, os.path.join(a.out, "trajectory.npz"), meta=dict(source="source reference's tool path retargeted to the YAM", assign=assign, flips=flips))
np.savez_compressed(os.path.join(a.out, "rows.npz"), track=track, actions=actions)
json.dump(res, open(os.path.join(a.out, "retarget.json"), "w"), indent=1, default=str)
print("RESULT", json.dumps({k: res[k] for k in ("n_actions", "success", "episode_end", "state_sha", "tcp_err_max_mm", "tcp_err_mean_mm", "held_rows", "src_held_rows", "forcing", "review", "wall_s")}, default=str), flush=True)
