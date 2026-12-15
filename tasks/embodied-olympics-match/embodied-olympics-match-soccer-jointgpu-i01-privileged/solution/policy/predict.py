"""One-control-step prediction of our robots' state with a private copy of the match physics (practice.py: the same
scene, row limiter, PD and motors), so that a 20 ms gait can fill both rows of each 40 ms view."""
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "sim"))
import practice as PR  # noqa: E402

NAMES = ("A1", "A2", "B1", "B2")


class Predictor:
    def __init__(self):
        self.sim = PR.Practice()
        self.sim.parked = set()

    def predict(self, truth, rows_now, targets):
        """truth: the view's truth (qpos, qvel); rows_now: {name: row in effect}; targets: {name: 12 targets} for
        our robots. Returns {name: (quat, gyro, q, qd)} after one control step."""
        sim, d = self.sim, self.sim.d
        d.qpos[:] = truth["qpos"]
        d.qvel[:] = truth["qvel"]
        d.qacc_warmstart[:] = 0.0
        sim.k = 0
        sim.pushes = []
        for n in NAMES:
            r = sim.rob[n]
            sim.held[n] = 0
            sim.row[n] = np.asarray(rows_now[n], float) if n in rows_now else d.qpos[r.jq].copy()
        import mujoco
        mujoco.mj_forward(sim.m, d)
        sim.step({n: t for n, t in targets.items()})
        out = {}
        for n in targets:
            r = sim.rob[n]
            out[n] = (d.qpos[r.rq + 3:r.rq + 7].copy(), d.sensordata[r.s_gyro:r.s_gyro + 3].copy(),
                      d.qpos[r.jq].copy(), d.qvel[r.jv].copy())
        return out
