"""retarget_windows.py (Lane H, hedgehog-in-cage-08): retarget.py plus
- per-arm row windows: --assign "arm:right@0:700,arm:left@700:2962" splits ONE source arm between the two YAM arms between two holds
  (each YAM arm follows the source tool path only inside its window; before it, home and a ramp to its first pose (--win-ramp); after
  it, a back-off along its own approach axis (--win-retreat) and a ramp home); --tool-shift-arm: per-arm pad offsets;
- --lock-object on the first hold of the object inside each window (--lock-arms), ended --lock-tail rows after that hold;
- --final-pick arm:row: from that source row a scripted finish: (QN_FP_DROP m) carry the held part on along the source part's last
  direction of travel and let it fall, then pick it where it lies by a spike-axis grasp chosen by IK + collision search, lift to
  QN_FP_Z, carry the part's centre over the goal centre and lower it until it touches (or until the episode succeeds);
- grasp turns per source row through yamkin's QN_TOOL_ROT_SEG keyframes; --stop-row for grasp trials.
The text of retarget.py's own docstring follows.
"""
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
ap.add_argument("--lock-object", default="", help="entity name: once the hand holds it (during the source's dwell after its grasp), the rest of the path is re-solved so that the OBJECT, as it really sits in the YAM hand, follows the source object's path (the hand offset is measured, not assumed). For parts whose far end must meet a fixture (a key, a peg)")
ap.add_argument("--max-step", type=float, default=0.0, help="rad: an arm joint target moves at most this far per recorded row (0 = off). The standard service moves a target at most 0.04 rad per control step, so a reference with a larger step does not replay there row for row")
ap.add_argument("--lock-tol", default="2e-4,0.05", help="m,deg: IK tolerance of the re-solved rows")
ap.add_argument("--lock-ki", type=float, default=0.0, help="per row: integral gain on the locked object's own pose error (measured object against the source object's path), applied to the hand target; 0 = off")
ap.add_argument("--lock-ki-max", default="0.004,1.5", help="m,deg: bound of that correction")
ap.add_argument("--lock-finish", default="", help="mm,rows,gain: after the last source row, carry the locked object this far further along its last direction of travel (over `rows` rows), then yield to what it touches: the hand target moves along the net contact force on the object (gain m per N per row) so that it rests instead of pressing. For insertions whose success needs depth and a part that is not pressed on its bore")
ap.add_argument("--tool-shift-arm", default="", help="yam_arm:x,y[;yam_arm:x,y]: per-arm --tool-shift (overrides it for that arm)")
ap.add_argument("--lock-tail", type=int, default=40, help="rows after the locked hold that keep the measured hand offset")
ap.add_argument("--lock-arms", default="", help="yam arms (comma) that take the --lock-object lock; default every arm whose window holds it")
ap.add_argument("--win-retreat", default="0.05,0.02,40", help="m,m,rows: a window that ends before the last row first backs the open hand off along its own approach axis (and up) over `rows` rows, then ramps home")
ap.add_argument("--final-pick", default="", help="arm:row[:entity:link]: scripted pick-and-place of the part from that source row (Lane H)")
ap.add_argument("--stop-row", type=int, default=0, help="stop after this source row (grasp trials; the reference is not usable)")
ap.add_argument("--win-ramp", type=int, default=120, help="rows: a windowed arm ramps home -> first pose and last pose -> home over this many rows")
ap.add_argument("--src-obj", default="", help="srcobj.npz of the source reference: with --lock-object, the locked object follows the SOURCE OBJECT path as recorded (the object may have settled or moved before the source grasp; the first version assumed its start pose)")
a = ap.parse_args()
os.makedirs(a.out, exist_ok=True); os.environ.setdefault("RCB_SESSION_LOG", "")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rcb_topogym import Session
import yamkin as Y

tr = np.load(a.trace, allow_pickle=True)
SHIFT = np.array([float(v) for v in a.tool_shift.split(",")] + [-a.tcp_shift])
SHIFTS = {}
for _p in [x for x in a.tool_shift_arm.split(";") if x]:
    _a, _v = _p.split(":"); SHIFTS[_a] = np.array([float(v) for v in _v.split(",")] + [-a.tcp_shift])
src_robot = str(tr["robot"])
SRC_SPEC = json.loads(str(tr["robot_spec"]))
ENTRIES = []
for _x in a.assign.split(","):
    _sa, _rest = _x.split(":", 1)
    _ya, _w = (_rest.split("@") + [""])[:2]
    _w0, _w1 = (int(v) for v in _w.split(":")) if _w else (0, 10 ** 9)
    ENTRIES.append((_sa, _ya, _w0, _w1))
assign = {}
for _sa, _ya, _w0, _w1 in ENTRIES:
    assign.setdefault(_sa, _ya)
WIN = {}
flips = [int(x) for x in a.flips.split(",")] if a.flips else [0] * len(ENTRIES)
first_q = [np.array([float(v) for v in x.split(",")]) for x in a.first_q.split(";")] if a.first_q else [None] * len(ENTRIES)
t0 = time.time()
s = Session(a.family, instance=a.instance); s.reset()
r = s.robot; K = Y.Kin(s)
res = dict(family=a.family, instance=a.instance, trace=a.trace, assign=assign, flips=flips, slow=a.slow, action_layout=list(s.action_layout),
           control_hz=float(s.control_hz), src_control_hz=float(tr["control_hz"]), setup_wall_s=round(time.time() - t0, 1))
assert abs(res["control_hz"] - res["src_control_hz"]) < 1e-9, "control rates differ: resample the source first"
N = len(tr["t"]); home = s.hold_action().copy(); rng = np.random.default_rng(0)

