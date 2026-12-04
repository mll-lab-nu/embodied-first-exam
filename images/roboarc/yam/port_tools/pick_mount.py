"""pick_mount.py <plan.json> <m0 instance.json> <auto | index> -> "x y yaw assign flips" of the mount line to use, or NONE.
auto = the first line with reach 1.0 and clear 1.0 whose mount footprint (the world-axis box around the yawed footprint
rectangle, as topogym.robot.yam.layout.yawed_footprint makes it) leaves the instance's goal region where it is
(topogym.tasks.placement.choose_region moves or refuses a region that comes within 2 cm of the footprint), preferring the
lines that also meet the recipe's margins (joint margin > 0.15 rad, front > 0.10 m, view > 0.15 m)."""
import json, math, sys
d = json.load(open(sys.argv[1])); inst = json.load(open(sys.argv[2])); pick = sys.argv[3]
FMIN, FMAX = (-0.040, -0.410), (0.040, 0.410)          # config/profiles/env_configs/world_tabletop_yam_v1.yaml
goal = (inst.get("objects") or {}).get("goal_region")
def footprint(m):
    c, s = math.cos(math.radians(m[2])), math.sin(math.radians(m[2]))
    pts = [(c * x - s * y, s * x + c * y) for x in (FMIN[0], FMAX[0]) for y in (FMIN[1], FMAX[1])]
    return ([m[0] + min(p[0] for p in pts), m[1] + min(p[1] for p in pts)], [m[0] + max(p[0] for p in pts), m[1] + max(p[1] for p in pts)])
def keeps_goal(r):
    if goal is None:
        return True
    lo, hi = footprint(r["mount"]); (gx0, gy0, _), (gx1, gy1, _) = goal["bounds"]
    return not (gx1 + .02 > lo[0] and gy1 + .02 > lo[1] and gx0 - .02 < hi[0] and gy0 - .02 < hi[1])
def ok(r): return r.get("reach") == 1.0 and r.get("clear") == 1.0 and keeps_goal(r)
def good(r): return ok(r) and r.get("margin_rad", 0) > 0.15 and r.get("forward_min_m", 0) > 0.10 and r.get("view_clearance_m", 0) > 0.15
res = d["results"]
if pick == "auto":
    c = [r for r in res if good(r)] or [r for r in res if ok(r)]
    r = c[0] if c else None
elif pick == "list":
    for i, r in enumerate(res):
        if ok(r): print(i, r["mount"], r["assign"], r["flips"], "margin", r.get("margin_rad"), "front", r.get("forward_min_m"), "view", r.get("view_clearance_m"), "GOOD" if good(r) else "")
    sys.exit()
else:
    r = res[int(pick)]
if r is None:
    print("NONE")
else:
    m = r["mount"]; print(m[0], m[1], m[2], ",".join(f"{k}:{v}" for k, v in r["assign"].items()), ",".join(str(int(x)) for x in r["flips"]))
