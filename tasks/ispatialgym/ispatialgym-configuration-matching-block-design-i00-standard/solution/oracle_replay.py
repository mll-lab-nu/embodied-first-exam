"""Oracle (standard mode): streams a recorded positive episode's joint targets (the benchmark's `joint_position`
action, one row per control step, exactly as the service journalled them) back through the same client an agent has, as
`joint_position` chunks of about one second with `interpolate="hold"` and dt = one control period, so every recorded row
runs for exactly one control step. Then it sends `/finish` at the same control step as the recorded episode. Uses no privileged
information at run time (only the pre-recorded targets in oracle_qpos.npy).

The script follows spec()["on_service_error"]: after a connection error it waits until the service has resumed the SAME
episode, reads how many control steps it executed and continues from the next row, so a crash of the service costs only
time."""
import json, os, sys, time
import numpy as np
import requests
sys.path.insert(0, "/opt/tools")
from rcb_client import Robot, EpisodeOver
HERE = os.path.dirname(os.path.abspath(__file__))
Q = np.load(os.path.join(HERE, "oracle_qpos.npy")).astype(np.float32)           # (N, action dim), one row per control step
M = json.load(open(os.path.join(HERE, "oracle_meta.json")))
CHUNK_S = 1.0
r = Robot(); spec = r.spec(); hz = float(M["control_hz"]); dt = 1.0 / hz     # the recorded episode's control rate
if "control_hz" in spec and abs(float(spec["control_hz"]) - hz) > 1e-9:
    raise RuntimeError(f"service runs at {spec['control_hz']} Hz, the recording at {hz} Hz")
assert Q.ndim == 2 and Q.shape[1] == int(M["action_dim"]), (Q.shape, M)
cam = [(spec.get("default_cameras") or list(spec["cameras"]))[0]]
print("spec:", spec["protocol"], "rows:", len(Q), "dt:", dt, "source:", M.get("source"), flush=True)
rows_per_chunk = max(1, min(int(CHUNK_S / dt + 1e-9), int(spec.get("max_chunk_s", 10) / dt + 1e-9)))
t0 = time.time(); done = False; i = 0; crashes = 0
while i < len(Q) and not done:
    chunk = Q[i:i + rows_per_chunk]
    try:
        res = r.submit("joint_position", chunk, dt=dt, interpolate="hold", cameras=cam, video="none",
                       note=f"oracle rows {i}..{i + len(chunk) - 1}")
    except EpisodeOver as e:
        print("episode over:", e); done = True; break
    except requests.exceptions.RequestException as e:     # the service crashed: it restarts and resumes the same episode
        crashes += 1
        print(f"service unreachable ({type(e).__name__}); waiting for it to resume the episode", flush=True)
        st = r.wait_ready(3600)
        print("resumed:", st, flush=True)
        if st.get("done"):
            done = True; print("done:", st.get("reason")); break
        i = int(st["control_steps"]); continue
    steps = int(res.meta["control_steps"])
    print(f"rows {i}..{i + len(chunk) - 1}: executed={res.meta['executed_rows']} control_steps={steps} "
          f"clipped={res.meta['n_clipped']} done={res.meta['done']}", flush=True)
    if res.meta["done"]:
        done = True; print("done:", res.meta["reason"]); break
    i = steps
try: print("finish:", r.finish())                       # the recorded episode ended with /finish right after its last row
except EpisodeOver as e: print("finish: the episode had already ended:", e)
print("status:", r.status(), "service crashes seen:", crashes, "wall %.0fs" % (time.time() - t0))
