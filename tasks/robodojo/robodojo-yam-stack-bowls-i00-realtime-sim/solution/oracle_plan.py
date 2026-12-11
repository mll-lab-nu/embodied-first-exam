"""Oracle (realtime mode) with the protocol's reset-retry: plans the privileged oracle's actions (`oracle_qpos.npy`,
RoboDojo's 14-D joint action, one row per 40 ms control step, `hold`) into the episode from control step 0, through the
same realtime client an agent has (each chunk planned at its own step while the one before it runs), lets the scene
settle, and then uses the episode's resets: /reset and the same rows again, until the reset budget is spent; the last
episode is the one graded, ended with /finish. The rows were recorded after a reset of the frozen layout; this task's
resets are not bit-identical, so a later episode starts from a slightly different state and the rows may succeed there
when they did not in the first. Uses no privileged information at run time and no success signal (there is none)."""
import os, sys, time
import numpy as np
sys.path.insert(0, "/opt/tools")
from rcb_client import Robot, EpisodeOver
HERE = os.path.dirname(os.path.abspath(__file__))
Q = np.load(os.path.join(HERE, "oracle_qpos.npy")).astype(np.float64)
SETTLE = 25                                   # control steps (1 s) held after the last row before a reset
r = Robot(timeout=3600)
spec = r.spec(); dt = float(spec["control_dt"]); CH = int(round(float(spec["max_chunk_s"]) / dt))
print("spec:", spec["protocol"], "slowdown:", spec["timing"]["slowdown"], "rows:", len(Q), flush=True)


def episode() -> bool:
    """The rows from step 0, then SETTLE held steps; False if the episode ended on its own."""
    r.submit("joint_position", Q[:CH], dt=dt, interpolate="hold", at=0, cameras=[], note="oracle rows from step 0")
    k = 1
    while True:
        st = r.status()
        if st["done"]:
            return False
        if k * CH < len(Q) and st["control_steps"] >= k * CH - CH // 2:
            res = r.submit("joint_position", Q[k * CH:(k + 1) * CH], dt=dt, interpolate="hold", at=k * CH, cameras=[],
                           note=f"oracle rows from step {k * CH}")
            print(f"planned rows {k * CH}.. (late_steps {res.meta['late_steps']})", flush=True)
            k += 1
        if k * CH >= len(Q) and st["control_steps"] >= len(Q) + SETTLE:
            return True
        time.sleep(0.05)


t0 = time.time()
ep = 1
try:
    while episode():
        try:
            r.reset(cameras=[])
        except (EpisodeOver, RuntimeError) as e:   # the reset budget is spent: this episode is the graded one
            print("no reset left:", e, flush=True)
            break
        ep += 1
        print("reset: episode", ep, flush=True)
    st = r.status()
    if not st["done"]:
        print("finish:", r.finish(), flush=True)
except EpisodeOver as e:
    print("episode over:", e, flush=True)
print("status:", r.status(), "episodes", ep, "wall %.0fs" % (time.time() - t0), flush=True)
