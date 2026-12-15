"""Badminton player for seat A (privileged: reads the true shuttle state).

Plays through the twin's high-level interface: `act` (racket state at contact), `toss`, `move`.
Own flight model (point mass with quadratic drag, 1 ms steps as documented), own shot solver, and a model of the
opponent's reach (base speed, stance, reaction) used to choose shots that leave it the least time.
"""
from __future__ import annotations

import math
import time

import numpy as np

G = 9.81
K = 9.81 / 6.8 ** 2
PDT = 0.001
STEP = 0.01
NET = 1.524
CX, CY = 1.036, 2.68
SHORT = 0.792
POST = 1.22
GAIN, EIN = 4.0, 0.15
LEAD = 2
BASE_V, BASE_A, BASE_J = 2.0, 15.0, 375.0
BASE_LO = np.array([-1.5, -3.53])
BASE_HI = np.array([1.5, -0.5])
SERVE_MAX_Z = 1.15

# shot table: planar flights (horizontal distance h, height change dz) sampled every 10 ms
TH_DEG = np.arange(-30.0, 80.01, 1.5)
SPEEDS = np.arange(1.0, 12.01, 0.1)
NT = 320


def build_table():
    th = np.radians(TH_DEG)[:, None]
    sp = SPEEDS[None, :]
    vh = (np.cos(th) * sp).ravel()
    vz = (np.sin(th) * sp).ravel()
    h = np.zeros_like(vh)
    z = np.zeros_like(vh)
    H = np.empty((NT, vh.size), np.float32)
    Z = np.empty((NT, vh.size), np.float32)
    H[0] = 0.0
    Z[0] = 0.0
    for i in range(1, NT):
        for _ in range(10):
            c = K * np.sqrt(vh * vh + vz * vz) * PDT
            vh = vh - c * vh
            vz = vz - G * PDT - c * vz
            h = h + vh * PDT
            z = z + vz * PDT
        H[i] = h
        Z[i] = z
    shp = (len(TH_DEG), len(SPEEDS), NT)
    return H.T.reshape(shp), Z.T.reshape(shp)


def sh_step(p, v):
    vx, vy, vz = v
    c = K * math.sqrt(vx * vx + vy * vy + vz * vz) * PDT
    vx -= c * vx
    vy -= c * vy
    vz -= G * PDT + c * vz
    return (p[0] + vx * PDT, p[1] + vy * PDT, p[2] + vz * PDT), (vx, vy, vz)


def flight_steps(p, v, n_max=500):
    """Positions/velocities at control-step boundaries (after 1..n steps); stops at the floor or the net."""
    p = tuple(float(x) for x in p)
    v = tuple(float(x) for x in v)
    P, V = [], []
    end = None
    for _ in range(n_max):
        for _ in range(10):
            p1, v1 = sh_step(p, v)
            if (p[1] > 0) != (p1[1] > 0) and p[1] != p1[1]:
                f = p[1] / (p[1] - p1[1])
                zc = p[2] + f * (p1[2] - p[2])
                xc = p[0] + f * (p1[0] - p[0])
                if zc < NET and abs(xc) <= POST:
                    end = "net"
                    break
            p, v = p1, v1
            if p[2] <= 0.0:
                end = "floor"
                break
        if end:
            break
        P.append(p)
        V.append(v)
    return np.array(P).reshape(-1, 3), np.array(V).reshape(-1, 3), end, p


