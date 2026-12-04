"""Where should the YAM pair stand for this base? Searches the mount (x, y, yaw), the arm assignment and the half turn about
the approach axis on the base's own built scene: IK of the source tool path inside the joint limits AND no robot geom inside
the fixed scene (fixtures, table) or the other arm. Runs in the simulator image (YAM overlay) on any YAM instance of the base.

  python plan_mount.py --family F --instance <yam instance.json, any mount> --trace <base>.npz --out plan.json
         [--yaw 0,45,-45,90,-90,135,-135,180] [--step 0.05] [--reach 0.60] [--top 30] [--stride 8]
"""
import argparse, itertools, json, os, sys, time
import numpy as np
ap = argparse.ArgumentParser()
ap.add_argument("--family", required=True); ap.add_argument("--instance", required=True); ap.add_argument("--trace", required=True)
ap.add_argument("--out", required=True); ap.add_argument("--yaw", default="0,45,-45,90,-90,135,-135,180")
ap.add_argument("--step", type=float, default=0.05); ap.add_argument("--reach", type=float, default=0.55)
ap.add_argument("--top", type=int, default=30); ap.add_argument("--stride", type=int, default=8); ap.add_argument("--lead", type=int, default=80)
ap.add_argument("--edge", type=float, default=0.06)
ap.add_argument("--keepout", type=float, default=0.03, help="m: base housings stay this far (xy) from every object box, goal regions included")
ap.add_argument("--view", type=float, default=0.15, help="m: prefer mounts whose bases stay this far from every sight line fixed camera -> object")
ap.add_argument("--front", type=float, default=0.10, help="m: prefer mounts whose whole tool path is at least this far in front of the base line")
a = ap.parse_args()
os.environ.setdefault("RCB_SESSION_LOG", "")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rcb_topogym import Session

def _frozen(instance):      # a rope instance carries its volume mesh (instance_assets/frozen_assets): install it as a bound load does
    import json as _json, pathlib as _pathlib, rcb_topogym as _tooling
    _dir = _pathlib.Path(instance).resolve().parent
    _tooling._install_frozen_assets(_dir, _json.loads((_dir / "instance.json").read_text()).get("asset_identity") or {})
import yamkin as Y
import mujoco
t0 = time.time()
tr = np.load(a.trace, allow_pickle=True)
_frozen(a.instance)
s = Session(a.family, instance=a.instance); s.reset()
K = Y.Kin(s)
src_arms = [str(x) for x in tr["arms"]]
N = len(tr["t"])
rng = np.random.default_rng(0)
tb = mujoco.mj_name2id(K.m, mujoco.mjtObj.mjOBJ_BODY, "table"); tg = int(K.m.body_geomadr[tb])
tc, th = K.m.body_pos[tb][:2] + K.m.geom_pos[tg][:2], K.m.geom_size[tg][:2]
table_lo, table_hi = tc - th + a.edge, tc + th - a.edge     # only read on a scene built before the station
# The YAMLab station (K.station): table, arm bases and cameras move as one with the mount. A mount is a candidate only if
# the whole puzzle then lies on the station's table top (station_fit.py: object boxes and rope / cloth points, 1 cm margin).
import station_fit
_inst = json.load(open(a.instance))
_mount0 = _inst["simulator"].get("robot_mount") or [float(K.mount0[0][0]), float(K.mount0[0][1]), float(np.rad2deg(2. * np.arctan2(K.mount0[1][3], K.mount0[1][0])))]
_table, _ = station_fit.table_of(_inst)
_points = station_fit.scene_points(_inst.get("objects"), _inst.get("soft_state"))


def puzzle_on_table(x, y, yaw_deg):
    return station_fit.check(_points, (x, y, yaw_deg), _table)["fits"]
W = {sa: np.flatnonzero(Y.working_rows(tr, sa, a.lead)) for sa in src_arms}
KEY = {sa: sorted(set(W[sa][np.linspace(0, len(W[sa]) - 1, 8).astype(int)].tolist())) for sa in src_arms}
FULL = {sa: sorted(set(W[sa][::a.stride].tolist()) | {int(W[sa][-1])}) for sa in src_arms}
assigns = ([dict(zip(src_arms, p)) for p in (("left", "right"), ("right", "left"))] if len(src_arms) == 2
           else [{src_arms[0]: "left"}, {src_arms[0]: "right"}])


