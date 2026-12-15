"""Shot design: which blade normal / velocity sends the ball where (own contact model + ball model)."""
from __future__ import annotations

import numpy as np

from ttlib import BallModel, ContactModel, FastBall, frame_from_normal

OFF = 0.02 + 0.0075          # ball centre to blade centre along the normal at contact


class ShotDesigner:
    def __init__(self):
        self.bm = BallModel()
        self.cm = ContactModel()
        self.fb = FastBall()

    def outgoing(self, ball_q, ball_v, n, vp, handle=(-1.0, 0.0, 0.0)):
        """Ball state (qpos7, qvel6) 10 ms before contact; the blade meets the ball's predicted position at contact.
        Returns the ball state 15 ms after the nominal contact."""
        n = np.asarray(n, float) / np.linalg.norm(n)
        # the ball's free position 10 ms later (ballistic, short)
        self.bm.set(ball_q, ball_v)
        import mujoco as mj
        for _ in range(10):
            mj.mj_step(self.bm.m, self.bm.d)
        pc = self.bm.d.qpos[0:3].copy()
        blade_c = pc - OFF * n
        R = frame_from_normal(n, handle)
        q, v, touched = self.cm.hit(ball_q, ball_v, blade_c - np.asarray(vp) * 0.010, R, vp, n_steps=25)
        return q, v, touched, blade_c

    def actual_eval(self, ball_q, ball_v, blade_c, n, vp):
        """The return as the rehearsed blade (centre, normal, velocity at the contact step) would play it."""
        n = np.asarray(n, float) / np.linalg.norm(n)
        R = frame_from_normal(n)
        q, v, touched = self.cm.hit(ball_q, ball_v, np.asarray(blade_c) - np.asarray(vp) * 0.010, R, vp, n_steps=25)
        if not touched:
            return None
        f = self.fast_flight(q, v, 900)
        b = f["bounces"]
        if not b:
            return None
        return {"b1": b[0][1], "net": f["net"], "net_z": f["net_z"], "v_out": v[:3].copy()}

    def flight(self, q, v, n=1600):
        """Bounces etc. of the flight: dict with table events and apex after the 2nd bounce."""
        P, V, ev = self.bm.rollout(q, v, n)
        tb = [(i, p) for i, k, p in ev if k == "table"]
        net = any(k == "net" for i, k, p in ev)
        res = {"P": P, "V": V, "bounces": tb, "net": net}
        # net crossing height
        ix = np.flatnonzero((P[:-1, 1] < 0) & (P[1:, 1] >= 0))
        res["net_z"] = float(P[ix[0], 2]) if len(ix) else None
        return res

    def fast_flight(self, q, v, n=900):
        P, V, ev = self.fb.rollout(q, v, n)
        tb = [(i, p) for i, k, p in ev if k == "table"]
        net = any(k == "net" for i, k, p in ev)
        res = {"P": P, "V": V, "bounces": tb, "net": net}
        ix = np.flatnonzero((P[:-1, 1] < 0) & (P[1:, 1] >= 0))
        res["net_z"] = float(P[ix[0], 2]) if len(ix) else None
        return res

    def net_height(self, p0, v):
        P, V, ev = self.fb.rollout(np.r_[p0, 1.0, 0.0, 0.0, 0.0], np.r_[v, 0.0, 0.0, 0.0], 500)
        ix = np.flatnonzero((P[:-1, 1] < 0) & (P[1:, 1] >= 0))
        return float(P[ix[0], 2]) if len(ix) else None

    def vout_for_landing(self, p0, vy, X, Y, v0=None, iters=8):
        """Flight-only (no spin): (vx, vz) so that the ball from p0 with vy lands at (X, Y)."""
        p0 = np.asarray(p0, float)
        T = (Y - p0[1]) / vy * 1.06
        x = np.array([(X - p0[0]) / T, (0.02 - p0[2] + 0.5 * 9.81 * T * T) / T]) if v0 is None else np.array(v0, float)
        q0 = np.r_[p0, 1.0, 0.0, 0.0, 0.0]

        def F(x):
            P, V, ev = self.fb.rollout(q0, np.r_[x[0], vy, x[1], 0.0, 0.0, 0.0], 800)
            tb = [p for i, k, p in ev if k == "table"]
            if not tb:
                return None
            return np.array([tb[0][0] - X, tb[0][1] - Y])
        for _ in range(iters):
            f = F(x)
            if f is None:
                return None
            if np.max(np.abs(f)) < 0.01:
                return np.array([x[0], vy, x[1]])
            J = np.zeros((2, 2))
            for k in range(2):
                dx = np.zeros(2); dx[k] = 1e-2
                f2 = F(x + dx)
                if f2 is None:
                    return None
                J[:, k] = (f2 - f) / 1e-2
            try:
                x = x - np.clip(np.linalg.solve(J, f), -1.0, 1.0)
            except np.linalg.LinAlgError:
                return None
        return None

    def serve_eval(self, ball_q, ball_v, n, vp):
        q, v, touched, bc = self.outgoing(ball_q, ball_v, n, vp)
        if not touched:
            return None
        f = self.flight(q, v)
        b = f["bounces"]
        out = {"touched": True, "net": f["net"], "net_z": f["net_z"], "blade_c": bc, "v_out": v[:3].copy(),
               "spin": v[3:].copy()}
        if len(b) < 2:
            out["ok"] = False
            return out
        out["b1"] = b[0][1]; out["b2"] = b[1][1]
        P, V = f["P"], f["V"]
        i2 = b[1][0]
        j = min(i2 + 3, len(P) - 1)
        while j < len(V) - 1 and V[j, 2] > 0:
            j += 1
        out["apex2"] = P[j]
        out["ok"] = bool(b[0][1][1] < -0.05 and b[1][1][1] > 0.0 and not f["net"])
        return out

    def return_eval(self, ball_q, ball_v, n, vp):
        q, v, touched, bc = self.outgoing(ball_q, ball_v, n, vp)
        if not touched:
            return None
        f = self.fast_flight(q, v, 900)
        b = f["bounces"]
        out = {"net": f["net"], "net_z": f["net_z"], "blade_c": bc, "v_out": v[:3].copy(), "spin": v[3:].copy()}
        if not b:
            out["ok"] = False
            return out
        out["b1"] = b[0][1]
        P, V = f["P"], f["V"]
        i1 = b[0][0]
        j = min(i1 + 3, len(P) - 1)
        while j < len(V) - 1 and V[j, 2] > 0 and P[j, 1] < 1.55:
            j += 1
        out["hit_pt"] = P[j]
        out["ok"] = bool(0.05 < b[0][1][1] < 1.37 and abs(b[0][1][0]) < 0.76)
        return out


def normal_from_angles(yaw, pitch):
    """yaw about z from +y (positive towards +x), pitch up from horizontal."""
    return np.array([np.sin(yaw) * np.cos(pitch), np.cos(yaw) * np.cos(pitch), np.sin(pitch)])
