"""Oracle (privileged): a scripted press recorded as control steps on this frozen instance (the gripper closed, the hand
straight down over the target button, lowered in 5 mm steps until the press counts), up to the task's success; replayed
with the task's tooling and handed in."""

import os
from pathlib import Path

import numpy as np
import vlb_tool

actions = np.load(Path(__file__).with_name("oracle.npy"))
s = vlb_tool.Session("/app/instance.json")
print(s.replay(actions), flush=True)
print(s.save_trajectory(actions), flush=True)
os._exit(0)  # dm_control's render threads otherwise race the interpreter's teardown
