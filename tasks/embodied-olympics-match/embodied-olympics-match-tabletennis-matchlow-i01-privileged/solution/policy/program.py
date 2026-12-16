"""Table tennis, low level: own serve and return strokes on the toolkit (kinematics + servo model) and own ball /
contact models. Privileged: the ball's state from `truth`."""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ["RO_ROBOT_XML"] = str(HERE / "robot_only.xml")

import numpy as np  # noqa: E402

import ttlib  # noqa: E402
from shots import ShotDesigner, normal_from_angles  # noqa: E402
from stroke import Q_READY, VEL, ACC, DT, Stroker, quintic, rows_problem  # noqa: E402

# the serve (designed with the own models: a wide service that bounces at about (0.62, 0.45) on the far court)
TOSS_POS = np.array([0.3, -1.45, 0.25])
TOSS_H = 0.25
SERVE_Z = 0.30                      # strike the falling toss as it passes this height
SERVE_SPEED = 1.4                   # blade speed along its normal
SERVE_TARGET = (0.62, 0.45)
SERVE_ANGLES = (0.167, 0.463)       # initial guess of the blade normal (yaw, pitch)
SERVE_BASE = np.array([0.25, -2.05])
SERVE_NC = 40                       # swing rows up to the contact
S_SOFT = {True: 1.0, False: 1.3}     # blade speeds above this are penalised (serve receive / rally)
RECV_BASE = np.array([0.0, -1.53])
NC_MAX = 65                         # longest swing (rows up to the contact)
BASE_LO, BASE_HI = np.array([-1.0, -2.40]), np.array([1.0, -1.50])


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def goto_rows(q_from, q_to, frac=0.9):
    """Rest-to-rest quintic rows within frac of the speed / acceleration limits."""
    q_from, q_to = np.asarray(q_from, float), np.asarray(q_to, float)
    d = np.abs(q_to - q_from)
    T = max(0.1, float(np.max(1.875 * d / (frac * VEL))), float(np.max(np.sqrt(5.8 * d / (frac * ACC)))))
    n = min(300, int(np.ceil(T / DT)))
    ts = np.arange(1, n + 1) * DT
    return quintic(q_from, np.zeros(9), q_to, np.zeros(9), n * DT, ts)