paths, plan = {}, {}
for (sa, ya, w0_, w1_), fl, fq in zip(ENTRIES, flips, first_q):
    w = np.flatnonzero(Y.working_rows(tr, sa, a.lead)); w = w[(w >= w0_) & (w < w1_)]; i0 = int(w[0]); w1_ = min(w1_, N); WIN[ya] = (i0, w1_)
    P = tr[f"{sa}__tcp_pos"]; F = Y.FLIP if fl else np.eye(3)
    qs = np.full((N, 6), np.nan); prev = fq; bad = 0; hits = {}; hit_rows = 0
    for i in range(i0, w1_):
        Rs = Y.source_tool(tr, sa, i)
        q = K.ik(ya, P[i] + Rs @ SHIFTS.get(ya, SHIFT), Rs @ F, K.seeds(ya, P[i], prev, rng if prev is None else None), iters=80 if prev is None else 40)
        if q is None:
            bad += 1; qs[i] = prev if prev is not None else K.home[ya]
            continue
        qs[i] = q; prev = q
        if i % 4 == 0:
            cs = K.collisions({ya: q}, fingers={ya: float(tr[f"{sa}__gripper_width"][i]) / 2.})
            hit_rows += bool(cs)
            for b1, b2, dp in cs:
                hits[f"{b1} x {b2}"] = max(hits.get(f"{b1} x {b2}", 0.), round(dp, 4))
    # approach: home -> via -> first pose; via = the first pose backed off along its approach axis and lifted
    q1 = qs[i0]; p1, R1 = K.fk(ya, q1)
    def seg_hits(qa, qb, n=24):
        return sum(bool(K.collisions({ya: qa + (qb - qa) * u}, fingers={ya: float(tr[f"{sa}__gripper_width"][i0]) / 2.})) for u in np.linspace(0., 1., n))
    options = [("direct", None, seg_hits(K.home[ya], q1))]
    for back in (0.05, 0.10, 0.15):
        for lift in (0.0, 0.05, 0.10, 0.15):
            qv = K.ik(ya, p1 - back * R1[:, 2] + np.array([0., 0., lift]), R1, [q1], iters=60)
            if qv is not None:
                options.append((f"back {back} lift {lift}", qv, seg_hits(K.home[ya], qv) + seg_hits(qv, q1, 12)))
    options.sort(key=lambda o: o[2])
    via = options[0]
    paths[ya] = (sa, i0, qs, via[1])
    d = np.abs(np.diff(qs[i0:w1_], axis=0))
    plan[f"{sa}->{ya}"] = dict(yam_arm=ya, flip=fl, first_row=i0, ik_failed_rows=bad, collided_rows_of_every_4th=hit_rows, worst=hits, approach=via[0], approach_hits=via[2],
                    dq_row_max=float(d.max()), q_min=np.nanmin(qs[i0:w1_], 0).round(4).tolist(), q_max=np.nanmax(qs[i0:w1_], 0).round(4).tolist(), window=[i0, w1_],
                    margin_rad=float(np.min(np.minimum(qs[i0:w1_] - K.lo[ya], K.hi[ya] - qs[i0:w1_]))), first_q=q1.round(4).tolist())
res["plan"] = plan
RETREAT = {}
_bd, _up, _nr = (float(v) for v in a.win_retreat.split(","))
for ya, (sa, i0, qs, _) in paths.items():
    _w1 = WIN[ya][1]
    if _w1 >= N or _nr <= 0:
        continue
    q_ = qs[_w1 - 1].copy(); p_, R_ = K.fk(ya, q_); L_ = []
    for k in range(1, int(_nr) + 1):
        u = k / _nr; u = u * u * (3 - 2 * u)
        qn = K.ik(ya, p_ - R_[:, 2] * _bd * u + np.array([0., 0., _up * u]), R_, [q_], iters=60)
        q_ = qn if qn is not None else q_; L_.append(q_.copy())
    RETREAT[ya] = L_
    plan[[k for k in plan if k.endswith("->" + ya)][0]]["retreat_rows"] = len(L_)
print("PLAN", json.dumps(plan), flush=True)


def grip_cmd(sa, ya, i):
    gi = r.grip_index[ya]; lo, hi = r.limits[gi]
    cmd = float(tr[f"{sa}__gripper_cmd"][i])
    g = SRC_SPEC["grippers"][sa]
    if str(tr["gripper_space"]) == "native":      # the source's own drive coordinate -> its opening width
        frac = (cmd - float(g["closed_target"])) / (float(g["open_target"]) - float(g["closed_target"]))
        width = float(np.clip(frac, 0., 1.)) * float(g["opening_m"][1])
    else:
        width = cmd
    width = max(0., width - (a.close_extra if width < 0.5 * 0.085 else 0.))
    return float(np.clip(r.width_to_native(ya, width) if r.gripper_space == "native" else width, lo, hi))


def ramp(cur, goal, n):
    for k in range(1, n + 1):
        u = k / n; s.step(cur + (goal - cur) * (u * u * (3 - 2 * u)))
    return goal.copy()


SRC_OPEN_HIGH = True       # the YAM's native gripper command: the upper limit is open (0 = closed)
def T44(p, R):
    M = np.eye(4); M[:3, :3] = R; M[:3, 3] = p
    return M


KEY0 = None; INIT_BODY = {}
if a.lock_object:
    _d0 = s.env._world.data
    INIT_BODY = {b: T44(np.array(_d0.xpos[b]), Y.q2m(np.array(_d0.xquat[b]))) for b in range(s.env._world.model.nbody)}
    _o = s.objects()[a.lock_object]
    KEY0 = np.eye(4); KEY0[:3, :3] = Y.q2m(np.asarray(_o["orientation_wxyz"], float)); KEY0[:3, 3] = np.asarray(_o["position"], float)
s.record_start()
cur = home.copy()
via_goal = cur.copy(); goal = cur.copy()
_start0 = min(i0 for (_, i0, _, _) in paths.values())
for ya, (sa, i0, qs, qv) in paths.items():
    if i0 > _start0:
        continue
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
integ = {ya: np.zeros(6) for ya in paths}; was_held = {}; objlog = []; LOCK_A = {}; LOCK_B = {}; CORR = {ya: [np.zeros(3), np.zeros(3)] for ya in paths}
def T44(p, R):
    M = np.eye(4); M[:3, :3] = R; M[:3, 3] = p
    return M