def path(sa, ya, rows, flip, collide):
    """IK along rows with one continuous branch. -> reached, collided rows, margin, first q, worst contacts"""
    P = tr[f"{sa}__tcp_pos"]
    prev, ok, hit, margin, q0, worst, jump = None, 0, 0, 9., None, {}, 0.
    for i in rows:
        Rc = Y.source_tool(tr, sa, i) @ (Y.FLIP if flip else np.eye(3))
        q = K.ik(ya, P[i], Rc, K.seeds(ya, P[i], prev, rng if prev is None else None), iters=60 if prev is None else 40)
        if q is None:
            continue
        ok += 1
        if prev is not None:
            jump = max(jump, float(np.abs(q - prev).max()))
        prev = q; q0 = q if q0 is None else q0
        margin = min(margin, float(np.min(np.minimum(q - K.lo[ya], K.hi[ya] - q))))
        if collide:
            cs = K.collisions({ya: q}, fingers={ya: float(tr[f"{sa}__gripper_width"][i]) / 2.})
            if cs:
                hit += 1
                for b1, b2, dp in cs:
                    worst[f"{b1} x {b2}"] = max(worst.get(f"{b1} x {b2}", 0.), round(dp, 4))
    return ok, hit, margin, q0, worst, jump


n_tried = 0
OBJ = {k: np.asarray(v["bounds"], float) for k, v in s.objects().items() if np.asarray(v.get("bounds", []), float).shape == (2, 3)}
_gx, _gy = np.meshgrid(np.linspace(-0.035, 0.035, 5), np.linspace(-0.10, 0.10, 9))
BASE_PTS = np.c_[_gx.ravel(), _gy.ravel()]          # one base housing, 0.07 m x 0.20 m, in its own frame


def base_on_object(ctr, yaw_deg):
    c, sn = np.cos(np.deg2rad(yaw_deg)), np.sin(np.deg2rad(yaw_deg)); Rz = np.array([[c, -sn], [sn, c]])
    for side in (0.305, -0.305):
        pts = ctr + (BASE_PTS + [0., side]) @ Rz.T
        for name, b in OBJ.items():
            if ((pts > b[0, :2] - a.keepout) & (pts < b[1, :2] + a.keepout)).all(axis=1).any():
                return name
    return None


CAMS = {}
for _n, _c in s.camera_info().items():
    if (_c.get("mount") or {}).get("type") == "static":
        CAMS[_n] = np.asarray(_c["cam2world_gl"], float)[:3, 3]
# On the station the fixed camera stands on the station: its place in the station frame, carried along with every mount.
CAMS_STATION = {k: station_fit.to_station(v[:2], _mount0)[0] for k, v in CAMS.items()} if K.station else {}
TARGETS = {k: b.mean(0) for k, b in OBJ.items()}


def view_clearance(ctr, yaw_deg):
    """Smallest horizontal distance from a base to a sight line fixed camera -> object centre (the arm above a base
    blocks what passes over it). Large = the fixed cameras see the scene past the arms."""
    c, sn = np.cos(np.deg2rad(yaw_deg)), np.sin(np.deg2rad(yaw_deg)); l = np.array([-sn, c]); best = 9.
    cams = {k: ctr + v[0] * np.array([c, sn]) + v[1] * l for k, v in CAMS_STATION.items()} if K.station else {k: v[:2] for k, v in CAMS.items()}
    for side in (0.305, -0.305):
        b = ctr + side * l
        for cp in cams.values():
            for tp in TARGETS.values():
                d = tp[:2] - cp[:2]; u = np.clip(((b - cp[:2]) @ d) / (d @ d), 0., 1.)
                best = min(best, float(np.linalg.norm(cp[:2] + u * d - b)))
    return best


def forward_min(ctr, yaw_deg):
    f = np.array([np.cos(np.deg2rad(yaw_deg)), np.sin(np.deg2rad(yaw_deg))])
    return float(((allp - ctr) @ f).min())


def quick(sa, ya, flip):
    """Stage 1: every one of 8 key rows must be reachable on one branch (stops at the first miss)."""
    P = tr[f"{sa}__tcp_pos"]; prev, margin = None, 9.
    for i in KEY[sa]:
        q = K.ik(ya, P[i], Y.source_tool(tr, sa, i) @ (Y.FLIP if flip else np.eye(3)), K.seeds(ya, P[i], prev)[:4], iters=40)
        if q is None:
            return 0., 0.
        prev = q; margin = min(margin, float(np.min(np.minimum(q - K.lo[ya], K.hi[ya] - q))))
    return 1., margin


