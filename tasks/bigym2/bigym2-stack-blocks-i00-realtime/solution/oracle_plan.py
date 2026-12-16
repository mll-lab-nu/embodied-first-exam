"""Realtime-mode oracle: plans recorded rows (solution/oracle_actions.npy, one row per control step, float64) into the
episode from control step 0 through the realtime client, `hold`: the first chunk (`at` = 0) starts the clock, each next
chunk is planned at its own step while the one before it still runs, so every row runs at the step it was recorded for.
Once the last row has run, the episode is finished if it is still running. The rows are a model's recorded positive
(see task.toml oracle_evidence). No privileged information at run time."""
import json, os, sys, time
import numpy as np
sys.path.insert(0, "/opt/tools")
from rcb_client import Robot, EpisodeOver
HERE = os.path.dirname(os.path.abspath(__file__))
Q = np.ascontiguousarray(np.load(os.path.join(HERE, "oracle_actions.npy")), dtype=np.float64)
r = Robot(timeout=3600)
spec = r.spec()
dt = float(spec["control_dt"]) if "control_dt" in spec else 1.0 / float(spec["control_hz"])   # eai-standard: either
CH = int(round(float(spec["max_chunk_s"]) / dt)) - 1
# the action type whose width matches the rows (spec["action_types"] may also hold a "not_yet" list)
_w = {k: v.get("dim", len(v.get("layout", []))) for k, v in spec["action_types"].items() if isinstance(v, dict)}
_m = [k for k, w in _w.items() if w == Q.shape[1]]
_m = ["joint_position"] if len(_m) > 1 and "joint_position" in _m else _m   # robowits: ee_pose has the same width
if len(_m) != 1: raise SystemExit(f"no unique action type of width {Q.shape[1]}: {_w}")
typ = _m[0]
print("spec:", spec["protocol"], "rows:", len(Q), "chunk:", CH, flush=True)
r.submit(typ, Q[:CH], dt=dt, interpolate="hold", at=0, cameras=[], note="oracle rows from step 0")
k, t0, over = 1, time.time(), False
while True:
    st = r.status()
    if st["done"]:
        break
    if k * CH < len(Q):
        if st["control_steps"] >= k * CH - CH // 2:
            try:
                res = r.submit(typ, Q[k * CH:(k + 1) * CH], dt=dt, interpolate="hold", at=k * CH, cameras=[],
                               note=f"oracle rows from step {k * CH}")
                print(f"planned rows {k * CH}.. (late_steps {res.meta.get('late_steps')})", flush=True)
            except EpisodeOver as e:
                print("episode over:", e, flush=True); over = True; break
            k += 1
    elif st["control_steps"] >= len(Q):
        try:
            print("finish:", json.dumps(r.finish())[:300], flush=True)
        except EpisodeOver as e:
            print("episode over:", e, flush=True)
        break
    time.sleep(0.02)
print("status:", r.status(), "wall %.0fs" % (time.time() - t0), flush=True)