LOCK_BODY = {}        # entity name -> the MuJoCo body the hand holds (the grasped link), set when the lock is taken


def obj_pose(name):
    if name in LOCK_BODY:
        d_ = s.env._world.data; b_ = LOCK_BODY[name]
        return T44(np.array(d_.xpos[b_]), Y.q2m(np.array(d_.xquat[b_])))
    o = s.objects()[name]
    return T44(np.asarray(o["position"], float), Y.q2m(np.asarray(o["orientation_wxyz"], float)))


LOCK = {}; LOCK_SRC = {}; LOCK_END = {}
if a.lock_object:
    for ya, (sa, i0, qs, _) in paths.items():
        held = np.flatnonzero(tr[f"{sa}__in_hand"] == a.lock_object)
        held = held[(held >= WIN[ya][0]) & (held < WIN[ya][1])]          # the first hold of the object inside this arm's window
        if len(held) and (not a.lock_arms or ya in a.lock_arms.split(",")):
            _g = int(held[0]); _e = _g
            while _e < N and str(tr[f"{sa}__in_hand"][_e]) == a.lock_object:
                _e += 1
            LOCK_END[ya] = min(N, _e + a.lock_tail)                                # the re-solved (object-locked) rows end 40 rows after that hold
            g = int(held[0]); P_ = tr[f"{sa}__tcp_pos"]
            still = [j for j in range(g, min(N, g + 60)) if np.linalg.norm(P_[j] - P_[g]) < 2e-4 and np.abs(Y.rotvec(Y.source_tool(tr, sa, j) @ Y.source_tool(tr, sa, g).T)).max() < 1e-3]
            LOCK[ya] = still[-1] if still else g; LOCK_SRC[ya] = g
