"""Standard-mode oracle: submits recorded rows (solution/oracle_actions.npy, one row per control step, float64) through
the client from the episode's start, `hold` (each row runs exactly at its step), then finishes the episode if it is
still running. The rows are a model's recorded positive (see task.toml oracle_evidence). No privileged information at
run time."""
import json, os
import numpy as np
import rcb1
from rcb_client import Robot, EpisodeOver
HERE = os.path.dirname(os.path.abspath(__file__))
A = np.ascontiguousarray(np.load(os.path.join(HERE, "oracle_actions.npy")), dtype=np.float64)
r = Robot(); spec = r.spec()
dt = float(spec["control_dt"]) if "control_dt" in spec else 1.0 / float(spec["control_hz"])   # eai-standard: either
# the action type whose width matches the rows (spec["action_types"] may also hold a "not_yet" list)
_w = {k: v.get("dim", len(v.get("layout", []))) for k, v in spec["action_types"].items() if isinstance(v, dict)}
_m = [k for k, w in _w.items() if w == A.shape[1]]
_m = ["joint_position"] if len(_m) > 1 and "joint_position" in _m else _m   # robowits: ee_pose has the same width
if len(_m) != 1: raise SystemExit(f"no unique action type of width {A.shape[1]}: {_w}")
typ = _m[0]
rows = max(1, int(round(float(spec["max_chunk_s"]) / dt)) - 1)


def submit(chunk, note):
    # the rows go as float64 (the server reads any dtype as float64; the client's submit would round them to float32)
    meta = {"type": typ, "interpolate": "hold", "dt": dt, "video": "none", "note": note, "cameras": []}
    return r._post("/submit", meta, [rcb1.array_part("actions", chunk)], timeout=1800)


done = False
for i in range(0, len(A), rows):
    try:
        res = submit(A[i:i + rows], f"oracle rows {i}..")
    except EpisodeOver as e:
        print("episode over:", e, flush=True); done = True; break
    m = res.meta
    print(f"rows {i}..: steps={m.get('control_steps')} done={m.get('done')} reason={m.get('reason')}", flush=True)
    if m.get("done"):
        done = True; break
if not done:
    print("finish:", json.dumps(r.finish())[:300], flush=True)
print("status:", r.status(), flush=True)
