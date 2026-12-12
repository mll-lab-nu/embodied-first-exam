"""Oracle (privileged): replay the reference rows (solution/oracle_actions.npy: a scripted rollout of this instance that read
the simulator's true object poses, recorded and replay-checked) with the agent's own tooling from the frozen start, and save
the rows as /app/output/trajectory.npz (the grader replays them up to 3 times in fresh processes)."""
import json, os
import numpy as np
from rcb_robodojo import Session
HERE = os.path.dirname(os.path.abspath(__file__))
s = Session("arrange_largest_number", instance="/app/instance.json", strict=True)
rows = np.load(os.path.join(HERE, "oracle_actions.npy")).astype(np.float64)
st = s.replay(rows)
s.save_trajectory(rows[:int(st["actions"])], "/app/output/trajectory.npz", meta={"source": "reference rows"})
print(json.dumps({k: st[k] for k in ("success", "end_reason", "actions", "state_sha")}), flush=True)
s._log_end()
os._exit(0 if st["success"] else 1)      # Isaac's app.close() can hang at shutdown