res["lock_rows"] = dict(LOCK)
FP = a.final_pick.split(":") if a.final_pick else None
for i in range(start, N):
    if a.stop_row and i >= a.stop_row:
        ended_at = i; break
    if FP and i >= int(FP[1]):
        ended_at = i; break
    row = prev.copy()
    for ya, gl in LOCK.items():
        if i >= gl and ya not in LOCK_A and i < gl + 400:
            sa, i0, qs, _ = paths[ya]; F_ = Y.FLIP if flips[list(assign).index(sa)] else np.eye(3)
            if s.object_in_hand(ya) != a.lock_object:
                if i == gl:
                    print("LOCK", f"row {i}: the {ya} hand does not hold {a.lock_object} yet ({s.object_in_hand(ya)!r}); waiting up to 400 rows", flush=True)
                continue
            import mujoco as _mj
            _b = (((s.env._world.read_state().get("grasp") or {}).get("hands") or {}).get(ya) or {}).get("binding") or {}
            _bid = _mj.mj_name2id(s.env._world.model, _mj.mjtObj.mjOBJ_BODY, f"{_b['target'][0]}::{_b['target'][1]}") if _b.get("target") else -1
            if _bid >= 0:                       # the grasped link (a rope or cable: one of many), with its own start pose
                LOCK_BODY[a.lock_object] = _bid; KEY0 = INIT_BODY[_bid]
            res["lock_link"] = list(_b.get("target") or [])
            if a.src_obj:
                _so = np.load(a.src_obj, allow_pickle=True); _bn = f"{_b['target'][0]}::{_b['target'][1]}"; _bi = [k_ for k_, b_ in enumerate(_so["bodies"]) if str(b_) == _bn][0]
                KEY0 = T44(_so["pos"][LOCK_SRC[ya], _bi], Y.q2m(_so["quat"][LOCK_SRC[ya], _bi]))
            qm = np.asarray(s.joint_positions())[r.arm_slice[ya]]
            Hm = T44(*K.fk(ya, qm)); Km = obj_pose(a.lock_object)
            gs_ = LOCK_SRC[ya]                 # the source's own grasp row: there the source object still has its start pose
            Sg = T44(tr[f"{sa}__tcp_pos"][gs_], Y.source_tool(tr, sa, gs_) @ F_)
            G = np.linalg.inv(Sg) @ KEY0 @ np.linalg.inv(Km) @ Hm       # source tool frame -> the YAM hand that puts the object on the source object's path
            shift_obj = np.linalg.inv(KEY0) @ Km
            LOCK_B[ya] = np.linalg.inv(Km) @ Hm                    # the YAM hand in the object's frame, as measured
            LOCK_A[ya] = np.linalg.inv(Sg) @ KEY0                  # the object in the source tool frame: its path is S(j) @ this
            tp, trd = (float(v) for v in a.lock_tol.split(",")); bad = 0; pq = qm.copy(); dev = 0.
            for j in range(i + 1, LOCK_END.get(ya, N)):
                Tj = T44(tr[f"{sa}__tcp_pos"][j], Y.source_tool(tr, sa, j) @ F_) @ G
                q = K.ik(ya, Tj[:3, 3], Tj[:3, :3], [pq], iters=120, tol_p=tp, tol_r=np.deg2rad(trd))
                if q is None:
                    q = K.ik(ya, Tj[:3, 3], Tj[:3, :3], [pq], iters=120)
                    bad += 1
                if q is None:
                    q = pq
                dev = max(dev, float(np.abs(q - qs[j]).max())); qs[j] = q; pq = q
            integ[ya][:] = 0.; qs[i] = qm       # the hand is where it is: the re-solved path starts from the measured joints
            res["lock"] = dict(row=i, arm=ya, object_shift_mm=round(float(np.linalg.norm(shift_obj[:3, 3])) * 1e3, 2),
                               object_turn_deg=round(float(np.degrees(np.linalg.norm(Y.rotvec(shift_obj[:3, :3])))), 3),
                               hand_offset_mm=(G[:3, 3] * 1e3).round(2).tolist(), hand_turn_deg=round(float(np.degrees(np.linalg.norm(Y.rotvec(G[:3, :3])))), 3),
                               loose_rows=bad, max_joint_change_rad=round(dev, 4))
            print("LOCK", json.dumps(res["lock"]), flush=True)
    for ya, gl in LOCK.items():          # locked object: the hand target of this row from the object's measured error so far
        if a.lock_ki > 0 and ya in LOCK_A and i > res["lock"]["row"] and s.object_in_hand(ya) == a.lock_object:
            sa_, _, qs_, _ = paths[ya]; F_ = Y.FLIP if flips[list(assign).index(sa_)] else np.eye(3)
            want_prev = T44(tr[f"{sa_}__tcp_pos"][i - 1], Y.source_tool(tr, sa_, i - 1) @ F_) @ LOCK_A[ya]; got = obj_pose(a.lock_object)
            cp_max, cr_max = float(a.lock_ki_max.split(",")[0]), np.deg2rad(float(a.lock_ki_max.split(",")[1]))
            CORR[ya][0] = np.clip(CORR[ya][0] + a.lock_ki * (want_prev[:3, 3] - got[:3, 3]), -cp_max, cp_max)
            CORR[ya][1] = np.clip(CORR[ya][1] + a.lock_ki * Y.rotvec(want_prev[:3, :3] @ got[:3, :3].T), -cr_max, cr_max)
            want = T44(tr[f"{sa_}__tcp_pos"][i], Y.source_tool(tr, sa_, i) @ F_) @ LOCK_A[ya]
            th = float(np.linalg.norm(CORR[ya][1])); Rc_ = np.eye(3)
            if th > 1e-12:
                k_ = CORR[ya][1] / th; Kx = np.array([[0, -k_[2], k_[1]], [k_[2], 0, -k_[0]], [-k_[1], k_[0], 0]])
                Rc_ = np.eye(3) + np.sin(th) * Kx + (1 - np.cos(th)) * Kx @ Kx
            Wc = T44(want[:3, 3] + CORR[ya][0], Rc_ @ want[:3, :3]) @ LOCK_B[ya]
            tp_, trd_ = (float(v) for v in a.lock_tol.split(","))
            q_ = K.ik(ya, Wc[:3, 3], Wc[:3, :3], [qs_[i - 1]], iters=120, tol_p=tp_, tol_r=np.deg2rad(trd_))
            if q_ is not None:
                qs_[i] = q_
            else:
                res["lock_ik_misses"] = res.get("lock_ik_misses", 0) + 1; qs_[i] = qs_[i - 1]
    for ya, (sa, i0, qs, qv_) in paths.items():
        _w0, _w1 = WIN[ya]; hq = home[r.arm_slice[ya]]; R_ = a.win_ramp
        if i < _w0 and i0 > start:             # late arm: home, then the approach ramp (via the planner's approach point) ending at its first row
            if i >= _w0 - R_:
                u = (i - (_w0 - R_) + 1) / R_
                tgt = qs[_w0] if qv_ is None else (qv_ if u < 2. / 3. else qs[_w0])
                src_ = hq if (qv_ is None or u < 2. / 3.) else qv_
                uu = u if qv_ is None else (u * 1.5 if u < 2. / 3. else (u - 2. / 3.) * 3.)
                uu = min(1., uu); uu = uu * uu * (3 - 2 * uu)
                row[r.arm_slice[ya]] = src_ + (tgt - src_) * uu
            else:
                row[r.arm_slice[ya]] = hq
            row[r.grip_index[ya]] = grip_cmd(sa, ya, _w0)
            continue
        if i >= _w1:                            # window over: back the hand off (RETREAT), then home along a joint ramp, hand as it was at the window end
            k_ = i - _w1; L_ = RETREAT.get(ya, [])
            if k_ < len(L_):
                row[r.arm_slice[ya]] = L_[k_]
            else:
                q0_ = L_[-1] if L_ else qs[_w1 - 1]
                u = min(1., (k_ - len(L_) + 1) / R_); u = u * u * (3 - 2 * u)
                row[r.arm_slice[ya]] = q0_ + (hq - q0_) * u
            row[r.grip_index[ya]] = grip_cmd(sa, ya, _w1 - 1)
            continue
        if i >= i0:
            if a.ki > 0 and i > i0:
                integ[ya] = np.clip(integ[ya] + a.ki * (qs[i - 1] - np.asarray(s.joint_positions())[r.arm_slice[ya]]), -a.ki_max, a.ki_max)
            row[r.arm_slice[ya]] = np.clip(qs[i] + integ[ya], K.lo[ya], K.hi[ya]); row[r.grip_index[ya]] = grip_cmd(sa, ya, i)
    if a.max_step > 0:
        for ya in paths:
            sl_ = r.arm_slice[ya]; row[sl_] = prev[sl_] + np.clip(row[sl_] - prev[sl_], -a.max_step * a.slow, a.max_step * a.slow)
    for k in range(1, a.slow + 1):
        done = s.step(prev + (row - prev) * (k / a.slow))
        if done:
            break
    prev = row
    e = [float(np.linalg.norm(np.asarray(s.ee_pose(ya)[0]) - (tr[f"{sa}__tcp_pos"][i] + Y.source_tool(tr, sa, i) @ SHIFTS.get(ya, SHIFT)))) if WIN[ya][0] <= i < WIN[ya][1] else 0. for ya, (sa, _, _, _) in paths.items()]
    h = [1. if s.object_in_hand(ya) else 0. for ya in paths]
    for ya_, h_ in zip(paths, h):        # a hold that ended: say why (the grasp manager's own reason)
        if not h_ and was_held.get(ya_):
            st_ = (((s.env._world.read_state().get("grasp") or {}).get("hands") or {}).get(ya_) or {})
            ev = dict(row=i, arm=ya_, phase=st_.get("phase"), reason=st_.get("rejection"))
            res.setdefault("hold_ends", []).append(ev); print("HOLD_END", json.dumps(ev, default=str), flush=True)
        was_held[ya_] = bool(h_)
    track.append([i] + e + h)
    for ya_, gl in LOCK.items():         # the locked object against the source object's path (position of its origin, angle; joint tracking error)
        if ya_ in LOCK_A:
            sa_ = paths[ya_][0]; F_ = Y.FLIP if flips[list(assign).index(sa_)] else np.eye(3)
            want = T44(tr[f"{sa_}__tcp_pos"][i], Y.source_tool(tr, sa_, i) @ F_) @ LOCK_A[ya_]; got = obj_pose(a.lock_object)
            dR = got[:3, :3] @ want[:3, :3].T; rv = Y.rotvec(dR)
            qe = paths[ya_][2][i] - np.asarray(s.joint_positions())[r.arm_slice[ya_]]
            objlog.append([i] + ((got[:3, 3] - want[:3, 3]) * 1e3).tolist() + np.degrees(rv).tolist() + qe.tolist() + integ[ya_].tolist())
    if done or s.episode_end is not None:
        ended_at = i; break