pts = {sa: tr[f"{sa}__tcp_pos"][W[sa]][:, :2] for sa in src_arms}
allp = np.concatenate(list(pts.values()))
xs = np.arange(allp[:, 0].min() - a.reach - 0.31, allp[:, 0].max() + a.reach + 0.31, a.step)
ys = np.arange(allp[:, 1].min() - a.reach - 0.31, allp[:, 1].max() + a.reach + 0.31, a.step)
stage1 = []
for yaw in [float(v) for v in a.yaw.split(",")]:
    c, sn = np.cos(np.deg2rad(yaw)), np.sin(np.deg2rad(yaw)); l = np.array([-sn, c])
    for x, y in itertools.product(xs, ys):
        ctr = np.array([x, y]); bases = {"left": ctr + 0.305 * l, "right": ctr - 0.305 * l}
        if K.station:
            if not puzzle_on_table(x, y, yaw):
                continue
        elif any((b < table_lo).any() or (b > table_hi).any() for b in bases.values()):
            continue
        for assign in assigns:
            if any(np.linalg.norm(pts[sa] - bases[ya], axis=1).max() > a.reach or np.linalg.norm(pts[sa] - bases[ya], axis=1).min() < 0.06
                   for sa, ya in assign.items()):
                continue
            if base_on_object(ctr, yaw):
                continue
            K.set_mount(x, y, yaw)
            home_hits = K.collisions({arm: K.home[arm] for arm in K.arms})
            if home_hits:
                continue
            for flips in itertools.product((0, 1), repeat=len(src_arms)):
                fr, mg = 1., 9.
                for (sa, ya), fl in zip(assign.items(), flips):
                    ok, m_ = quick(sa, ya, fl)
                    fr = min(fr, ok); mg = min(mg, m_)
                    if fr < 1.:
                        break
                n_tried += 1
                if fr >= 1.:
                    stage1.append((fr, mg, x, y, yaw, assign, flips))
    print(f"yaw {yaw}: tried {n_tried}, kept {len(stage1)}; {time.time() - t0:.0f} s", file=sys.stderr, flush=True)
stage1.sort(key=lambda v: (-v[0], -(forward_min(np.array([v[2], v[3]]), v[4]) >= a.front) - (view_clearance(np.array([v[2], v[3]]), v[4]) >= a.view), -v[1]))
print(f"stage 1: {len(stage1)} candidates, {sum(v[0] >= 0.999 for v in stage1)} reach every key row; {time.time() - t0:.0f} s", flush=True)
out = []
for fr, mg, x, y, yaw, assign, flips in stage1[:a.top * 4]:
    if fr < 0.999 and len(out) >= a.top:
        break
    K.set_mount(x, y, yaw)
    rec = dict(mount=[round(float(x), 3), round(float(y), 3), yaw], assign=assign, flips=list(flips), arms={})
    reach, clear, margin = 1., 1., 9.
    for (sa, ya), fl in zip(assign.items(), flips):
        ok, hit, m_, q0, worst, jump = path(sa, ya, FULL[sa], fl, True)
        n = len(FULL[sa])
        rec["arms"][sa] = dict(yam_arm=ya, rows=n, reached=ok, collided=hit, margin_rad=round(m_, 3), worst=worst, max_joint_jump_rad=round(jump, 3),
                               first_q=None if q0 is None else np.round(q0, 4).tolist(), base=np.round(K.base_xy(ya), 3).tolist())
        reach = min(reach, ok / n); clear = min(clear, 1. - hit / n); margin = min(margin, m_)
    rec.update(reach=round(reach, 3), clear=round(clear, 3), margin_rad=round(margin, 3), forward_min_m=round(forward_min(np.array([x, y]), yaw), 3), view_clearance_m=round(view_clearance(np.array([x, y]), yaw), 3))
    out.append(rec)
out.sort(key=lambda r: (-(r["reach"] >= 0.999 and r["clear"] >= 0.999), -(r["reach"] + r["clear"]), -(r["forward_min_m"] >= a.front) - (r["view_clearance_m"] >= a.view), -r["margin_rad"]))
json.dump(dict(family=a.family, trace=a.trace, table_lo=table_lo.tolist(), table_hi=table_hi.tolist(), stage1=len(stage1), results=out[:a.top],
               wall_s=round(time.time() - t0, 1)), open(a.out, "w"), indent=1)
for r in out[:10]:
    print(r["mount"], r["assign"], "front", r["forward_min_m"], "view", r["view_clearance_m"], "flips", r["flips"], "reach", r["reach"], "clear", r["clear"], "margin", r["margin_rad"],
          {k: (v["collided"], v["worst"], v["max_joint_jump_rad"]) for k, v in r["arms"].items()})
print(f"done in {time.time() - t0:.0f} s")
