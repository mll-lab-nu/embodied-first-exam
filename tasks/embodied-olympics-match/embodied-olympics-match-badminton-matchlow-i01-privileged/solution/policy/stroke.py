"""My stroke skill: given the robot's state at the plan's first step and the shuttle's predicted flight, the joint-target
rows that put the racket head at the contact point at the contact time with the face normal along the wanted launch
direction and the head speed that gives the wanted launch speed (the contact law), rehearsed on the servo model with
the racket recorded per ms and corrected for the servo's lag; the rehearsal is then checked against the contact law."""
import math

import numpy as np

import bmcore as B
from robot import MsSim, RacketKinematics, XML, HERE

DT = 0.01
VLIM_ROW = B.VEL_LIMIT * DT
ARM_V_PLAN = B.ARM_VEL_OP * 0.92          # planned joint speeds stay below this (the reflex is at 1.05 x the limit)
ARM_A_PLAN = B.ARM_ACC * 0.85


def hermite(q0, v0, q1, v1, T, n):
    t = np.arange(1, n + 1) * (T / n)
    s = t / T
    h00 = 2 * s ** 3 - 3 * s ** 2 + 1; h10 = s ** 3 - 2 * s ** 2 + s; h01 = -2 * s ** 3 + 3 * s ** 2; h11 = s ** 3 - s ** 2
    return h00[:, None] * q0 + h10[:, None] * T * v0 + h01[:, None] * q1 + h11[:, None] * T * v1


class BaseLaw:
    """The base's go-to law (the toolkit's), used to build base rows."""

    def __init__(self, K):
        self.K = K

    def plan(self, b, v, a, goal, n):
        rows, arrived = self.K.base_plan(b, v, goal, n, a)
        return rows, arrived


def ready_rows(tgt, tgt_prev, tgt_prev2, home, n, K):
    """The robot's own behaviour without a traj (the arm back to the ready pose at READY_SPEED of its limits, the base
    to `home` by the go-to law): n rows from the targets in force."""
    out = []
    t2, t1, t0 = np.asarray(tgt_prev2, float), np.asarray(tgt_prev, float), np.asarray(tgt, float)
    lim = B.ARM_VEL * DT * B.READY_SPEED
    for _ in range(n):
        v = (t0[:2] - t1[:2]) / DT
        acc = (t0[:2] - 2 * t1[:2] + t2[:2]) / DT ** 2
        b, _ = K.base_goto(t0[:2], v, home, acc)
        arm = t0[2:] + np.clip(B.Q0_ARM - t0[2:], -lim, lim)
        q = np.r_[b, arm]
        out.append(q)
        t2, t1, t0 = t1, t0, q
    return np.array(out).reshape(-1, 9)


