"""Oracle (standard mode): streams the privileged reference's joint targets (`oracle_qpos.npy`, one row per 50 ms control
step) as ten-second `joint_position` chunks (`hold`, dt = 0.05 s) through the same client an agent has, then sends
/finish. The service executes the rows as sent, so the episode runs exactly the recorded rows. Uses no privileged
information at run time (only the pre-recorded targets).

The script follows spec()["on_service_error"]: after a connection error or a 5xx it waits until the service answers
again (it resumed the SAME episode), reads how many control steps it executed and continues from the next row."""
import os, sys, time
import numpy as np
import requests
sys.path.insert(0, "/opt/tools")
from rcb_client import Robot, EpisodeOver
HERE = os.path.dirname(os.path.abspath(__file__))
Q = np.load(os.path.join(HERE, "oracle_qpos.npy")).astype(np.float64)           # (N, 6), one row per control step
r = Robot(timeout=3600)
spec = r.spec(); dt = float(spec["control_dt"]); CH = int(round(float(spec["max_chunk_s"]) / dt))
CAM = dict(cameras=["canvas_cam"], video="none")                                # one camera's last frame: a cheap call
print("spec:", spec["protocol"], "rows:", len(Q), flush=True)


def wait_status() -> dict:
    t = time.time()
    while time.time() - t < 3600:
        try:
            return r.status()
        except requests.exceptions.HTTPError as e:
            if e.response is not None and e.response.status_code == 409:
                raise SystemExit(f"the service gave up on this trial: {e}")
            time.sleep(3)
        except requests.exceptions.RequestException:
            time.sleep(3)
    raise RuntimeError("the service did not come back")


i, crashes = int(r.status()["control_steps"]), 0
while i < len(Q):
    try:
        res = r.submit("joint_position", Q[i:i + CH], dt=dt, interpolate="hold", note=f"oracle rows {i}..", **CAM)
    except EpisodeOver as e:
        print("episode over:", e, flush=True); break
    except (requests.exceptions.RequestException, RuntimeError) as e:   # the service crashed: it resumes the same episode
        crashes += 1
        print(f"service error ({type(e).__name__}: {str(e)[:120]}); waiting for it to resume", flush=True)
        if crashes > 6:
            raise
        st = wait_status()
        if st.get("done"):
            break
        i = int(st["control_steps"]); continue
    i = int(res.meta["control_steps"])
    if res.meta["done"]:
        print("done:", res.meta["reason"], "at control step", i, flush=True); break
print("finish:", r.finish(), flush=True)