def object_contact_force(name):
    """Net force (world, N) on the object from everything that is not the robot."""
    import mujoco
    m_, d_ = s.env._world.model, s.env._world.data; f6 = np.zeros(6); F = np.zeros(3)
    bname = lambda g: mujoco.mj_id2name(m_, mujoco.mjtObj.mjOBJ_BODY, m_.geom_bodyid[g]) or ""
    for c in range(d_.ncon):
        con = d_.contact[c]; b1, b2 = bname(con.geom1), bname(con.geom2)
        o1, o2 = b1.split("::")[0] == name, b2.split("::")[0] == name
        if o1 == o2 or any(b.startswith(tuple(arm + "/" for arm in r.arms)) for b in (b1, b2)):
            continue
        mujoco.mj_contactForce(m_, d_, c, f6); fw = np.asarray(con.frame).reshape(3, 3).T @ f6[:3]
        F += fw if o2 else -fw
    return F


if a.lock_finish and not (done or s.episode_end is not None):
    mm_, rows_, gain_ = (float(v) for v in a.lock_finish.split(",")); fin = []
    for ya, gl in LOCK.items():
        if ya not in LOCK_A or s.object_in_hand(ya) != a.lock_object:
            continue
        sa_, _, qs_, _ = paths[ya]; F_ = Y.FLIP if flips[list(assign).index(sa_)] else np.eye(3)
        Wl = T44(tr[f"{sa_}__tcp_pos"][N - 1], Y.source_tool(tr, sa_, N - 1) @ F_) @ LOCK_A[ya]
        j0 = max(gl, N - 400); W0 = T44(tr[f"{sa_}__tcp_pos"][j0], Y.source_tool(tr, sa_, j0) @ F_) @ LOCK_A[ya]
        ax_ = Wl[:3, 3] - W0[:3, 3]; ax_ = ax_ / max(1e-9, float(np.linalg.norm(ax_)))
        qp = qs_[N - 1].copy(); yld = np.zeros(3); tp_, trd_ = (float(v) for v in a.lock_tol.split(","))
        gs_ = LOCK_SRC[ya]; back_ = tr[f"{sa_}__tcp_pos"][max(0, gs_ - 60)] - tr[f"{sa_}__tcp_pos"][gs_]
        back_ = back_ / max(1e-9, float(np.linalg.norm(back_)))      # reverse of the source hand's last approach before its grasp
        for k in range(1, int(rows_) + 241):
            u = min(1., k / rows_); u = u * u * (3 - 2 * u)
            if k > rows_ and gain_ > 0:         # the object is where it should be: now stop pressing
                Fc = object_contact_force(a.lock_object); yld = np.clip(yld + gain_ * Fc, -0.05, 0.05)
                fin.append([k, float(np.linalg.norm(Fc))] + Fc.round(2).tolist())
            Wc = T44(Wl[:3, 3] + CORR[ya][0] + ax_ * (mm_ * 1e-3 * u) + yld, Wl[:3, :3]) @ LOCK_B[ya]
            if gain_ == 0 and k > rows_ + 30:   # let go, then take the open hand off the part the way the source hand came to it
                Wc[:3, 3] += back_ * 0.06 * min(1., (k - rows_ - 30) / 100.)
            q_ = K.ik(ya, Wc[:3, 3], Wc[:3, :3], [qp], iters=120, tol_p=tp_, tol_r=np.deg2rad(trd_))
            qp = q_ if q_ is not None else qp
            integ[ya] = np.clip(integ[ya] + a.ki * (qp - np.asarray(s.joint_positions())[r.arm_slice[ya]]), -a.ki_max, a.ki_max) if k <= rows_ else integ[ya]
            row = prev.copy(); row[r.arm_slice[ya]] = np.clip(qp + integ[ya], K.lo[ya], K.hi[ya])
            if k > rows_ and gain_ == 0:        # gain 0: let go instead (the object rests where it was carried to)
                row[r.grip_index[ya]] = float(r.limits[r.grip_index[ya]][1] if r.gripper_space == "native" and SRC_OPEN_HIGH else r.limits[r.grip_index[ya]][0]) if r.gripper_space == "native" else float(r.limits[r.grip_index[ya]][1])
            done = s.step(row); prev = row
            if done or s.episode_end is not None:
                break
        res["lock_finish"] = dict(axis=ax_.round(3).tolist(), retreat=back_.round(3).tolist(), rows=k, yield_mm=(yld * 1e3).round(2).tolist(),
                                  contact_force_first_last_n=[fin[0][1], fin[-1][1]] if fin else None, held=s.object_in_hand(ya))
        print("FINISH", json.dumps(res["lock_finish"], default=str), flush=True)
