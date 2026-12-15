"""The stroke: joint-target rows that put the blade at a pose and velocity at a given control step, within the real
limits, using the toolkit's kinematics and servo model (lag compensated by rehearsal on the servo model)."""
from __future__ import annotations

import numpy as np

import ttlib  # noqa: F401  (sets RO_ROBOT_XML)
from ttlib import frame_from_normal
from tt_kinematics import PaddleKinematics
from tt_servo import RobotSim

DT = 0.01
VEL = np.array([2.0, 2.0, 2.175, 2.175, 2.175, 2.175, 2.61, 2.61, 2.61])
ACC = np.array([8.0, 8.0, 15.0, 7.5, 10.0, 12.5, 15.0, 20.0, 20.0])
HOME = np.array([0.0, -1.75])
Q_READY = np.array([0.0, -1.75, 0.286, 0.415, -0.906, -2.167, 1.277, 0.98, -1.048])


def quintic(p0, v0, p1, v1, T, ts):
    """Rows of a quintic (zero acceleration at both ends) at times ts in (0, T]."""
    p0, v0, p1, v1 = (np.asarray(x, float) for x in (p0, v0, p1, v1))
    T = float(T)
    a0 = p0
    a1 = v0
    h = p1 - p0 - v0 * T
    dv = v1 - v0
    a3 = (10 * h - 4 * dv * T) / T ** 3
    a4 = (-15 * h + 7 * dv * T) / T ** 4
    a5 = (6 * h - 3 * dv * T) / T ** 5
    ts = np.asarray(ts, float)[:, None]
    return a0 + a1 * ts + a3 * ts ** 3 + a4 * ts ** 4 + a5 * ts ** 5


def rows_problem(Q, prev, prev_vel):
    a = np.vstack([prev[None], Q])
    v = np.diff(a, axis=0) / DT
    if (np.abs(v) > VEL * 0.995).any():
        i, j = np.argwhere(np.abs(v) > VEL * 0.995)[0]
        return f"vel row {i} joint {j} {v[i, j]:.3f}"
    v = np.vstack([prev_vel[None], v])
    acc = np.diff(v, axis=0) / DT
    if (np.abs(acc) > ACC * 0.995).any():
        i, j = np.argwhere(np.abs(acc) > ACC * 0.995)[0]
        return f"acc row {i} joint {j} {acc[i, j]:.3f}"
    return None


def _brake(d, a):
    d = np.maximum(0.0, np.asarray(d, float))
    return np.sqrt(a * a * DT ** 2 / 4.0 + 2.0 * a * d) - a * DT / 2.0


FV = np.array([0.75, 0.75] + [0.85] * 7)
FA = np.array([0.5, 0.5] + [0.95] * 7)


def limit_rows(rows, q_prev, v_prev, lo, hi, fv=FV, fa=FA):
    """Rows clamped in order to the per-step velocity and acceleration limits (and braking for the ranges)."""
    vmax, amax = VEL * fv, ACC * fa
    q, v = np.asarray(q_prev, float).copy(), np.asarray(v_prev, float).copy()
    out = np.zeros_like(rows)
    for i, r in enumerate(rows):
        v_new = np.clip(np.clip((r - q) / DT, v - amax * DT, v + amax * DT), -vmax, vmax)
        up, dn = _brake(hi - q, 0.9 * amax), _brake(q - lo, 0.9 * amax)
        v_new = np.clip(v_new, np.maximum(-dn, v - amax * DT), np.minimum(up, v + amax * DT))
        qn = np.clip(q + v_new * DT, lo, hi)
        v, q = (qn - q) / DT, qn
        out[i] = q
    return out


class TableCheck:
    """Distance from the arm's distal links and the paddle to the table top (kinematics only)."""

    GEOMS = ["link4_c", "link5_c0", "link5_c1", "link5_c2", "link6_c", "link7_c", "paddle_handle", "paddle_blade"]

    def __init__(self, xml_path):
        import re
        import mujoco as mj
        from pathlib import Path
        self.mj = mj
        xml = Path(xml_path).read_text()
        xml = re.sub(r'meshdir="[^"]*"', f'meshdir="{(Path(xml_path).parent / "assets").resolve()}"', xml, count=1)
        xml = xml.replace("<worldbody>", '<worldbody><geom name="tt_table" type="box" size="0.7625 1.37 0.02" '
                          'pos="0 0 -0.02" contype="0" conaffinity="0"/>'
                          '<geom name="tt_net" type="box" size="0.915 0.005 0.07625" pos="0 0 0.07625" '
                          'contype="0" conaffinity="0"/>', 1)
        self.m = mj.MjModel.from_xml_string(xml)
        self.d = mj.MjData(self.m)
        m = self.m
        self.table = mj.mj_name2id(m, mj.mjtObj.mjOBJ_GEOM, "tt_table")
        self.net = mj.mj_name2id(m, mj.mjtObj.mjOBJ_GEOM, "tt_net")
        self.g = [mj.mj_name2id(m, mj.mjtObj.mjOBJ_GEOM, n) for n in self.GEOMS]
        names = ["base_x", "base_y"] + [f"joint{i}" for i in range(1, 8)]
        self.qadr = np.array([m.jnt_qposadr[mj.mj_name2id(m, mj.mjtObj.mjOBJ_JOINT, j)] for j in names])
        self.ft = np.zeros(6)

    def dist(self, q9):
        mj, m, d = self.mj, self.m, self.d
        d.qpos[self.qadr] = q9
        mj.mj_kinematics(m, d)
        best = 1.0
        for g in self.g:
            for o in (self.table, self.net):
                x = mj.mj_geomDistance(m, d, o, g, 0.2, self.ft)
                if x != 0.0:
                    best = min(best, x)
        return float(best)