class Policy:
    def __init__(self, config):
        t0 = time.time()
        self.ST = Stroker()
        self.D = ShotDesigner()
        self.busy_until = -1
        self.serve = None
        self.serve_rows = None
        self.serve_sent = False
        self.planned_leg = None
        self.margin = 12                 # control steps between the view and the first row of a stroke
        self.cur_point = None
        self.goto_target = None
        self._design_serve()
        nr = np.array([0.0, 0.9, 0.4]); nr /= np.linalg.norm(nr)
        qa, err = self.ST.ik(np.array([0.0, -0.98, 0.24]), nr, RECV_BASE)
        self.q_recv = np.r_[RECV_BASE, qa]
        log("recv pose err", err)
        log("init", round(time.time() - t0, 2))

    # ------------------------------------------------------------------ the serve
    def _solve_shot(self, bq, bv, s, X, Y, x0, kind="serve", iters=12, tol=0.005):
        x = np.array(x0, float)
        ev = self.D.serve_eval if kind == "serve" else self.D.return_eval
        key = "b2" if kind == "serve" else "b1"

        def F(x):
            n = normal_from_angles(*x)
            r = ev(bq, bv, n, s * n)
            if r is None or key not in r:
                return None, r
            return np.array([r[key][0] - X, r[key][1] - Y]), r
        for _ in range(iters):
            f, r = F(x)
            if f is None:
                return None
            if np.max(np.abs(f)) < tol:
                return x, r
            J = np.zeros((2, 2))
            for k in range(2):
                dx = np.zeros(2); dx[k] = 4e-3
                f2, _ = F(x + dx)
                if f2 is None:
                    return None
                J[:, k] = (f2 - f) / 4e-3
            try:
                step = np.linalg.solve(J, f)
            except np.linalg.LinAlgError:
                return None
            x = x - np.clip(step, -0.15, 0.15)
        return None

    def _design_serve(self):
        bm = self.D.bm
        vz = ttlib.vz_for_height(bm, TOSS_H)
        P, V, _ = bm.rollout(np.r_[TOSS_POS, 1, 0, 0, 0], np.r_[0, 0, vz, 0, 0, 0], 1500)
        i = int(np.flatnonzero((V[:, 2] < 0) & (P[:, 2] <= SERVE_Z))[0])
        m = int(np.ceil((i + 1) / 10.0))
        i = m * 10 - 1
        bq = np.r_[P[i - 10], 1, 0, 0, 0]
        bv = np.r_[V[i - 10], 0, 0, 0]
        res = self._solve_shot(bq, bv, SERVE_SPEED, *SERVE_TARGET, SERVE_ANGLES)
        if res is None:
            n = normal_from_angles(*SERVE_ANGLES)
            bc = P[i] - 0.0275 * n
        else:
            x, r = res
            n = normal_from_angles(*x)
            bc = r["blade_c"]
            log("serve design", np.round(x, 3), "b1", np.round(r["b1"], 2), "b2", np.round(r["b2"], 2),
                "apex", np.round(r["apex2"], 2), "net_z", r["net_z"])
        qa, err = self.ST.ik(bc - 0.22 * n, n, SERVE_BASE)
        self.serve = {"m": m, "n": n, "bc": bc, "vz": vz, "q_pre": np.r_[SERVE_BASE, qa]}

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def robot(st):
        return {"q": st["q"], "qd": st["qd"], "q_target": st["q_target"], "servo": st.get("servo")}

    def target_still(self, st, k):
        return k >= self.busy_until and max(abs(x) for x in st.get("qd_target", [0])) < 1e-6

    def at_rest(self, st, k):
        return (k >= self.busy_until and max(abs(x) for x in st.get("qd_target", [0])) < 1e-6
                and max(abs(x) for x in st["qd"]) < 0.05)

    def goto(self, st, k, q_to):
        rows = goto_rows(st["q_target"], q_to)
        k0 = k + 3
        self.busy_until = k0 + len(rows)
        self.goto_target = np.asarray(rows[-1], float).copy()
        return {"type": "traj", "k0": int(k0), "q": rows.tolist()}

    # ------------------------------------------------------------------ the return
    def plan_return(self, st, tr, k, t_start, k0_min=None):
        leg_kind = tr["leg"].get("kind")
        bm = self.D.bm
        bq = np.asarray(tr["qpos"][0:7], float)
        bv = np.asarray(tr["qvel"][0:6], float)
        P, V, ev = bm.rollout(bq, bv, 1300)
        Q, QV = bm.Q.copy(), bm.QV.copy()
        own = [e for e in ev if e[1] == "table" and e[2][1] < 0]
        if not own:
            log("no own bounce predicted")
            return None
        ib = own[0][0]
        iend = own[1][0] if len(own) > 1 else len(P) - 1
        k0_min = max(k + self.margin, k0_min or 0)
        cands = []
        for kc in range(k + 1, k + 130):
            i = (kc - k) * 10 - 1
            if i <= ib + 25 or i >= iend - 20 or i >= len(P):
                continue
            if kc - k0_min < 22:
                continue
            p = P[i]
            if p[2] < 0.10 or p[1] < -1.75 or p[1] > -0.62:
                continue
            cands.append((kc, i))
        if not cands:
            log("no contact candidates")
            return None
        seg = P[ib:iend]
        ia = ib + int(np.argmax(seg[:, 2]))
        # prefer near the apex, a little after it
        if leg_kind == "serve":                         # short services: as late as the height allows
            late = [c for c in cands if c[1] > ia and P[c[1], 2] >= 0.15]
            target_i = late[-1][1] if late else ia
            cands.sort(key=lambda c: abs(c[1] - target_i))
        else:
            cands.sort(key=lambda c: abs(c[1] - (ia + 40)))
        opp_x = float(tr.get("opponent_x", 0.0))
        tried = 0
        why = {}
        for kc, i in cands[:6]:
            p_ball = P[i]
            if abs(opp_x) > 0.12:
                X = -0.5 * np.sign(opp_x)
            elif abs(p_ball[0]) > 0.12:
                X = 0.5 * np.sign(p_ball[0])            # down the line: the least blade rotation
            else:
                X = 0.5
            for X_t in (X, -X):
                vys = (1.6, 1.9, 2.2, 2.5, 2.8) if leg_kind == "serve" else (2.6, 3.0, 3.4, 3.8)
                opts = []
                for vy in vys:
                    Y = float(np.clip(0.75 + 0.25 * (vy - 2.4), 0.45, 1.0)) if leg_kind != "serve" else \
                        float(np.clip(0.45 + 0.2 * (vy - 1.6), 0.4, 0.8))
                    vo = self.D.vout_for_landing(p_ball, vy, X_t, Y)
                    if vo is None:
                        continue
                    nz = self.D.net_height(p_ball, vo)
                    if nz is None or nz < 0.2:
                        continue
                    dv = vo - V[i]
                    n0 = dv / np.linalg.norm(dv)
                    s0 = float((vo @ n0 + 0.8 * (V[i] @ n0)) / 1.8)
                    pitch0 = float(np.arcsin(np.clip(n0[2], -1, 1)))
                    low = p_ball[2] < 0.26 and p_ball[1] > -1.3
                    score = abs(nz - 0.30) + 3.0 * max(0.0, s0 - S_SOFT[leg_kind == "serve"])
                    if low:
                        score += 2.0 * max(0.0, pitch0 - 0.3)
                    opts.append((score, vy, Y, vo))
                opts.sort(key=lambda o: o[0])
                for _, vy, Y, vo in opts[:2]:
                    if time.time() - t_start > 0.1 * (self.margin - 2) - 0.25:
                        log("out of time")
                        return None
                    bq_c, bv_c = Q[i - 10], QV[i - 10]
                    v_in = V[i]
                    tried += 1
                    dv = vo - v_in
                    n0 = dv / np.linalg.norm(dv)
                    s = float((vo @ n0 + 0.8 * (v_in @ n0)) / 1.8)
                    if not (0.05 < s < 2.2):
                        why["s"] = why.get("s", 0) + 1
                        continue
                    x0 = (float(np.arctan2(n0[0], n0[1])), float(np.arcsin(np.clip(n0[2], -1, 1))))
                    res = self._solve_shot(bq_c, bv_c, s, X_t, Y, x0, kind="return", iters=5, tol=0.03)
                    if res is None:
                        why["solve"] = why.get("solve", 0) + 1
                        continue
                    x, r = res
                    if r["net_z"] is None or r["net_z"] < 0.195 or r["net"]:
                        why["net"] = why.get("net", 0) + 1
                        continue
                    n = normal_from_angles(*x)
                    bc = r["blade_c"]
                    base = np.clip(np.array([bc[0], bc[1] - 0.48]), BASE_LO + [0, 0.02], BASE_HI - [0, 0.02])
                    k0 = max(k0_min, kc - 140)
                    rows, info = self.ST.plan(self.robot(st), k, k0, kc - k0, bc, n, s * n, base, iters=3,
                                              n_arm=NC_MAX, backswing=True)
                    ok_act = None
                    if rows is not None and not info.get("limits") and info.get("table", 1.0) >= 0.008 \
                            and info["pos_err"] < 0.05:
                        pa, na, va = info["contact"]
                        ra = self.D.actual_eval(bq_c, bv_c, pa, na, va)
                        if ra is not None and not ra["net"] and ra["net_z"] is not None and ra["net_z"] > 0.185 \
                                and abs(ra["b1"][0]) < 0.72 and 0.1 < ra["b1"][1] < 1.30:
                            ok_act = ra
                    if ok_act is None:
                        info.pop("contact", None)
                        log("plan reject", kc, "nc", kc - k0, "ball", np.round(p_ball, 2), "s", round(s, 2), "base", np.round(base, 2), info, self.ST.dbg, "n", np.round(n, 2))
                        continue
                    info.pop("contact", None)
                    log("return plan", "kc", kc, "ball", np.round(p_ball, 2), "X", X_t, "s", s, "info",
                        {a: (round(b, 3) if isinstance(b, float) else b) for a, b in info.items()},
                        "land", np.round(r["b1"], 2), "net_z", round(r["net_z"], 3), "actual land", np.round(ok_act["b1"], 2),
                        round(ok_act["net_z"], 3), "t", round(time.time() - t_start, 2))
                    self.last_pred = {"kc": kc, "v_out": r["v_out"], "blade_c": bc, "n": n, "vp": s * n,
                                      "ball_c": p_ball}
                    return k0, rows
        log("no return found", tried, why, "cands", [c[0] - k for c in cands[:6]], "apex", np.round(P[ia], 2))
        return None

    # ------------------------------------------------------------------ the loop
    def act(self, view):
        t_start = time.time()
        st = view["state"]
        if st["phase"] == "unit_over":
            self.busy_until = -1                       # the point's end clears the command: the arm holds
            self.serve_rows = None
            self.serve_sent = False
            self.planned_leg = None
            return {"type": "ready"}
        if st["phase"] != "playing":
            return None
        tr = view["truth"]
        k = int(st["step"])
        leg = tr["leg"]
        if leg["kind"] == "our_serve":
            return self.act_serve(st, tr, leg, k)
        leg_id = (leg.get("point"), leg.get("launch"), leg.get("kind"))
        if leg.get("state") == "incoming" and self.planned_leg != leg_id:
            if k <= int(leg.get("launch", 0)) + 1:
                q_want = self.q_recv if leg.get("kind") == "serve" else Q_READY
                if self.target_still(st, k) and np.max(np.abs(np.asarray(st["q_target"]) - q_want)) > 1e-4:
                    return self.goto(st, k, q_want)
                return None
            if not self.at_rest(st, k) and self.goto_target is not None and k < self.busy_until \
                    and np.max(np.abs(np.asarray(st["qd_target"]))) > 0:
                # a goto is under way: plan from where it ends (at rest on its target)
                g = self.goto_target
                st_i = dict(st, q=g.tolist(), qd=[0.0] * 9, q_target=g.tolist(), servo=None)
                log("plan start (after goto)", k, "launch", leg.get("launch"), "busy", self.busy_until)
                self.planned_leg = leg_id
                try:
                    res = self.plan_return(st_i, tr, k, t_start, k0_min=self.busy_until + 1)
                except Exception as e:  # noqa: BLE001
                    log("plan_return error", repr(e))
                    res = None
                if res is None:
                    return None
                k0, rows = res
                self.busy_until = k0 + len(rows)
                self.goto_target = np.asarray(rows[-1], float).copy()
                return {"type": "traj", "k0": int(k0), "q": rows.tolist()}
            if not self.at_rest(st, k):
                if k % 10 == 0:
                    log("waiting for rest", k, "launch", leg.get("launch"), "busy", self.busy_until,
                        "qd", round(max(abs(x) for x in st["qd"]), 3), "qdt", round(max(abs(x) for x in st["qd_target"]), 4))
                return None
            log("plan start", k, "launch", leg.get("launch"))
            self.planned_leg = leg_id
            try:
                res = self.plan_return(st, tr, k, t_start)
            except Exception as e:  # noqa: BLE001
                log("plan_return error", repr(e))
                res = None
            if res is None:
                return None
            k0, rows = res
            if int(view["state"]["step"]) >= k0:
                return None
            self.busy_until = k0 + len(rows)
            self.goto_target = np.asarray(rows[-1], float).copy()
            return {"type": "traj", "k0": int(k0), "q": rows.tolist()}
        if self.at_rest(st, k) and leg.get("state") != "incoming" and \
                np.max(np.abs(np.asarray(st["q_target"]) - Q_READY)) > 1e-4:
            return self.goto(st, k, Q_READY)
        return None

    def act_serve(self, st, tr, leg, k):
        sv = self.serve
        if leg["state"] == "waiting":
            if self.serve_rows is None:
                if not self.at_rest(st, k):
                    return None
                if np.max(np.abs(np.asarray(st["q_target"]) - sv["q_pre"])) > 1e-4:
                    return self.goto(st, k, sv["q_pre"])
                n = sv["n"]
                rows, info = self.ST.plan(self.robot(st), k, k + 5, SERVE_NC, sv["bc"], n, SERVE_SPEED * n,
                                          SERVE_BASE, iters=4, clamp=False)
                log("serve plan", info)
                self.serve_rows = rows
                return None
            if k >= int(leg["open"]):
                return {"type": "toss", "pos": TOSS_POS.tolist(), "height": TOSS_H}
            return None
        if leg["state"] in ("rest", "toss") and not self.serve_sent and self.serve_rows is not None:
            toss = leg.get("toss") or {}
            kt = int(toss.get("k", k))
            if abs(float(toss.get("vz", sv["vz"])) - sv["vz"]) > 1e-4:
                log("toss vz differs", toss.get("vz"), sv["vz"])
            kc = kt + 10 + sv["m"]
            k0 = kc - SERVE_NC
            self.serve_sent = True
            if k0 <= k:
                log("serve too late", k0, k)
                return None
            self.busy_until = k0 + len(self.serve_rows)
            self.goto_target = np.asarray(self.serve_rows[-1], float).copy()
            return {"type": "traj", "k0": int(k0), "q": self.serve_rows.tolist()}
        return None


def make_policy(config):
    return Policy(config)
