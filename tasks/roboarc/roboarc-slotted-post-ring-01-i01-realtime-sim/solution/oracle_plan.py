"""Oracle (realtime mode): plans the reference joint targets (`oracle_qpos.npy`, one row per K control steps, `hold` or
`linear` as oracle_meta.json says; the standard twin's rows) into the episode from control step 0, through the same
realtime client an agent has. The first chunk (`at = 0`) starts the episode's clock; each next chunk is planned at its
own step (`at`) while the one before it still runs, never more than max_ahead_steps ahead, so every row runs at the
control step it was recorded for however the wall clock goes (rows whose step has run when they arrive would be dropped:
meta late_steps). After the last row the targets are held for settle_s (oracle_meta.json, default 1 s) and the episode
is ended with POST /finish (judged on its end state, with the task's confirmation window). Uses no privileged
information at run time. Shared by every RoboARC realtime task (its one source:
embodied_first_exam/benchmarks/roboarc/realtime/solution/oracle_plan.py)."""
import json, os, sys, time
import numpy as np
sys.path.insert(0, "/opt/tools")
from rcb_client import Robot, EpisodeOver
HERE = os.path.dirname(os.path.abspath(__file__))
Q = np.load(os.path.join(HERE, "oracle_qpos.npy")).astype(np.float64)
META = os.path.join(HERE, "oracle_meta.json")
M = json.load(open(META)) if os.path.exists(META) else {}
K, INTERP, SETTLE_S = int(M.get("K", 1)), M.get("interpolate", "hold"), float(M.get("settle_s", 1.0))
r = Robot(timeout=3600)
spec = r.spec()
cdt = float(spec["control_dt"])
dt = K * cdt
ahead = int(spec["timing"].get("max_ahead_steps") or round(float(spec["max_chunk_s"]) / cdt))
CH = max(1, min(int(float(spec["max_chunk_s"]) / dt + 1e-9), ahead // (2 * K)))   # rows per chunk: half the look-ahead
end = len(Q) * K + int(round(SETTLE_S / cdt))                                    # the last row's step + the settle
print("spec:", spec["protocol"], "slowdown:", spec["timing"]["slowdown"], "rows:", len(Q), "K:", K, "chunk:", CH,
      flush=True)
t0, k, late = time.time(), 0, 0
try:
    while True:
        st = r.status()
        if st["done"]:
            print("episode ended by itself:", st.get("reason"), flush=True)
            break
        steps = int(st["control_steps"])
        if k * CH < len(Q) and (k == 0 or steps >= k * CH * K - CH * K):
            res = r.submit("joint_position", Q[k * CH:(k + 1) * CH], dt=dt, interpolate=INTERP, at=k * CH * K,
                           cameras=[], note=f"oracle rows from step {k * CH * K}")
            late += int(res.meta.get("late_steps") or 0)
            k += 1
            continue
        if k * CH >= len(Q) and steps >= end:
            print("finish:", r.finish(), flush=True)
            break
        time.sleep(0.02)
except EpisodeOver as e:
    print("episode over:", e, flush=True)
print("late_steps:", late, "status:", r.status(), "wall %.0fs" % (time.time() - t0), flush=True)