FINAL = {}
if FP and not (done or s.episode_end is not None):
    import mujoco as _mj
    FP_IN = float(os.environ.get("QN_FP_IN", "0.010"))
    ya = FP[0]; ent = FP[2] if len(FP) > 2 else "hedgehog_ball"; lnk = FP[3] if len(FP) > 3 else "hedgehog"
    m_, d_ = s.env._world.model, s.env._world.data
    bb = _mj.mj_name2id(m_, _mj.mjtObj.mjOBJ_BODY, f"{ent}::{lnk}")
    gi = r.grip_index[ya]; glo, ghi = r.limits[gi]
    def gcmd(width):
        return float(np.clip(r.width_to_native(ya, width) if r.gripper_space == "native" else width, glo, ghi))
    def body_T():
        return T44(np.array(d_.xpos[bb]), Y.q2m(np.array(d_.xquat[bb])))
    # spikes of the part, in its body frame: per geom the farthest vertex from the body origin
    spikes = []
    for g in range(m_.body_geomadr[bb], m_.body_geomadr[bb] + m_.body_geomnum[bb]):
        if m_.geom_type[g] != _mj.mjtGeom.mjGEOM_MESH:
            continue
        mid = int(m_.geom_dataid[g]); va, vn = int(m_.mesh_vertadr[mid]), int(m_.mesh_vertnum[mid])
        V = m_.geom_pos[g] + m_.mesh_vert[va:va + vn] @ Y.q2m(m_.geom_quat[g]).T
        k_ = int(np.argmax(np.linalg.norm(V, axis=1))); spikes.append(V[k_].copy())
    rmax = max(np.linalg.norm(v) for v in spikes)
    spikes = [v for v in spikes if np.linalg.norm(v) > 0.8 * rmax]
    goal_b = np.asarray(s.objects()["goal_region"]["bounds"], float); gc = goal_b.mean(0)
    z_final = float(np.load(a.src_obj, allow_pickle=True)["pos"][-1, 0][2]) if a.src_obj else float(body_T()[2, 3])
    _drop = float(os.environ.get("QN_FP_DROP", "0"))
    if _drop > 0 and s.object_in_hand(ya) == ent and a.src_obj:
        # the part is still held where the source lets it fall out of the window: carry it on along the source part's last direction
        # of travel, let go, wait until it rests, back the open hand off; then the pick below takes it where it lies
        _z = np.load(a.src_obj, allow_pickle=True); _r = int(FP[1]); _P = _z["pos"][:, 0]
        dv = _P[_r] - _P[max(0, _r - 40)]; dv = dv / max(1e-9, float(np.linalg.norm(dv)))
        q_ = np.asarray(s.joint_positions())[r.arm_slice[ya]].copy(); H0 = T44(*K.fk(ya, q_)); row_ = prev.copy()
        for k in range(1, 81):
            u = k / 80; u = u * u * (3 - 2 * u); H_ = H0.copy(); H_[:3, 3] += dv * _drop * u
            qn = K.ik(ya, H_[:3, 3], H_[:3, :3], [q_], iters=60); q_ = qn if qn is not None else q_
            row_ = row_.copy(); row_[r.arm_slice[ya]] = row_[r.arm_slice[ya]] + np.clip(q_ - row_[r.arm_slice[ya]], -0.03, 0.03); s.step(row_)
        w0_ = float(row_[gi]); w1_ = gcmd(0.030)
        for k in range(1, 31):
            row_ = row_.copy(); row_[gi] = w0_ + (w1_ - w0_) * k / 30; s.step(row_)
        H1 = T44(*K.fk(ya, q_))
        for k in range(1, 61):
            u = k / 60; u = u * u * (3 - 2 * u); H_ = H1.copy(); H_[:3, 3] -= H1[:3, 2] * 0.06 * u; H_[2, 3] += 0.04 * u
            qn = K.ik(ya, H_[:3, 3], H_[:3, :3], [q_], iters=60); q_ = qn if qn is not None else q_
            row_ = row_.copy(); row_[r.arm_slice[ya]] = row_[r.arm_slice[ya]] + np.clip(q_ - row_[r.arm_slice[ya]], -0.03, 0.03); s.step(row_)
        for k in range(80):
            s.step(row_)
        prev = row_; FINAL["dropped_at"] = body_T()[:3, 3].round(4).tolist(); FINAL["drop_dir"] = dv.round(3).tolist()
    qcur = np.asarray(s.joint_positions())[r.arm_slice[ya]].copy()
    B0 = body_T()
    def Ry_(t):
        c, s_ = np.cos(t), np.sin(t); return np.array([[c, 0, s_], [0, 1, 0], [-s_, 0, c]])
    cands = []
    for v in spikes:
        u = v / np.linalg.norm(v); tip = np.linalg.norm(v)
        a0 = np.cross(u, [0., 0., 1.]) if abs(u[2]) < 0.9 else np.cross(u, [1., 0., 0.]); a0 /= np.linalg.norm(a0)
        for psi in np.deg2rad(np.arange(0, 360, 30)):
            yb = a0 * np.cos(psi) + np.cross(u, a0) * np.sin(psi)            # closing axis, perpendicular to the spike
            zb = -u; xb = np.cross(yb, zb)
            for th in np.deg2rad([0., 20., -20., 40., -40.]):
                Rb = np.c_[xb, yb, zb] @ Ry_(th)                              # hand in the part frame (tilt about closing keeps the spike between the pads)
                Gh = T44(u * (tip - FP_IN) - Rb[:, 2] * a.tcp_shift, Rb)       # TCP 6.2 mm behind the pad centre, pads 10 mm in from the tip
                cands.append(Gh)
    def solve(T, seeds):
        return K.ik(ya, T[:3, 3], T[:3, :3], seeds, iters=80)
    best = None; held0 = s.object_in_hand(ya) == ent; FINAL["held_at_start"] = held0
    if held0:
        best = (9., None, None, None, None, None, None)
    for Gh in (cands if not held0 else []):
        Hg = B0 @ Gh
        if Hg[2, 2] > 0.3:                    # approach pointing up: skip
            continue
        qg = solve(Hg, K.seeds(ya, Hg[:3, 3], qcur)[:6])
        if qg is None or K.collisions({ya: qg}, fingers={ya: 0.012}):
            continue
        Hp = Hg.copy(); Hp[:3, 3] -= Hg[:3, 2] * 0.06 - np.array([0., 0., 0.02])
        qp = solve(Hp, [qg])
        if qp is None or K.collisions({ya: qp}, fingers={ya: 0.02}):
            continue
        Hl = Hg.copy(); Hl[2, 3] += 0.08
        ql = solve(Hl, [qg])
        Bt = B0.copy(); Bt[:3, 3] = [gc[0], gc[1], z_final + 0.08]
        Ht = Bt @ Gh; qt = solve(Ht, [ql] if ql is not None else [qg])
        Bd = Bt.copy(); Bd[2, 3] = z_final + 0.004
        Hd = Bd @ Gh; qd = solve(Hd, [qt] if qt is not None else [qg])
        if any(q_ is None for q_ in (ql, qt, qd)):
            continue
        if any(K.collisions({ya: q_}, fingers={ya: 0.012}) for q_ in (ql, qt, qd)):
            continue
        mg = min(float(np.min(np.minimum(q_ - K.lo[ya], K.hi[ya] - q_))) for q_ in (qg, qp, ql, qt, qd))
        if best is None or mg > best[0]:
            best = (mg, Gh, qp, qg, ql, qt, qd)
    FINAL["candidates"] = len(cands)
    if best is None:
        FINAL["error"] = "no reachable clean grasp"
    else:
        mg, Gh, qp, qg, ql, qt, qd = best; FINAL["margin"] = round(mg, 3) if not held0 else None
        def drive(qa, qb, w, n_min=10):
            nonlocal_prev = None
            n = max(n_min, int(np.ceil(1.6 * float(np.abs(qb - qa).max()) / 0.03)))
            for k in range(1, n + 1):
                u = k / n; u = u * u * (3 - 2 * u)
                row_ = prev_box[0].copy(); row_[r.arm_slice[ya]] = qa + (qb - qa) * u; row_[gi] = w
                s.step(row_); prev_box[0] = row_
            return qb
        def cart(qa, Ha, Hb, w, n):
            q_ = qa
            for k in range(1, n + 1):
                u = k / n; u = u * u * (3 - 2 * u)
                H_ = Ha.copy(); H_[:3, 3] = Ha[:3, 3] + (Hb[:3, 3] - Ha[:3, 3]) * u
                qn = K.ik(ya, H_[:3, 3], H_[:3, :3], [q_], iters=60)
                q_ = qn if qn is not None else q_
                row_ = prev_box[0].copy(); dq = np.clip(q_ - row_[r.arm_slice[ya]], -0.03, 0.03); row_[r.arm_slice[ya]] = row_[r.arm_slice[ya]] + dq; row_[gi] = w
                s.step(row_); prev_box[0] = row_
                if w == wc and "lost" not in FINAL and not s.object_in_hand(ya):
                    st_ = (((s.env._world.read_state().get("grasp") or {}).get("hands") or {}).get(ya) or {})
                    FINAL["lost"] = dict(step=k, of=n, phase=st_.get("phase"), reason=st_.get("rejection"), part=body_T()[:3, 3].round(4).tolist(), hand=np.round(K.fk(ya, np.asarray(s.joint_positions())[r.arm_slice[ya]])[0], 4).tolist(), qn_none=qn is None)
            return q_
        prev_box = [prev.copy()]
        wo = gcmd(0.030); wc = gcmd(0.0)
        if held0:
            q_ = qcur.copy(); FINAL["held_after_close"] = s.object_in_hand(ya)
        else:
            q_ = drive(qcur, qp, wo)
            B1 = body_T(); Hg = B1 @ Gh; Hp = Hg.copy(); Hp[:3, 3] -= Hg[:3, 2] * 0.06 - np.array([0., 0., 0.02])
            qg2 = K.ik(ya, Hg[:3, 3], Hg[:3, :3], [q_], iters=80); qg2 = qg if qg2 is None else qg2
            q_ = cart(q_, Hp, Hg, wo, 60)
            for k in range(1, 31):                # close
                row_ = prev_box[0].copy(); row_[gi] = wo + (wc - wo) * k / 30; s.step(row_); prev_box[0] = row_
            for k in range(30):
                s.step(prev_box[0])
            FINAL["held_after_close"] = s.object_in_hand(ya)
        _cg = [k for k in s.objects() if "cage" in k]
        if _cg:                                # first pull the part straight away from the cage (its spikes may reach into a window)
            cxy = np.asarray(s.objects()[_cg[0]]["position"], float)[:2]; bxy = body_T()[:2, 3]; dv = bxy - cxy; dv = dv / max(1e-9, float(np.linalg.norm(dv)))
            Hn = T44(*K.fk(ya, q_)); Ho = Hn.copy(); Ho[:2, 3] += dv * float(os.environ.get("QN_FP_OUT", "0.07")); Ho[2, 3] += 0.005
            q_ = cart(q_, Hn, Ho, wc, 100)
            for k in range(10):
                s.step(prev_box[0])
            FINAL["held_after_pullout"] = s.object_in_hand(ya)
            Hg = T44(*K.fk(ya, q_))
        ZC = max(float(body_T()[2, 3]) + 0.08, float(os.environ.get("QN_FP_Z", "1.10"))); Hl = Hg.copy(); Hl[2, 3] += ZC - float(body_T()[2, 3])
        q_ = cart(q_, Hg, Hl, wc, 90)
        FINAL["held_after_lift"] = s.object_in_hand(ya)
        B2 = body_T(); Gm = np.linalg.inv(K_fk := T44(*K.fk(ya, np.asarray(s.joint_positions())[r.arm_slice[ya]]))) @ B2   # part in the hand as measured
        Bt = B2.copy(); Bt[:3, 3] = [gc[0], gc[1], ZC]; Ht = Bt @ np.linalg.inv(Gm)
        Hl2 = T44(*K.fk(ya, q_))
        q_ = cart(q_, Hl2, T44(Ht[:3, 3], Hl2[:3, :3]), wc, 240)
        FINAL["held_after_carry"] = s.object_in_hand(ya)
        for k in range(20):
            s.step(prev_box[0])
        def part_centre():                     # centre of the part's geoms (the body origin is not its middle)
            return np.mean([d_.geom_xpos[g] for g in range(m_.body_geomadr[bb], m_.body_geomadr[bb] + m_.body_geomnum[bb])], axis=0)
        for _ in range(2):                     # put the part's centre over the goal centre (measured, the hold is not rigid)
            e_ = gc[:2] - part_centre()[:2]
            Hn = T44(*K.fk(ya, q_)); Hc = Hn.copy(); Hc[:2, 3] += e_
            q_ = cart(q_, Hn, Hc, wc, 40)
            for k in range(15):
                s.step(prev_box[0])
        FINAL["xy_err_before_lowering_mm"] = ((gc[:2] - part_centre()[:2]) * 1e3).round(1).tolist()
        rob = set(b_ for b_ in range(m_.nbody) if (_mj.mj_id2name(m_, _mj.mjtObj.mjOBJ_BODY, b_) or "").startswith(tuple(arm_ + "/" for arm_ in r.arms)))
        def touches():
            for c in range(d_.ncon):
                b1, b2 = int(m_.geom_bodyid[d_.contact[c].geom1]), int(m_.geom_bodyid[d_.contact[c].geom2])
                if (b1 == bb and b2 not in rob and b2 != bb) or (b2 == bb and b1 not in rob and b1 != bb):
                    return True
            return False
        n_low = 0
        for k in range(int((ZC - z_final) * 1000) + 120):   # lower 1 mm per row until the part touches the table
            Hn = T44(*K.fk(ya, q_)); Hn[2, 3] -= 0.001
            qn = K.ik(ya, Hn[:3, 3], Hn[:3, :3], [q_], iters=60); q_ = qn if qn is not None else q_
            row_ = prev_box[0].copy(); row_[r.arm_slice[ya]] = row_[r.arm_slice[ya]] + np.clip(q_ - row_[r.arm_slice[ya]], -0.03, 0.03); row_[gi] = wc
            s.step(row_); prev_box[0] = row_; n_low += 1
            if touches():
                break
        for k in range(20):
            s.step(prev_box[0])
        FINAL["lowered_rows"] = n_low; FINAL["touching"] = touches()
        for k in range(1, 31):                # let go
            row_ = prev_box[0].copy(); row_[gi] = wc + (wo - wc) * k / 30; s.step(row_); prev_box[0] = row_
        Hn = T44(*K.fk(ya, q_)); Hr = Hn.copy(); Hr[:3, 3] -= Hn[:3, 2] * 0.06; Hr[2, 3] += 0.03
        q_ = cart(q_, Hn, Hr, wo, 50)
        prev = prev_box[0]
        FINAL["held_at_end"] = s.object_in_hand(ya)
        Bf = body_T(); FINAL["part_final"] = Bf[:3, 3].round(4).tolist(); FINAL["goal_centre"] = gc.round(4).tolist()
    res["final_pick"] = FINAL; print("FINAL_PICK", json.dumps(FINAL, default=str), flush=True)
