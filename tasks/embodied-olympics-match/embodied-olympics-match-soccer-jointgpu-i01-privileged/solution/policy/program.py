import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import numpy as np  # noqa: E402

import gait as G  # noqa: E402
import team as T  # noqa: E402


def make_policy(config):
    return Policy()


class Policy:
    def __init__(self):
        self.g = G.Gait(os.environ.get("GAIT_NPZ") or os.path.join(HERE, "gait.npz"))
        self.walk = {r: G.Walker(self.g) for r in ("1", "2")}
        self.team = T.Team()
        self.down = {"1": True, "2": True}
        self.pred = None
        if self.g.dec == 1 and not os.environ.get("NO_PREDICT"):
            try:
                import predict
                self.pred = predict.Predictor()
            except Exception:
                self.pred = None

    def act(self, view):
        st = view["state"]
        if st["phase"] == "unit_over":
            for r in self.walk:
                self.down[r] = True
            return {"type": "ready"}
        if st["phase"] != "playing":
            return None
        try:
            cmds = self.team.commands(view)
        except Exception:
            cmds = {}
        k = int(view["truth"].get("k", st.get("step", 0)))
        active = []
        for r in ("1", "2"):
            rs = st["robots"][r]
            if rs.get("fallen") or rs.get("penalized") or view["truth"]["robots"]["us" + r]["bench"]:
                self.down[r] = True
                continue
            if self.down[r]:
                self.walk[r].reset()
                self.down[r] = False
            active.append(r)
        if not active:
            return None
        rows = {r: self.walk[r].step(st["robots"][r], cmds.get(r, [0.0, 0.0, 0.0]), k) for r in active}
        rows2 = {r: rows[r] for r in active}
        if self.pred is not None:
            try:
                rows2 = self._second(view, active, rows, cmds, k)
            except Exception:
                rows2 = {r: rows[r] for r in active}
        return [{"type": "traj", "entity": r, "k0": k, "q": [rows[r], rows2[r], rows2[r]]} for r in active]

    def _second(self, view, active, rows, cmds, k):
        st = view["state"]
        now = {"A" + r: st["robots"][r]["row"] for r in ("1", "2")}
        pr = self.pred.predict(view["truth"], now, {"A" + r: rows[r] for r in active})
        out = {}
        for r in active:
            quat, gyro, q, qd = pr["A" + r]
            rs = {"trunk_quat": quat, "gyro": gyro, "joint_pos": q, "joint_vel": qd}
            out[r] = self.walk[r].step(rs, cmds.get(r, [0.0, 0.0, 0.0]), k + 1)
        return out