def drop_after(n_steps):
    """How far a shuttle released from rest falls in n control steps."""
    p, v = (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
    for _ in range(n_steps * 10):
        p, v = sh_step(p, v)
    return -p[2], -v[2]


def stance_r(z):
    return max(0.30, 0.95 - 0.35 * abs(float(z) - 1.333))


def stance(p):
    r = stance_r(p[2])
    return np.clip(np.asarray(p[:2], float) - 0.62 * r, BASE_LO, BASE_HI)


def base_time(dist):
    a, vm = 0.85 * BASE_A, 0.98 * BASE_V
    t = 2 * math.sqrt(dist / a) if dist < vm * vm / a else dist / vm + vm / a
    return t + BASE_A / BASE_J


def base_time_v(dist):
    a, vm = 0.85 * BASE_A, 0.98 * BASE_V
    dist = np.asarray(dist, float)
    t = np.where(dist < vm * vm / a, 2 * np.sqrt(np.maximum(dist, 0) / a), dist / vm + vm / a)
    return t + BASE_A / BASE_J


def head_cap(t_swing):
    return float(np.clip(2.2 * t_swing - 0.2, 0.6, 2.4))


def in_court_opp(x, y, m=0.0):
    return (np.abs(x) <= CX - m) & (y > m) & (y <= CY - m)


class Shots:
    def __init__(self):
        self.H, self.Z = build_table()
        self.cache = {}
        for zc in range(30, 291):                      # contact heights 0.30-2.90 m: the landing tables
            z0 = zc / 100.0
            self.mono(z0, self.land_table(z0)[0])

    def land_table(self, z0):
        key = round(float(z0), 2)
        if key in self.cache:
            return self.cache[key]
        Z = self.Z
        below = Z < -key
        idx = np.argmax(below, axis=2)                     # first sample below the floor (0: never)
        ok = below.any(axis=2) & (idx > 0)
        i1 = np.maximum(idx, 1)
        i0 = i1 - 1
        z0s = np.take_along_axis(Z, i0[..., None], 2)[..., 0] + key
        z1s = np.take_along_axis(Z, i1[..., None], 2)[..., 0] + key
        f = z0s / np.maximum(z0s - z1s, 1e-9)
        h0 = np.take_along_axis(self.H, i0[..., None], 2)[..., 0]
        h1 = np.take_along_axis(self.H, i1[..., None], 2)[..., 0]
        R = np.where(ok, h0 + f * (h1 - h0), np.nan)
        T = np.where(ok, (i0 + f) * STEP, np.nan)
        self.cache[key] = (R.astype(np.float32), T.astype(np.float32))
        return self.cache[key]

    def solve_many(self, p, targets, prefilter=None):
        """Shots from p landing at each target (x, y), every launch angle: flat arrays over the (target, angle) pairs
        that exist: target index, speed, v_out (3), net clearance, landing time, and flight samples (n, NT, 3)."""
        p = np.asarray(p, float)
        tg = np.asarray(targets, float).reshape(-1, 2)
        d = tg - p[None, :2]
        D = np.hypot(d[:, 0], d[:, 1])
        hd = d / np.maximum(D, 1e-9)[:, None]
        R, T = self.land_table(p[2])
        Rm = self.mono(p[2], R)
        ns = R.shape[1]
        # k: first speed index with range >= D (monotone envelope)
        k = (Rm[None, :, :] < D[:, None, None]).sum(axis=2)          # (nt, nth)
        ok = (k > 0) & (k < ns)
        kk = np.clip(k, 1, ns - 1)
        ia = np.broadcast_to(np.arange(R.shape[0])[None, :], k.shape)
        r0 = R[ia, kk - 1]
        r1 = R[ia, kk]
        ok &= np.isfinite(r0) & np.isfinite(r1) & (r1 > r0)
        ti, ai = np.nonzero(ok)
        if len(ti) == 0:
            return None
        kk = kk[ti, ai]
        r0, r1 = r0[ti, ai], r1[ti, ai]
        f = (D[ti] - r0) / (r1 - r0)
        sp = SPEEDS[kk - 1] + f * (SPEEDS[kk] - SPEEDS[kk - 1])
        th = np.radians(TH_DEG[ai])
        h = hd[ti]
        v_out = np.stack([np.cos(th) * sp * h[:, 0], np.cos(th) * sp * h[:, 1], np.sin(th) * sp], 1)
        if prefilter is not None:
            keep = prefilter(v_out, sp)
            if not keep.any():
                return None
            ti, ai, kk, f, sp, th, h, v_out = ti[keep], ai[keep], kk[keep], f[keep], sp[keep], th[keep], h[keep], v_out[keep]
        tl = T[ai, kk - 1] * (1 - f) + T[ai, kk] * f
        ne = min(NT, int(np.nanmax(tl) / STEP) + 3)
        fc = f[:, None].astype(np.float32)
        Hs = self.H[ai, kk - 1, :ne] * (1 - fc) + self.H[ai, kk, :ne] * fc
        Zs = self.Z[ai, kk - 1, :ne] * (1 - fc) + self.Z[ai, kk, :ne] * fc
        s_net = np.where(h[:, 1] > 1e-9, -p[1] / np.maximum(h[:, 1], 1e-9), np.inf)
        cr = (Hs[:, :-1] < s_net[:, None]) & (Hs[:, 1:] >= s_net[:, None])
        has = cr.any(axis=1)
        i = np.argmax(cr, axis=1)
        rows = np.arange(len(ti))
        h0, h1 = Hs[rows, i], Hs[rows, i + 1]
        w = (s_net - h0) / np.maximum(h1 - h0, 1e-9)
        zn = p[2] + Zs[rows, i] + w * (Zs[rows, i + 1] - Zs[rows, i])
        clear = np.where(has, zn - NET, -9.0)
        return dict(ti=ti, theta=TH_DEG[ai], speed=sp, v_out=v_out, clear=clear, t_land=tl, Hs=Hs, Zs=Zs, hd=h,
                    p=p)

    def flights(self, sol, sel):
        p = sol["p"]
        Hs, Zs, h = sol["Hs"][sel], sol["Zs"][sel], sol["hd"][sel]
        P = np.empty((len(Hs), Hs.shape[1], 3), np.float32)
        P[..., 0] = p[0] + Hs * h[:, 0:1]
        P[..., 1] = p[1] + Hs * h[:, 1:2]
        P[..., 2] = p[2] + Zs
        return P

    def robust(self, sol, sel, targets, serve_court=None, slow=0.12, fast=0.06, min_clear=0.03, m=0.04):
        """Which of the shots sel still clear the net (slow) and land in the court (slow and fast) when the launch
        speed is off by ds (the delivered head speed and the scatter)."""
        p = sol["p"]
        R, T = self.land_table(p[2])
        th_i = np.searchsorted(TH_DEG, sol["theta"][sel] - 1e-6)
        sp = sol["speed"][sel]
        hd = sol["hd"][sel]
        ok = np.ones(len(sel), bool)
        for fac in (1.0 - slow, 1.0 + fast):
            s2 = sp * fac
            fi = (s2 - SPEEDS[0]) / (SPEEDS[1] - SPEEDS[0])
            k0 = np.clip(np.floor(fi).astype(int), 0, len(SPEEDS) - 2)
            w = fi - k0
            r = R[th_i, k0] * (1 - w) + R[th_i, k0 + 1] * w
            ok &= np.isfinite(r)
            r = np.where(np.isfinite(r), r, 0.0)
            lx = p[0] + r * hd[:, 0]
            ly = p[1] + r * hd[:, 1]
            if serve_court is None:
                ok &= (np.abs(lx) <= CX - m) & (ly > 0.05) & (ly <= CY - m)
            else:
                x0, x1, y0, y1 = serve_court
                ok &= (lx >= x0 + m) & (lx <= x1 - m) & (ly >= y0 + m) & (ly <= y1 - m)
            if fac < 1.0:
                # net clearance of the slow shot
                ww_ = w[:, None].astype(np.float32)
                Hs = self.H[th_i, k0, :150] * (1 - ww_) + self.H[th_i, k0 + 1, :150] * ww_
                Zs = self.Z[th_i, k0, :150] * (1 - ww_) + self.Z[th_i, k0 + 1, :150] * ww_
                s_net = np.where(hd[:, 1] > 1e-9, -p[1] / np.maximum(hd[:, 1], 1e-9), np.inf)
                cr = (Hs[:, :-1] < s_net[:, None]) & (Hs[:, 1:] >= s_net[:, None])
                has = cr.any(axis=1)
                i = np.argmax(cr, axis=1)
                rows = np.arange(len(sel))
                h0, h1 = Hs[rows, i], Hs[rows, i + 1]
                ww = (s_net - h0) / np.maximum(h1 - h0, 1e-9)
                zn = p[2] + Zs[rows, i] + ww * (Zs[rows, i + 1] - Zs[rows, i])
                ok &= has & (zn - NET >= min_clear)
        return ok

    def mono(self, z0, R):
        key = ("m", round(float(z0), 2))
        if key not in self.cache:
            self.cache[key] = np.fmax.accumulate(np.where(np.isfinite(R), R, -1.0), axis=1)
        return self.cache[key]


# ----------------------------------------------------------------------------------------- opponent model
OPP_ZMIN, OPP_ZMAX = 0.65, 2.2
OPP_MARGIN = 0.12
OPP_REACT = 0.05


def opp_slack(P, opp_xy, t_land, t0=0.0, dt_s=STEP):
    """For flights P (n, NT, 3) sampled every 10 ms from the contact, the opponent's best slack (s): the time it has to
    spare at its most comfortable reachable contact (negative: unreachable by its own rule). opp_xy: its base (world)."""
    n, nt = P.shape[0], P.shape[1]
    t = t0 + np.arange(nt) * dt_s
    qx, qy, z = -P[..., 0], -P[..., 1], P[..., 2]
    tt = np.broadcast_to(t[None, :], qx.shape)
    alive = tt <= (t0 + t_land)[:, None]
    valid = alive & (z >= OPP_ZMIN) & (z <= OPP_ZMAX) & (qy >= -(CY + 0.7)) & (qy < -0.35) & (np.abs(qx) <= CX + 0.9)
    r = np.maximum(0.30, 0.95 - 0.35 * np.abs(z - 1.333))
    sx = np.clip(qx - 0.62 * r, -1.5, 1.5)
    sy = np.clip(qy - 0.62 * r, -3.53, -0.5)
    bx, by = -opp_xy[0], -opp_xy[1]
    dist = np.hypot(sx - bx, sy - by)
    dt = tt - OPP_REACT
    slack = dt - OPP_MARGIN - base_time_v(dist)
    slack = np.where(valid & (dt >= 0.22), slack, -9.0)
    best = slack.max(axis=1)
    # the swing time it would get at its reachable contacts (latest reachable)
    reach = slack >= 0
    has = reach.any(axis=1)
    last = np.where(has, nt - 1 - np.argmax(reach[:, ::-1], axis=1), 0)
    t_swing = np.where(has, t[last] - OPP_REACT, 0.0)
    return best, t_swing


RALLY_TARGETS = [(tx, ty) for tx in (-0.8, -0.45, 0.0, 0.45, 0.8) for ty in (0.45, 0.8, 1.2, 1.7, 2.2, 2.45)]


def aim_ahead(pos, nrm, vel, v_in, lead_s=0.0035):
    """The racket's commanded head centre: a little beyond the shuttle along the face normal, so that the face meets
    the shuttle a few ms before the commanded instant, while the head is still accelerating, and not after it,
    when the follow-through brakes the head hard (a contact a few ms late loses 5-15 % of the shot's speed)."""
    pos = np.asarray(pos, float)
    n = np.asarray(nrm, float)
    n = n / np.linalg.norm(n)
    u = float(np.asarray(vel, float) @ n)
    vin_n = 0.0 if v_in is None else max(0.0, -float(np.asarray(v_in, float) @ n))
    d = float(np.clip(lead_s * (u + vin_n), 0.006, 0.02))
    out = pos + d * n
    out[1] = min(out[1], -0.3)
    return out


# ----------------------------------------------------------------------------------------- the policy
def make_policy(config):
    return Policy(config)


class Policy:
    def __init__(self, config):
        spec = (config or {}).get("spec") or {}
        global K
        K = float((spec.get("shuttle") or {}).get("K_per_m", K))
        self.lead = int((spec.get("act") or {}).get("lead_steps", LEAD))
        self.shots = Shots()
        self.rng = np.random.default_rng(12345)
        self.flight_key = None
        self.plan = None
        self.srv = None
        self.moved_key = None
        self.log = []
        self.wait_xy = np.array([0.0, -1.35])

    # ------------------------------------------------------------------ helpers
    def act(self, view):
        st = view.get("state") or {}
        if len(self.log) > 200:
            del self.log[:100]
        if st.get("phase") == "unit_over":
            self.plan = None
            self.srv = None
            return {"type": "ready"}
        if st.get("phase") != "playing":
            return None
        tr = view.get("truth") or {}
        if st.get("pending_commands"):
            return None
        try:
            return self._act(st, tr)
        except Exception as exc:  # noqa: BLE001 -- never crash the match
            self.log.append(("error", repr(exc)))
            return None

    def _act(self, st, tr):
        k = int(st.get("step", tr.get("k", 0)))
        rally = tr.get("rally") or {}
        rstate = rally.get("state")
        if st.get("you_serve") and rstate in ("ready", "to_serve", "tossed"):
            return self.serve(st, tr, k)
        if rstate == "live" and rally.get("expect") == "A" and tr.get("shuttle_live"):
            return self.receive(st, tr, k)
        if rstate == "live" and rally.get("expect") == "B":
            key = (rally.get("point"), rally.get("played_k"))
            if self.moved_key != key and k - int(rally.get("played_k") or k) >= 3:
                self.moved_key = key
                return {"type": "move", "base": [round(float(x), 3) for x in self.wait_xy]}
        return None

    # ------------------------------------------------------------------ rally
    def receive(self, st, tr, k):
        rally = tr["rally"]
        fkey = (rally.get("point"), rally.get("played_k"))
        if self.flight_key != fkey:
            self.flight_key = fkey
            self.plan = None
        plan = self.plan
        if plan is not None:
            return self.check_plan(st, tr, k)
        P, V, end, pend = flight_steps(tr["shuttle_pos"], tr["shuttle_vel"])
        # lands out of our court: let it go
        if end == "floor" and (abs(pend[0]) > CX + 0.06 or pend[1] < -CY - 0.06):
            self.plan = {"skip": True}
            return None
        if end == "floor" and pend[1] > 0:
            self.plan = {"skip": True}
            return None
        self.fl = dict(P=P, V=V, k=k, failed=[])
        c = self.choose(P, V, k, np.asarray(tr["qpos"][:2], float), np.asarray(tr["opponent_xy"], float))
        if c is None:
            self.plan = {"skip": True}
            return None
        self.plan = c
        self.log.append(("shot", k, c["k_c"], [round(float(x), 3) for x in c["pos"]], c["info"]))
        return self.send_plan(c, k)

    def send_plan(self, c, k):
        k_e = k + self.lead
        T = round((c["k_c"] - k_e) * STEP, 3)
        if T <= 0.02:
            return None
        c["sent_k"] = k
        c["checked"] = False
        pos = aim_ahead(c["pos"], c["normal"], c["vel"], c.get("v_in"))
        cmd = {"type": "act", "t": T, "pos": [round(float(x), 4) for x in pos],
               "normal": [round(float(x), 5) for x in c["normal"]],
               "vel": [round(float(x), 4) for x in c["vel"]]}
        if c.get("base") is not None:
            cmd["base"] = [round(float(x), 4) for x in c["base"]]
        return cmd

    def check_plan(self, st, tr, k):
        plan = self.plan
        if plan.get("skip") or plan.get("checked"):
            return None
        cmd = st.get("command")
        if not isinstance(cmd, dict) or not isinstance(cmd.get("contact_in_s"), (int, float)):
            return None
        plan["checked"] = True
        k_true = k + int(round(cmd["contact_in_s"] / STEP))
        plan["k_true"] = k_true
        perr = cmd.get("pos_error_rehearsed_m")
        vr = cmd.get("vel_rehearsed")
        plan["notes"] = cmd.get("stroke")
        plan["perr"] = perr
        plan["vr"] = vr
        if k_true != plan["k_c"] and plan["k_c"] - k - self.lead > 3:
            return self.send_plan(plan, k)
        notes = str(cmd.get("stroke") or "")
        bad = (isinstance(perr, (int, float)) and perr > 0.035) or "self-collision" in notes or "reflex" in notes \
            or "pose not delivered" in notes
        if isinstance(vr, list) and len(vr) == 3 and "head speed limited" not in notes:
            dv = float(np.linalg.norm(np.asarray(vr, float) - np.asarray(plan["vel"], float)))
            bad = bad or dv > max(0.3, 0.3 * float(np.linalg.norm(plan["vel"])))
        if bad and plan.get("replans", 0) < 3 and getattr(self, "fl", None) is not None:
            # the arm cannot deliver this contact: another contact on the same flight (away from the failed ones)
            fl = self.fl
            fl["failed"].append(np.asarray(plan["pos"], float))
            off = k - fl["k"]
            P, V = fl["P"][off:], fl["V"][off:]
            c = self.choose(P, V, k, np.asarray(tr["qpos"][:2], float), np.asarray(tr["opponent_xy"], float),
                            failed=fl["failed"], min_dt=0.25, nx_lim=0.12)
            if c is not None:
                c["replans"] = plan.get("replans", 0) + 1
                self.plan = c
                self.log.append(("replan", k, c["k_c"], [round(float(x), 3) for x in c["pos"]], perr, notes[:60]))
                return self.send_plan(c, k)
            return None
        nrm = np.asarray(plan["normal"], float)
        left = plan["k_c"] - k
        if bad:
            return None                        # no other contact found: keep this stroke
        lim = 1.0
        if "head speed limited" in notes:
            try:
                lim = float(notes.split("(x", 1)[1].split(")", 1)[0])
            except (IndexError, ValueError):
                lim = 0.5
        if lim < 0.93 and isinstance(vr, list) and plan.get("replans", 0) < 3 and left > 30:
            # the arm cannot swing that fast here: a shot that needs less head speed (same flight)
            fl = self.fl
            off = k - fl["k"]
            u_del = float(np.asarray(vr, float) @ nrm)
            c = self.choose(fl["P"][off:], fl["V"][off:], k, np.asarray(tr["qpos"][:2], float),
                            np.asarray(tr["opponent_xy"], float), failed=fl["failed"], min_dt=0.25,
                            cap_max=max(0.5, 0.9 * u_del))
            if c is not None:
                c["replans"] = plan.get("replans", 0) + 1
                self.plan = c
                self.log.append(("slower", k, c["k_c"], round(u_del, 3), round(float(c["info"]["u"]), 3)))
                return self.send_plan(c, k)
            return None
        if isinstance(vr, list) and len(vr) == 3 and plan.get("rerolls", 0) < 2 and left > 50 and lim >= 1.0 \
                and (perr is None or perr < 0.03):
            # the execution scatter is drawn anew for every act and the rehearsal shows this draw: if the head speed
            # is off by more than 4 %, send the same stroke again (a fresh draw)
            u_req = float(np.asarray(plan["vel"]) @ nrm)
            u_del = float(np.asarray(vr, float) @ nrm)
            if u_req > 0.2 and abs(u_del - u_req) > 0.04 * u_req:
                plan["rerolls"] = plan.get("rerolls", 0) + 1
                self.log.append(("reroll", k, round(u_req, 3), round(u_del, 3)))
                return self.send_plan(plan, k)
        return None

    def choose(self, P, V, k, base, opp, failed=(), min_dt=0.3, cap_max=None, nx_lim=0.3):
        """P[i]: shuttle at step k+1+i. Pick a contact step and a shot."""
        k_e = k + self.lead
        best = None
        n = len(P)
        cand = []
        for i in range(0, n, 3):
            p = P[i]
            kc = k + 1 + i
            dt = (kc - k_e) * STEP
            if dt < min_dt or not (0.75 <= p[2] <= 1.9) or p[1] > -0.3 or p[1] < -CY - 0.6 or abs(p[0]) > CX + 0.8:
                continue
            if any(float(np.linalg.norm(p - q)) < 0.2 for q in failed):
                continue
            st_ = stance(p)
            bt = base_time(float(np.hypot(*(st_ - base))))
            if bt > dt - 0.1:
                continue
            cand.append((i, kc, dt, bt))
        if not cand and not failed:
            # emergency: lower contacts and a tighter margin (the stroke controller gets the base as far as it can)
            for i in range(0, n, 2):
                p = P[i]
                kc = k + 1 + i
                dt = (kc - k_e) * STEP
                if dt < 0.25 or not (0.55 <= p[2] <= 2.0) or p[1] > -0.3 or p[1] < -CY - 0.6 or abs(p[0]) > CX + 0.8:
                    continue
                bt = base_time(float(np.hypot(*(stance(p) - base))))
                if bt > dt + 0.05:
                    continue
                cand.append((i, kc, dt, bt))
            if cand:
                self.log.append(("emergency", k, len(cand)))
        if not cand:
            return None
        for strict in (True, False):
            for i, kc, dt, bt in cand[:: max(1, int(math.ceil(len(cand) / 8)))]:
                p, v_in = P[i], V[i]
                cap = head_cap(dt) if cap_max is None else min(head_cap(dt), cap_max)
                r = self.best_shot(p, v_in, cap, opp, strict=strict, nx_lim=nx_lim)
                if r is None:
                    continue
                sc, shot = r
                tterm = 0.0 if dt >= 0.9 else -1.0 * (0.9 - dt)
                zterm = 0.0 if 0.85 <= p[2] <= 1.8 else -0.1
                total = sc + tterm + zterm
                if best is None or total > best[0]:
                    best = (total, i, kc, shot)
            if best is not None:
                break
        if best is None:
            return None
        _, i, kc, shot = best
        return dict(k_c=kc, pos=P[i], normal=shot["n"], vel=shot["vel"], target=shot["target"], info=shot, v_in=V[i])

    def eval_shots(self, p, v_in, cap, opp, targets, serve=False, min_clear=0.12, serve_court=None, strict=False,
                   nx_lim=0.3):
        v_in = np.asarray(v_in, float)

        def pre(v_out, spd):
            nrm = v_out / spd[:, None]
            u = (spd - EIN * np.maximum(0.0, -(nrm @ v_in))) / GAIN
            keep = u <= cap
            if strict:                          # strokes the arm delivers reliably: face up, a moderate head speed
                keep &= (nrm[:, 2] >= 0.8) & (u <= 1.45) & (np.abs(nrm[:, 0]) <= nx_lim)
            if serve:
                keep &= v_out[:, 2] > 0.3
            return keep

        sol = self.shots.solve_many(p, targets, pre)
        if sol is None:
            return None
        v_out, spd = sol["v_out"], sol["speed"]
        nrm = v_out / spd[:, None]
        vin_n = nrm @ np.asarray(v_in, float)
        u = np.maximum(0.05, (spd - EIN * np.maximum(0.0, -vin_n)) / GAIN)
        ok = (sol["clear"] >= min_clear) & (u <= cap)
        if serve:
            ok &= v_out[:, 2] > 0.3
        sel = np.nonzero(ok)[0]
        if len(sel) == 0:
            return None
        rob = self.shots.robust(sol, sel, targets, serve_court=serve_court)
        sel = sel[rob]
        if len(sel) == 0:
            return None
        P = self.shots.flights(sol, sel)
        slack, tsw = opp_slack(P[:, ::2], opp, sol["t_land"][sel], dt_s=2 * STEP)
        tg = np.asarray(targets, float)[sol["ti"][sel]]
        lm = np.minimum(np.minimum(CX - np.abs(tg[:, 0]), CY - tg[:, 1]), tg[:, 1])
        clear = sol["clear"][sel]
        sc = (-2.0 * np.maximum(slack, -0.5) + 0.6 * np.minimum(clear, 0.5) + 0.3 * np.minimum(cap - u[sel], 0.5)
              + 0.5 * np.minimum(lm, 0.3))
        j = int(np.argmax(sc))
        s = sel[j]
        return float(sc[j]), dict(n=nrm[s], vel=u[s] * nrm[s], target=tuple(tg[j]), theta=float(sol["theta"][s]),
                                  speed=float(spd[s]), clear=float(clear[j]), opp_slack=float(slack[j]), u=float(u[s]))

    def best_shot(self, p, v_in, cap, opp, strict=False, nx_lim=0.3):
        return self.eval_shots(p, v_in, cap, opp, RALLY_TARGETS, strict=strict, nx_lim=nx_lim)

    # ------------------------------------------------------------------ serve
    def serve(self, st, tr, k):
        rally = tr["rally"]
        point = rally.get("point")
        sv = st.get("serve") or {}
        phase = sv.get("phase")
        base = np.asarray(tr["qpos"][:2], float)
        if self.srv is None or self.srv["point"] != point:
            self.srv = {"point": point, "k_c": None, "tossed": False, "plan": None}
        srv = self.srv
        ready_k = int(rally.get("ready", k))
        if srv["k_c"] is None:
            if phase not in ("waiting", "open"):
                return None
            # contact: forehand point at 1.0 m, base held on its spot
            zc = 1.0
            off = 0.62 * stance_r(zc)
            pc = np.array([base[0] + off, base[1] + off, zc])
            n_fall = 42
            k_e = k + self.lead
            # views come 7 steps after an act, then every 5: the toss goes out at a view with exactly n_fall left
            j = 0
            while k + 7 + 5 * j < max(ready_k, k + 100 - self.lead - n_fall):
                j += 1
            kc = k + 7 + 5 * j + self.lead + n_fall
            drop, vf = drop_after(n_fall)
            v_in = np.array([0.0, 0.0, -vf])
            shot = self.serve_shot(pc, v_in, rally, tr)
            if shot is None:
                return None
            self.log.append(("serve", k, kc, shot))
            srv.update(k_c=kc, pc=pc, n_fall=n_fall, rel=[pc[0], pc[1], zc + drop], shot=shot, base=base.copy(),
                       aim=aim_ahead(pc, shot["n"], shot["vel"], v_in))
            return {"type": "act", "t": round((kc - k_e) * STEP, 3), "pos": [round(float(x), 4) for x in srv["aim"]],
                    "normal": [round(float(x), 5) for x in shot["n"]], "vel": [round(float(x), 4) for x in shot["vel"]],
                    "base": [round(float(x), 4) for x in base]}
        if not srv["tossed"]:
            cmd = st.get("command")
            if isinstance(cmd, dict) and isinstance(cmd.get("contact_in_s"), (int, float)):
                srv["k_c"] = k + int(round(cmd["contact_in_s"] / STEP))
                vr = cmd.get("vel_rehearsed")
                sh = srv["shot"]
                if isinstance(vr, list) and len(vr) == 3 and srv.get("fixes", 0) < 2 and srv["k_c"] - k > 75:
                    nrm = np.asarray(sh["n"], float)
                    u_req = float(np.asarray(sh["vel"]) @ nrm)
                    u_del = float(np.asarray(vr, float) @ nrm)
                    if u_req > 0.2 and u_del > 0.2 and abs(u_del - u_req) > 0.03 * u_req:
                        srv["fixes"] = srv.get("fixes", 0) + 1
                        self.log.append(("serve_reroll", k, round(u_req, 3), round(u_del, 3)))
                        return {"type": "act", "t": round((srv["k_c"] - k - self.lead) * STEP, 3),
                                "pos": [round(float(x), 4) for x in srv["aim"]],
                                "normal": [round(float(x), 5) for x in sh["n"]],
                                "vel": [round(float(x), 4) for x in sh["vel"]],
                                "base": [round(float(x), 4) for x in srv["base"]]}
            if rally.get("state") != "to_serve":
                return None
            k_e = k + self.lead
            n_fall = srv["k_c"] - k_e
            if n_fall <= 44:
                if n_fall < 10:
                    return None
                drop, vf = drop_after(n_fall)
                zc = srv["pc"][2]
                if zc + drop > 1.8:
                    return None
                srv["tossed"] = True
                srv["toss_k"] = k_e
                return {"type": "toss", "pos": [round(float(srv["pc"][0]), 4), round(float(srv["pc"][1]), 4),
                                                round(float(zc + drop), 4)], "height": 0.0}
        return None

    def serve_shot(self, pc, v_in, rally, tr):
        right = bool(rally.get("service_court_right", True))
        # receiver's diagonal court: our right court faces its right court, which is at world x < 0
        sgn = -1.0 if right else 1.0
        opp = np.asarray(tr["opponent_xy"], float)
        targets = [(sgn * fx * CX, ty) for fx in (0.2, 0.4, 0.6, 0.8) for ty in (SHORT + 0.15, SHORT + 0.3, 1.2, 1.6, 2.0, 2.3, 2.45)]
        court = (-CX, 0.0, SHORT, CY) if sgn < 0 else (0.0, CX, SHORT, CY)
        r = self.eval_shots(pc, v_in, 2.2, opp, targets, serve=True, serve_court=court)
        return None if r is None else r[1]