holds = 0; s_hold_row = prev.copy()
while s.episode_end is None and not s.episode_done and holds < a.hold:
    s.step(s_hold_row if a.lock_finish else s.hold_action()); holds += 1
st = s.status(); actions = s.record_stop()
try:
    import dataclasses as _dc
    _t = s.env._task if hasattr(s.env, "_task") else s.env.task
    res["task_metrics"] = json.loads(json.dumps(_dc.asdict(_t.result).get("metrics"), default=str)); print("METRICS", json.dumps(res["task_metrics"])[:700], flush=True)
except Exception as _e:
    res["task_metrics"] = repr(_e)
track = np.asarray(track); na = len(paths)
res.update(n_actions=int(len(actions)), approach_rows=int(n_approach), ended_at_source_row=ended_at, hold_rows=holds, success=bool(st.get("success")),
           episode_end=st.get("episode_end"), state_sha=st.get("state_sha"), forcing=bool(st.get("forcing")), review=bool(st.get("review")),
           progress=st.get("progress"), tcp_err_max_mm=(track[:, 1:1 + na].max(0) * 1e3).round(2).tolist(),
           tcp_err_mean_mm=(track[:, 1:1 + na].mean(0) * 1e3).round(2).tolist(), held_rows=track[:, 1 + na:].sum(0).tolist(),
           src_held_rows={sa: int((tr[f"{sa}__in_hand"] != "").sum()) for sa in assign}, windows={k: list(v) for k, v in WIN.items()},
           safety=json.loads(json.dumps(s.safety(), default=str)), wall_s=round(time.time() - t0, 1))
s.save_trajectory(actions, os.path.join(a.out, "trajectory.npz"), meta=dict(source="source reference's tool path retargeted to the YAM", assign=assign, flips=flips))
np.savez_compressed(os.path.join(a.out, "rows.npz"), track=track, actions=actions, objlog=np.asarray(objlog))
json.dump(res, open(os.path.join(a.out, "retarget.json"), "w"), indent=1, default=str)
print("RESULT", json.dumps({k: res[k] for k in ("n_actions", "success", "episode_end", "state_sha", "tcp_err_max_mm", "tcp_err_mean_mm", "held_rows", "src_held_rows", "forcing", "review", "wall_s")}, default=str), flush=True)
