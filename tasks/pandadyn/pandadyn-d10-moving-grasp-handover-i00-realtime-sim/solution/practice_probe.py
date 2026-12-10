"""Oracle, with sim access: checks the practice copy first, then the realtime oracle runs the live episode unchanged
(its first submit closes the practice copy). The check, all before the live clock starts: the practice copy's start,
a one-second hold, a reset that brings back the same practice start (depth of every camera), and the practice start
against the live start: where the instruction says positions or headings differ, some depth pixel must differ. Before
that, what the practice copy's perturb() changed (its spec()'s practice.perturbs) must be what the instruction says."""
import sys

import numpy as np
from practice_client import Robot
from rcb_client import Robot as Live

PERTURBS = ['friction', 'heading', 'mass', 'position']   # what the instruction says differs in the practice copy (scripts/realtime_sim_twin.py --perturbs)


def views(r) -> dict:
    o = r.get_obs(include_depth=True)
    if o.depth:
        return {f"depth/{k}": np.nan_to_num(np.asarray(v, dtype=np.float64)) for k, v in o.depth.items()}
    return {f"frame/{k}": bytes(v) for k, v in (o.last or o.frames).items()}


def off(a, b) -> int:
    """Pixels more than 1 mm apart (depth), or 1 if two encoded frames differ at all."""
    if isinstance(a, bytes) or isinstance(b, bytes):
        return int(a != b)
    if a.shape != b.shape:
        return int(a.size)
    return int(np.count_nonzero(np.abs(a - b) > 1e-3))


p = Robot()
spec = p.spec()
told = sorted((spec.get("practice") or {}).get("perturbs") or [])
print("practice copy: perturb() changed", told, "; the instruction says", sorted(PERTURBS), flush=True)
if told != sorted(PERTURBS):
    sys.exit("practice probe: the practice copy's perturbation is not what the instruction says")
first = views(p)
res = p.hold(1.0, cameras=[], video="none")
print("practice:", spec["protocol"], "control_steps", res.meta["control_steps"], flush=True)
p.reset()
again = views(p)
same = {k: off(first[k], again.get(k, b"")) for k in first}
print("practice reset: the same practice start (pixels off):", same, flush=True)
if not first or any(same.values()):
    sys.exit("practice probe: a reset does not bring back the same practice start")
live = views(Live())
diff = {k: off(again[k], live[k]) for k in again if k in live}
print("practice start against the live start (pixels off):", diff, "perturbs", PERTURBS, flush=True)
if not diff:
    sys.exit("practice probe: no camera of the live start to compare")
if {"position", "heading"} & set(PERTURBS) and not any(diff.values()):
    sys.exit("practice probe: the practice start does not differ from the live start")
print("practice probe ok", flush=True)