class Stroke:
    def __init__(self):
        self.sim = MsSim()
        self.K = RacketKinematics(XML, meshdir=str(HERE / "assets"))
        self.excl = self.K.close_pairs(np.r_[0.0, -1.6, B.Q0_ARM])
        self.lo, self.hi = self.K.lo, self.K.hi

    # ------------------------------------------------------------------ helpers
    def clip_rows(self, rows, prev):
        """Rows clipped to the joint ranges and the per-step speed limits, step by step from prev."""
        out = []
        lim = VLIM_ROW * 0.999
        for q in rows:
            q = np.clip(q, self.lo + 1e-4, self.hi - 1e-4)
            q = prev + np.clip(q - prev, -lim, lim)
            out.append(q)
            prev = q
        return np.array(out)

    def demand(self, q_s, v_s, q_h, qd_h, n):
        sw = hermite(q_s, v_s, q_h, qd_h, n * DT, n)
        path = np.vstack([q_s - v_s * DT, q_s, sw])
        vel = np.diff(path, axis=0) / DT
        acc = np.diff(vel, axis=0) / DT
        return max(float(np.max(np.abs(vel) / ARM_V_PLAN)), float(np.max(np.abs(acc) / ARM_A_PLAN)))

    def arm_rows(self, q_s, v_s, q_h, qd_h, n_c, n_lin=6, n_post=3, n_tail=40):
        """Arm rows: hold, a cubic swing to (q_h - qd_h * n_lin * DT, qd_h), a constant-velocity run through q_h
        (reached at row n_c - 1) and n_post rows beyond it, a follow-through to rest, n_tail rows of rest.
        Returns (rows, n_sw)."""
        n_lin = min(n_lin, max(0, n_c - 12))
        q_a = q_h - qd_h * n_lin * DT
        n_av = n_c - n_lin
        n_sw = None
        rest = float(np.max(np.abs(v_s))) < 1e-6
        if rest:
            for n in range(10, n_av + 1):
                if self.demand(q_s, v_s, q_a, qd_h, n) <= 1.0:
                    n_sw = n
                    break
        if n_sw is None:
            n_sw = n_av
        pre = np.tile(q_s, (n_av - n_sw, 1)) if n_sw < n_av else np.zeros((0, 7))
        v0 = v_s if n_sw == n_av else np.zeros(7)
        sw = hermite(q_s, v0, q_a, qd_h, n_sw * DT, n_sw)
        lin = q_h + qd_h * (np.arange(-n_lin + 1, n_post + 1) * DT)[:, None]
        q_e = q_h + qd_h * n_post * DT
        n_f = max(20, int(math.ceil(float(np.max(1.6 * np.abs(qd_h) / ARM_A_PLAN)) / DT)))
        fo = hermite(q_e, qd_h, q_e + qd_h * 0.5 * n_f * DT, np.zeros(7), n_f * DT, n_f)
        tail = np.tile(fo[-1], (n_tail, 1))
        return np.vstack([pre, sw, lin, fo, tail]), n_sw

    def ik_free(self, z, nrm, q_ref, iters=60, w_ref=0.02):
        """Arm joints (7) with the racket head at height z and its face normal along +-nrm, nearest (speed-weighted)
        to q_ref; the head's horizontal offset from the base is free (the base takes it). Returns (qa, err, sign,
        xy offset of the head from the base)."""
        best = None
        Wv = B.ARM_VEL
        for sg in (1.0, -1.0):
            n_t = sg * np.asarray(nrm, float)
            q = np.asarray(q_ref, float).copy()
            for _ in range(iters):
                J = self.K.jacobian(np.r_[0.0, -1.6, q])[:, 2:]
                p = self.K.d.site_xpos[self.K.site]
                Rc = self.K.d.site_xmat[self.K.site].reshape(3, 3)
                n = Rc[:, 0]
                er = np.cross(n, n_t)
                if n @ n_t < 0:
                    er = er + 0.5 * np.cross(n, Rc[:, 1])
                e = np.r_[z - p[2], er]
                Jx = np.vstack([J[2:3], J[3:6]]) * Wv
                dq = Wv * (Jx.T @ np.linalg.solve(Jx @ Jx.T + 1e-3 * np.eye(4), e))
                s = float(np.max(np.abs(dq)))
                if s > 0.2:
                    dq *= 0.2 / s
                q = np.clip(q + dq, self.lo[2:] + 1e-3, self.hi[2:] - 1e-3)
                if float(np.linalg.norm(e)) < 1e-5:
                    break
            p, Rc = self.K.fk(np.r_[0.0, -1.6, q])
            err = abs(z - p[2]) + math.acos(min(1.0, max(-1.0, float(Rc[:, 0] @ n_t))))
            off = p[:2] - np.array([0.0, -1.6])
            travel = float(np.max(np.abs(q - q_ref) / Wv))
            cand = (err > 1e-3, travel, q, err, sg, off)
            if best is None or cand[:2] < best[:2]:
                best = cand
        return best[2], best[3], best[4], best[5]

    # ------------------------------------------------------------------ the rehearsal
    def rehearse(self, snap, rows, S, V, live_from=0):
        """Roll the rows out from snap with the racket per ms, the shuttle samples S, V (per ms from the first step:
        S[i] = the shuttle at i ms) and the contact law. Returns dict(hit=None | (ms, p_new, v_out, off, u), C, N,
        reflex, contact)."""
        self.sim.restore(snap)
        C, Nn = self.sim.roll_ms(rows)
        hit = None
        n = min(len(C), len(S))
        for i in range(max(1, live_from + 1), n):
            if S[i][1] >= 0:
                continue
            r = B.contact((C[i - 1], Nn[i - 1]), (C[i], Nn[i]), S[i - 1], S[i], V[i])
            if r is not None:
                hit = (i,) + r
                break
        return {"hit": hit, "C": C, "N": Nn, "reflex": self.sim.reflexes, "contact": self.sim.contact_steps}

    # ------------------------------------------------------------------ one stroke
    def plan(self, snap, tgt_hist, S, V, T_c, v_out, base_goal, q_seed=None, iters=5, base_hold=None,
             tail_base=None, verbose=False):
        """Rows from the plan's first step for a contact at ms T_c (S[T_c] = contact point) launching the shuttle at
        v_out, the base standing at base_goal. tgt_hist = (target, prev, prev2) in force at the first step.
        Returns dict or None."""
        t0, t1, t2 = (np.asarray(x, float) for x in tgt_hist)
        v_s9 = (t0 - t1) / DT
        a_b = (t0[:2] - 2 * t1[:2] + t2[:2]) / DT ** 2
        p_c = np.asarray(S[T_c], float)
        vs = np.asarray(V[T_c], float)
        sp = float(np.linalg.norm(v_out))
        nrm = np.asarray(v_out, float) / sp
        vin = float(vs @ nrm)
        u = max(0.05, (sp - B.E_SHUTTLE * max(0.0, -vin)) / B.RACKET_GAIN)
        v_p = u * nrm
        n_c = int(round(T_c / 10.0))
        if n_c < 15:
            return None
        q_ref = t0[2:] if q_seed is None else np.asarray(q_seed, float)
        W = np.diag(ARM_V_PLAN ** 2)
        if base_hold is not None:
            brows = np.tile(np.asarray(base_hold, float), (n_c + 200, 1))
            b_c = brows[n_c - 1]
            q_h, err = self.K.solve_near(p_c, normal=nrm, q_ref=q_ref, base=b_c, vel_limit=B.ARM_VEL)
            sg = 1.0
            if err > 2e-3:
                q_h, err = self.K.solve_near(p_c, normal=-nrm, q_ref=q_ref, base=b_c, vel_limit=B.ARM_VEL)
                sg = -1.0
            if err > 2e-3:
                return None
        else:
            q_h, err, sg, off = self.ik_free(p_c[2], nrm, q_ref)
            if err > 2e-3:
                return None
            b_c = p_c[:2] - off
            if base_goal is not None:
                b_c = np.asarray(base_goal, float)
            if (b_c < B.BASE_LO + 0.02).any() or (b_c > B.BASE_HI - 0.02).any():
                return None
            brows, arrived = self.K.base_plan(t0[:2], v_s9[:2], b_c, n_c + 200, a_b)
            if arrived is None or arrived > n_c - 3:
                return None
            if base_goal is not None:
                q_h, err = self.K.solve_near(p_c, normal=sg * nrm, q_ref=q_h, base=b_c, vel_limit=B.ARM_VEL)
                if err > 2e-3:
                    return None
        if self.K.clearance(np.r_[b_c, q_h], exclude=self.excl) < 0.02:
            return None
        J = self.K.jacobian(np.r_[b_c, q_h])[:, 2:]
        Jp = J[:3]
        qd_h = W @ Jp.T @ np.linalg.solve(Jp @ W @ Jp.T + 1e-9 * np.eye(3), v_p)
        ratio = float(np.max(np.abs(qd_h) / ARM_V_PLAN))
        if ratio > 1.0:
            return None
        q_goal, qd_goal = q_h.copy(), qd_h.copy()
        res = None
        for it in range(iters):
            arm, n_sw = self.arm_rows(t0[2:], v_s9[2:], q_goal, qd_goal, n_c)
            nb = len(arm)
            if tail_base is not None and nb > n_c + 5:
                bt = brows[:nb].copy()
            else:
                bt = brows[np.minimum(np.arange(nb), len(brows) - 1)]
            rows = self.clip_rows(np.concatenate([bt, arm], 1), t0)
            rh = self.rehearse(snap, rows[: n_c + 8], S, V)
            C, Nn = rh["C"], rh["N"]
            if len(C) <= T_c + 1:
                return None
            p_a = C[T_c]; n_a = Nn[T_c]; v_a = (C[T_c + 1] - C[T_c - 1]) / (2 * B.PHYS_DT)
            perr = float(np.linalg.norm(p_a - p_c))
            nerr = math.degrees(math.acos(min(1.0, abs(float(n_a @ nrm)))))
            verr = float(np.linalg.norm(v_a - v_p))
            if verbose:
                print("   v_a", v_a.round(2), "v_p", v_p.round(2))
                print(f"  it{it} perr {perr*100:.2f}cm nerr {nerr:.2f}deg verr {verr:.3f} n_sw {n_sw} hit {rh['hit'] is not None} refl {rh['reflex']} cont {rh['contact']}")
            sc = perr + 0.01 * nerr + 0.05 * verr
            if res is None or sc < res["score"]:
                res = {"score": sc, "rows": rows, "perr": perr, "nerr": nerr, "verr": verr, "hit": rh["hit"],
                       "reflex": rh["reflex"], "contact": rh["contact"], "q_hit": q_goal.copy(), "n_c": n_c,
                       "u": u, "nrm": nrm, "p_c": p_c, "base": b_c}
            if perr < 0.003 and nerr < 0.3 and verr < 0.05:
                break
            J = self.K.jacobian(np.r_[b_c, q_goal])[:, 2:]
            sgn = 1.0 if float(n_a @ (sg * nrm)) >= 0 else -1.0
            e = np.r_[p_c - p_a, np.cross(sgn * n_a, sg * nrm)]
            q_goal = np.clip(q_goal + J.T @ np.linalg.solve(J @ J.T + 1e-4 * np.eye(6), e), self.lo[2:] + 1e-3,
                             self.hi[2:] - 1e-3)
            Jp = J[:3]
            qd_goal = qd_goal + W @ Jp.T @ np.linalg.solve(Jp @ W @ Jp.T + 1e-9 * np.eye(3), v_p - v_a) * 0.8
            qd_goal = qd_goal / max(1.0, float(np.max(np.abs(qd_goal) / ARM_V_PLAN)))
        return res

    def full_check(self, snap, rows, S, V):
        """The whole motion rehearsed: the hit, reflexes, self-contact."""
        return self.rehearse(snap, rows, S, V)