class Stroker:
    def __init__(self):
        self.K = PaddleKinematics()
        self.S = RobotSim()
        self.lo, self.hi = self.K.lo, self.K.hi
        self.backswing = False
        self.n_back = 28
        import os
        self.TC = TableCheck(os.environ["RO_ROBOT_XML"])

    # ------------------------------------------------------------------ helpers
    def ik(self, p, n, base, q_ref=None, handle=(-1.0, 0.0, 0.0)):
        q_ref = Q_READY[2:] if q_ref is None else q_ref
        n = np.asarray(n, float) / np.linalg.norm(n)
        R0 = frame_from_normal(n, handle)
        best = None
        for ang in (0.0, 0.4, -0.4, 0.8, -0.8, 1.2, -1.2):
            c, s_ = np.cos(ang), np.sin(ang)
            R = R0.copy()
            R[:, 1] = c * R0[:, 1] + s_ * R0[:, 2]
            R[:, 2] = -s_ * R0[:, 1] + c * R0[:, 2]
            qa, err = self.K.solve(p, R=R, q0=q_ref, base=base, iters=120)
            if err > 1e-3:
                continue
            cost = float(np.max(np.abs(qa - q_ref) / VEL[2:]))
            if p[1] > -1.45 and self.TC.dist(np.r_[base, qa]) < 0.04:
                cost += 10.0
            if best is None or cost < best[2]:
                best = (qa, err, cost)
        if best is None:
            qa, err = self.K.solve(p, normal=n, q0=q_ref, base=base, iters=200)
            return qa, err
        return best[0], best[1]

    ARM_W = np.array([1.0, 1.0, 1.0, 1.0, 0.7, 0.5, 0.4])

    def weights(self, base_w):
        W = VEL.copy()
        W[:2] *= base_w
        if self.backswing:
            W[2:] *= self.ARM_W
        return W

    def weights_at(self, q9, base_w):
        W = self.weights(base_w)
        if q9[1] > -1.68:                               # near the front of the rail travel: no base push
            W[1] = 1e-3
        return W

    def joint_vel(self, q9, vp, base_w=0.5):
        """9 joint velocities (base included) giving the blade linear velocity vp: speed-weighted least norm."""
        J = self.K.jacobian(q9)[:3]
        W = self.weights_at(q9, base_w)
        return W * (np.linalg.pinv(J * W) @ np.asarray(vp, float))

    def build(self, q_s, k_lead, n_c, q_c, qd_c, q_rest, n_ft, n_ret, b_arrive=None, n_arm=None, clamp=True):
        """Rows from the held target q_s (at rest): row i = step k0 + i. Contact at the end of row n_c - 1."""
        n_ft = max(n_ft, int(np.ceil(np.max(1.6 * np.abs(qd_c) / (0.6 * ACC)) / DT)))
        n_ft = max(n_ft, int(np.ceil(np.max(1.9 * np.abs(qd_c) / 2 / (0.8 * VEL)) / DT)))
        Tc = n_c * DT
        ts = np.arange(1, n_c + 1) * DT
        A = quintic(q_s, np.zeros(9), q_c, qd_c, Tc, ts)
        if self.backswing:
            nb = min(n_c - 1, self.n_back)
            Tb = nb * DT
            q_b = np.clip(q_c[2:] - qd_c[2:] * Tb / 2, self.lo[2:] + 0.01, self.hi[2:] - 0.01)
            d = np.abs(q_b - q_s[2:])
            T1 = max(0.12, float(np.max(1.875 * d / (0.8 * VEL[2:]))), float(np.max(np.sqrt(5.8 * d / (0.8 * ACC[2:])))))
            n1 = int(np.ceil(T1 / DT))
            n1 = max(1, min(n1, n_c - nb))
            A[:, 2:] = q_s[2:]
            i1 = n_c - nb - n1
            A[i1:i1 + n1, 2:] = quintic(q_s[2:], np.zeros(7), q_b, np.zeros(7), n1 * DT, np.arange(1, n1 + 1) * DT)
            A[n_c - nb:, 2:] = quintic(q_b, np.zeros(7), q_c[2:], qd_c[2:], Tb, np.arange(1, nb + 1) * DT)
        else:
            na = n_c if n_arm is None else min(n_c, n_arm)
            if na < n_c:                                   # the arm waits, then swings in the last na rows
                A[:, 2:] = q_s[2:]
                A[n_c - na:, 2:] = quintic(q_s[2:], np.zeros(7), q_c[2:], qd_c[2:], na * DT, np.arange(1, na + 1) * DT)
        Tf = n_ft * DT
        q_ft = np.clip(q_c + qd_c * Tf / 2, self.lo + 0.02, self.hi - 0.02)
        tf = np.arange(1, n_ft + 1) * DT
        F = quintic(q_c, qd_c, q_ft, np.zeros(9), Tf, tf)
        dlt = np.abs(q_rest - q_ft)
        T_ret = max(n_ret * DT, float(np.max(1.875 * dlt / (0.85 * VEL))), float(np.max(np.sqrt(5.8 * dlt / (0.8 * ACC)))))
        n_ret = int(np.ceil(T_ret / DT))
        n_ret = max(1, min(n_ret, 300 - n_c - n_ft))
        tr = np.arange(1, n_ret + 1) * DT
        R = quintic(q_ft, np.zeros(9), q_rest, np.zeros(9), n_ret * DT, tr)
        rows = np.clip(np.vstack([A, F, R]), self.lo, self.hi)
        if not clamp:
            self.last_clamp = (0.0, 0)
            return rows
        lim = limit_rows(rows, q_s, np.zeros(9), self.lo, self.hi)
        dd = np.abs(lim[:n_c] - rows[:n_c]).max(0)
        self.last_clamp = (round(float(dd.max()), 3), int(dd.argmax()))
        return lim

    def rehearse(self, st, rows, n_hold, upto):
        S = self.S
        S.reset(st["q"], st["qd"], st["q_target"], st.get("servo"))
        hold = np.asarray(st["q_target"], float)
        for _ in range(n_hold):
            S.step(hold)
        out = S.rollout(rows[:upto])
        return out

    def plan(self, st, k_now, k0, n_c, p_c, n_vec, vp, base_c, q_rest=Q_READY, n_ft=25, n_ret=30, iters=3,
             q_ref=None, b_arrive=None, base_w=0.5, n_arm=None, clamp=True, check_table=True, backswing=False):
        """st: the robot's observed state (q, qd, q_target, servo). The arm must be at rest on its target.
        Returns (rows, info)."""
        p_c = np.asarray(p_c, float); vp = np.asarray(vp, float)
        self.backswing = backswing
        vz = float(vp[2]) if len(vp) == 3 else 0.0
        self.n_back = 28
        if vz > 0.05 and p_c[1] > -1.4:                # over the table: the backswing may not reach down to it
            self.n_back = int(np.clip(2.0 * (p_c[2] - 0.085) / vz / DT, 10, 28))
        n_vec = np.asarray(n_vec, float) / np.linalg.norm(n_vec)
        q_s = np.asarray(st["q_target"], float)
        qa, err = self.ik(p_c, n_vec, base_c, q_s[2:] if q_ref is None else q_ref)
        if err > 5e-3:
            return None, {"why": f"ik {err:.4f}"}
        q_c = np.r_[base_c, qa]
        qd_c = self.joint_vel(q_c, vp, base_w)
        q_c_ref, qd_c_ref = q_c.copy(), qd_c.copy()
        self.dbg = (np.round(q_c - q_s, 2), np.round(qd_c, 2))
        n_hold = max(0, k0 - k_now)
        if np.max(np.abs(np.asarray(st["qd"], float))) < 1e-3 and np.max(np.abs(np.asarray(st["q"]) - q_s)) < 2e-3:
            n_hold = 0                                  # at rest on its target: holding changes nothing
        info = {}
        for it in range(iters + 1):
            rows = self.build(q_s, n_hold, n_c, q_c_ref, qd_c_ref, q_rest, n_ft, n_ret, b_arrive, n_arm, clamp)
            out = self.rehearse(st, rows, n_hold, n_c + 1)
            p, nn, v, q, qd = out[n_c - 1]
            ep = p_c - p
            ev = vp - v
            en = np.cross(nn, n_vec)
            info = {"contact": (p.copy(), nn.copy(), v.copy()), "clamp": self.last_clamp, "pos_err": float(np.linalg.norm(ep)), "vel_err": float(np.linalg.norm(ev)),
                    "n_err_deg": float(np.degrees(np.arcsin(min(1.0, np.linalg.norm(en))))), "it": it}
            if it == iters or (info["pos_err"] < 0.003 and info["vel_err"] < 0.05 and info["n_err_deg"] < 1.0):
                break
            J = self.K.jacobian(q)
            Jp = np.linalg.pinv(J[:, 2:])
            q_c_ref[2:] += Jp @ np.r_[ep, en]
            W = self.weights_at(q_c, base_w)
            qd_c_ref += W * (np.linalg.pinv(J[:3] * W) @ ev)
        why = rows_problem(rows, q_s, np.zeros(9))
        info["limits"] = why
        if check_table:
            dmin = min(self.TC.dist(r) for r in rows[max(0, n_c - 60):n_c + 30:2])
            info["table"] = round(dmin, 4)
        return rows, info
