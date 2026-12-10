"""Oracle, with sim access: checks the practice copy first (spec, a one-second hold, a reset), then the realtime
oracle runs the live episode unchanged (its first submit closes the practice copy)."""
import numpy as np
from practice_client import Robot

p = Robot()
spec = p.spec()
res = p.hold(1.0, cameras=[], video="none")
print("practice:", spec["protocol"], "control_steps", res.meta["control_steps"], flush=True)
p.reset()
print("practice reset ok", flush=True)
