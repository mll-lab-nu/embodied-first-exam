"""Shot selection: many candidate launch velocities at once (vectorised 1 ms flights), judged by where they land and by
the scripted opponent's interception rule."""
import math

import numpy as np

import bmcore as B


def flights(p0, V0, n_max=3500, dt=0.001, sample_cb=None):
    """Vectorised flights of N shuttles from p0 (3,) with velocities V0 (N, 3) at steps of dt (1 ms: the match's own
    integration). Returns land (N, 2), end code (N,) 0 open / 1 floor / 2 net, zc (N,) net-crossing height (nan if
    none), samples every 10 ms: PS (M, N, 3), VS (M, N, 3) (z = -1 after the end)."""
    N = len(V0)
    sub = max(1, int(round(0.01 / dt)))
    P = np.tile(np.asarray(p0, float), (N, 1))
    Vv = np.asarray(V0, float).copy()
    ids = np.arange(N)
    end = np.zeros(N, int)
    zc = np.full(N, np.nan)
    land = np.zeros((N, 2))
    PS, VS = [], []
    Kd = B.K_DRAG * dt
    curP = np.zeros((N, 3)); curP[:, 2] = -1.0
    curV = np.zeros((N, 3))
    nsteps = int(n_max * 0.001 / dt)
    for i in range(nsteps):
        c = Kd * np.sqrt(np.einsum("ij,ij->i", Vv, Vv))
        Vn = Vv - c[:, None] * Vv
        Vn[:, 2] -= B.GRAV * dt
        Pn = P + Vn * dt
        cross = (P[:, 1] > 0) != (Pn[:, 1] > 0)
        dead = np.zeros(len(ids), bool)
        if cross.any():
            ci = np.nonzero(cross)[0]
            f = P[ci, 1] / (P[ci, 1] - Pn[ci, 1])
            z = P[ci, 2] + f * (Pn[ci, 2] - P[ci, 2]); x = P[ci, 0] + f * (Pn[ci, 0] - P[ci, 0])
            g = ids[ci]
            zc[g] = np.where(np.isnan(zc[g]), z, zc[g])
            hn = (z < B.NET_TOP) & (np.abs(x) <= B.POST_X)
            if hn.any():
                end[g[hn]] = 2
                land[g[hn], 0] = x[hn]
                dead[ci[hn]] = True
        fl = (~dead) & (Pn[:, 2] <= 0.0)
        if fl.any():
            fi = np.nonzero(fl)[0]
            den = P[fi, 2] - Pn[fi, 2]
            f = np.where(den != 0, P[fi, 2] / np.where(den != 0, den, 1.0), 1.0)
            g = ids[fi]
            land[g, 0] = P[fi, 0] + f * (Pn[fi, 0] - P[fi, 0]); land[g, 1] = P[fi, 1] + f * (Pn[fi, 1] - P[fi, 1])
            end[g] = 1
            dead |= fl
        P, Vv = Pn, Vn
        if dead.any():
            keep = ~dead
            curP[ids[dead]] = (0.0, 0.0, -1.0)
            P, Vv, ids = P[keep], Vv[keep], ids[keep]
        if (i + 1) % sub == 0:
            if sample_cb is not None:
                sample_cb((i + 1) // sub - 1, ids, P, Vv)
            else:
                curP[ids] = P
                curV[ids] = Vv
                PS.append(curP.copy())
                VS.append(curV.copy())
        if len(ids) == 0:
            break
    return land, end, zc, np.array(PS), np.array(VS)


def opp_pressure_many(PS, VS, o, lv, react_steps=25):
    """The opponent's least pressure for each of N flights (samples every 10 ms from the hit). o: (2,) or (N, 2)."""
    PS = PS[react_steps:]
    VS = VS[react_steps:]
    M = PS.shape[0]
    if M == 0:
        return np.full(PS.shape[1], np.inf)
    t = (np.arange(M) + 1) * B.CONTROL_DT
    o = np.asarray(o, float)
    ox = o[..., 0]; oy = o[..., 1]
    dist = np.hypot(PS[:, :, 0] - ox, PS[:, :, 1] - oy)
    travel = np.maximum(0.0, dist - lv["reach"])
    a, vm = B.BASE_PLAN_AMAX * 0.85, B.BASE_VMAX * 0.98
    tm = np.where(travel < vm * vm / a, 2 * np.sqrt(travel / a), travel / vm + vm / a) + B.BASE_TJ
    tmove = np.where(travel > 0, tm, 0.0)
    sw = lv["swing"]
    slack = t[:, None] - tmove - sw
    pp = np.maximum(0.0, lv["window"] - slack) / lv["window"]
    late = slack + sw - lv["block"]
    pp = np.where(slack >= 0, pp, np.where(late >= 0, np.minimum(pp, 0.95), 1.0 - late / lv["window"]))
    sp = np.linalg.norm(VS, axis=2)
    ps = (sp - B.SPEED_FREE) / (lv["max_speed"] - B.SPEED_FREE)
    ok = (PS[:, :, 1] > 0.3) & (PS[:, :, 2] >= B.OPP_Z[0]) & (PS[:, :, 2] <= B.OPP_Z[1])
    pr = np.where(ok, np.maximum(pp, ps), np.inf)
    return pr.min(axis=0)


def grid(az_c, az_w, el_lo, el_hi, sp_lo, sp_hi, d_az=1.5, d_el=1.5, d_sp=0.5):
    az = np.arange(az_c - az_w, az_c + az_w + 1e-9, d_az)
    el = np.arange(el_lo, el_hi + 1e-9, d_el)
    sp = np.arange(sp_lo, sp_hi + 1e-9, d_sp)
    A, E, S = np.meshgrid(az, el, sp, indexing="ij")
    ar, er = np.radians(A), np.radians(E)
    V = np.stack([S * np.cos(er) * np.sin(ar), S * np.cos(er) * np.cos(ar), S * np.sin(er)], -1)
    return A, E, S, V


def evaluate(p0, A, E, S, V, opp_xy, lv, serve_right=None, opp_r=0.0, dt=0.002):
    """Per grid cell: score (> 1: a winner by the opponent's rule; 0..1: its pressure; < 0: a fault)."""
    shp = A.shape
    Vf = V.reshape(-1, 3)
    os_ = [np.asarray(opp_xy, float)]
    if opp_r > 0:
        os_ += [np.asarray(opp_xy, float) + opp_r * np.array([math.cos(a), math.sin(a)]) for a in
                np.linspace(0, 2 * math.pi, 6, endpoint=False)]
    pm = np.full(len(Vf), np.inf)
    react = 25
    a_, vm_ = B.BASE_PLAN_AMAX * 0.85, B.BASE_VMAX * 0.98

    def cb(j, ids, P, Vv):
        if j < react or len(ids) == 0:
            return
        t = (j - react + 1) * B.CONTROL_DT
        ok = (P[:, 1] > 0.3) & (P[:, 2] >= B.OPP_Z[0]) & (P[:, 2] <= B.OPP_Z[1])
        if not ok.any():
            return
        P_, V_, g = P[ok], Vv[ok], ids[ok]
        sp = np.sqrt(np.einsum("ij,ij->i", V_, V_))
        ps = (sp - B.SPEED_FREE) / (lv["max_speed"] - B.SPEED_FREE)
        best = None
        for o in os_:
            dist = np.hypot(P_[:, 0] - o[0], P_[:, 1] - o[1])
            travel = np.maximum(0.0, dist - lv["reach"])
            tm = np.where(travel < vm_ * vm_ / a_, 2 * np.sqrt(travel / a_), travel / vm_ + vm_ / a_) + B.BASE_TJ
            tmove = np.where(travel > 0, tm, 0.0)
            slack = t - tmove - lv["swing"]
            pp = np.maximum(0.0, lv["window"] - slack) / lv["window"]
            late = slack + lv["swing"] - lv["block"]
            pp = np.where(slack >= 0, pp, np.where(late >= 0, np.minimum(pp, 0.95), 1.0 - late / lv["window"]))
            pr = np.maximum(pp, ps)
            best = pr if best is None else np.minimum(best, pr)
        pm[g] = np.minimum(pm[g], best)

    land, end, zc, _, _ = flights(p0, Vf, dt=dt, sample_cb=cb)
    if serve_right is None:
        inside = (np.abs(land[:, 0]) <= B.COURT_X) & (land[:, 1] > 0) & (land[:, 1] <= B.COURT_Y)
    else:
        x, y = -land[:, 0], -land[:, 1]
        inside = (((x >= 0) & (x <= B.COURT_X)) if serve_right else ((x <= 0) & (x >= -B.COURT_X))) \
            & (y >= -B.COURT_Y) & (y <= -B.SHORT_SERVICE_Y)
    good = (end == 1) & inside
    score = np.where(good, np.minimum(pm, 5.0), -1.0)
    return score.reshape(shp), land.reshape(shp + (2,)), zc.reshape(shp)


def erode(mask, r=(1, 1, 1)):
    """Cells whose neighbours within r (per axis) are all in mask."""
    out = mask.copy()
    for ax, k in enumerate(r):
        for s in range(1, k + 1):
            for sg in (1, -1):
                sh = np.roll(mask, sg * s, axis=ax)
                sl = [slice(None)] * mask.ndim
                sl[ax] = slice(0, s) if sg > 0 else slice(-s, None)
                sh[tuple(sl)] = False
                out &= sh
    return out
