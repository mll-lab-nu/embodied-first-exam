"""Oracle (realtime mode): plans the privileged reference's joint targets (`oracle_qpos.npy`, one row per 50 ms control
step, `hold`) into the episode from control step 0, through the same realtime client an agent has, then sends /finish
once every row has run. The first chunk (at most spec()["max_chunk_s"] of rows, `at = 0`) starts the episode's clock;
each next chunk is planned at its own step (`at`) while the one before it is still running, so every row runs at the
control step it was recorded for, however the wall clock goes (rows whose step has run when they arrive would be
dropped: meta late_steps). The rows go as float64 (the realtime client sends them as they are). Uses no privileged
information at run time."""
import os, sys, time
import numpy as np
sys.path.insert(0, "/opt/tools")
from rcb_client import Robot, EpisodeOver
HERE = os.path.dirname(os.path.abspath(__file__))
Q = np.load(os.path.join(HERE, "oracle_qpos.npy")).astype(np.float64)
r = Robot(timeout=3600)
spec = r.spec(); dt = float(spec["control_dt"]); CH = int(round(float(spec["max_chunk_s"]) / dt))
print("spec:", spec["protocol"], "slowdown:", spec["timing"]["slowdown"], "rows:", len(Q), flush=True)
res = r.submit("joint_position", Q[:CH], dt=dt, interpolate="hold", at=0, cameras=[], note="oracle rows from step 0")
k, t0, late = 1, time.time(), 0
while True:
    st = r.status()
    if st["done"]:
        break
    if k * CH < len(Q) and st["control_steps"] >= k * CH - CH // 2:
        try:
            res = r.submit("joint_position", Q[k * CH:(k + 1) * CH], dt=dt, interpolate="hold", at=k * CH, cameras=[],
                           note=f"oracle rows from step {k * CH}")
            late += int(res.meta.get("late_steps") or 0)
            print(f"planned rows {k * CH}.. (late_steps {res.meta['late_steps']})", flush=True)
        except EpisodeOver as e:
            print("episode over:", e); break
        k += 1
    if k * CH >= len(Q) and st["control_steps"] >= len(Q) + 2:     # every row has run (and the hold after the last)
        print("finish:", r.finish(), flush=True)
        break
    time.sleep(0.05)
print("status:", r.status(), "late_steps", late, "wall %.0fs" % (time.time() - t0), flush=True)
