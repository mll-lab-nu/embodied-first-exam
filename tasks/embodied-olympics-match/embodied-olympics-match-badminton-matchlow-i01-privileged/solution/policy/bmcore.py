"""Physics of the match as my program predicts it: the shuttle's flight (1 ms semi-implicit Euler with quadratic drag),
the racket contact law, the court and the scripted opponent's interception rule (my own copies of the documented
models, used for predictions only)."""
import math

import numpy as np

GRAV, V_TERM = 9.81, 6.8
K_DRAG = GRAV / V_TERM ** 2
PHYS_DT, CONTROL_DT = 0.001, 0.01
COURT_SCALE = 0.4
NET_TOP = 1.524
COURT_X, COURT_Y = 2.59 * COURT_SCALE, 6.70 * COURT_SCALE
POST_X = 3.05 * COURT_SCALE
SHORT_SERVICE_Y = 1.98 * COURT_SCALE
R_HEAD, RACKET_GAIN, E_SHUTTLE, OFFCENTRE_LOSS = 0.14, 4.0, 0.15, 0.3
ARM_VEL = np.array([2.175, 2.175, 2.175, 2.175, 2.61, 2.61, 2.61])
ARM_ACC = np.array([15.0, 7.5, 10.0, 12.5, 15.0, 20.0, 20.0])
ARM_VEL_OP = ARM_VEL * 0.9
BASE_VMAX, BASE_AMAX = 2.0, 15.0
BASE_JMAX = 25.0 * BASE_AMAX
BASE_PLAN_AMAX = 0.8 * BASE_AMAX
BASE_TJ = BASE_PLAN_AMAX / BASE_JMAX
BASE_LO = np.array([-1.5, -(COURT_Y + 0.85)])
BASE_HI = np.array([1.5, -0.5])
VEL_LIMIT = np.r_[BASE_VMAX, BASE_VMAX, ARM_VEL]
Q0_ARM = np.array([1.5444, 1.3195, -1.3693, -1.7296, -0.0274, 1.8111, 0.438])   # the ready pose (observed)
READY_SPEED = 0.9
SERVE_MAX_Z = 1.15
OPP_Z = (0.10, 2.70)
SPEED_FREE = 8.0


def toss_vz(h):
    return float(V_TERM * math.sqrt(math.expm1(2.0 * GRAV * float(h) / V_TERM ** 2)))


def sh_step(p, v):
    vx, vy, vz = v
    c = K_DRAG * math.sqrt(vx * vx + vy * vy + vz * vz) * PHYS_DT
    vx -= c * vx
    vy -= c * vy
    vz -= GRAV * PHYS_DT + c * vz
    return (p[0] + vx * PHYS_DT, p[1] + vy * PHYS_DT, p[2] + vz * PHYS_DT), (vx, vy, vz)


def predict(p, v, n_max=6000):
    """Flight from (p, v): arrays P, V (N, 3) after 1..N ms, until the floor or the net (inclusive); and the outcome
    ('floor' | 'net' | 'open')."""
    p = tuple(float(x) for x in p)
    v = tuple(float(x) for x in v)
    P, V = [], []
    end = "open"
    for _ in range(n_max):
        p1, v1 = sh_step(p, v)
        if (p[1] > 0) != (p1[1] > 0) and p[1] != p1[1]:
            f = p[1] / (p[1] - p1[1])
            z = p[2] + f * (p1[2] - p[2])
            x = p[0] + f * (p1[0] - p[0])
            if z < NET_TOP and abs(x) <= POST_X:
                P.append(p1); V.append(v1)
                end = "net"
                break
        P.append(p1); V.append(v1)
        p, v = p1, v1
        if p[2] <= 0.0:
            end = "floor"
            break
    return np.array(P), np.array(V), end


def landing(p, v):
    """(where it ends (x, y), 'floor' | 'net', net crossing height or None)."""
    P, V, end = predict(p, v)
    zc = None
    y = np.r_[p[1], P[:, 1]]
    z = np.r_[p[2], P[:, 2]]
    s = np.nonzero((y[:-1] < 0) & (y[1:] >= 0))[0]
    if len(s):
        i = s[0]
        f = -y[i] / (y[i + 1] - y[i])
        zc = z[i] + f * (z[i + 1] - z[i])
    return P[-1], end, zc, P, V


def in_court(x, y, side):
    return abs(x) <= COURT_X and (0.0 < side * y <= COURT_Y)


def in_service_court(x, y, right):
    return (0.0 <= x <= COURT_X if right else -COURT_X <= x <= 0.0) and -COURT_Y <= y <= -SHORT_SERVICE_Y


def base_time(dist):
    a, vm = BASE_PLAN_AMAX * 0.85, BASE_VMAX * 0.98
    t = 2 * math.sqrt(dist / a) if dist < vm * vm / a else dist / vm + vm / a
    return t + BASE_TJ


def contact(prev, cur, sh_prev, sh_cur, vs):
    """The racket contact law between two 1 ms samples: prev/cur = (centre, normal) of the racket at the two times,
    sh_prev/sh_cur the shuttle's positions, vs its velocity. Returns None or (p_new, v_out, offcentre, u)."""
    cp, npv = prev
    c, n = cur
    s0 = float((sh_prev - cp) @ npv)
    s1 = float((sh_cur - c) @ n)
    if s0 * s1 > 0 or (s0 == 0 and s1 == 0):
        return None
    f = s0 / (s0 - s1) if s0 != s1 else 0.0
    pc = cp + f * (c - cp)
    ps = sh_prev + f * (sh_cur - sh_prev)
    r = ps - pc
    off = float(np.linalg.norm(r - (r @ n) * n))
    if off > R_HEAD:
        return None
    vr = (c - cp) / PHYS_DT
    n_out = n if float((vr - vs) @ n) >= 0 else -n
    u = float(vr @ n_out)
    vin = float(vs @ n_out)
    spd = RACKET_GAIN * max(u, 0.0) * (1 - OFFCENTRE_LOSS * (off / R_HEAD) ** 2) + E_SHUTTLE * max(0.0, -vin)
    return ps + n_out * 0.002, n_out * spd, off, u


def opp_pressure(P, V, o, lv, prepared=False):
    """The scripted opponent's least pressure over the flight P, V (per ms from the moment it plans: reaction_s after
    the hit) from its base at o; > 1: it cannot play it. Returns (pmin, the index of its point or None)."""
    idx = np.arange(9, len(P), 10)
    if len(idx) == 0:
        return np.inf, None
    j = (idx + 1) // 10
    Pc, sp = P[idx], np.linalg.norm(V[idx], axis=1)
    ok = (Pc[:, 1] > 0.3) & (Pc[:, 2] >= OPP_Z[0]) & (Pc[:, 2] <= OPP_Z[1])
    if not ok.any():
        return np.inf, None
    dist = np.hypot(Pc[:, 0] - o[0], Pc[:, 1] - o[1])
    t = j * CONTROL_DT
    travel = np.maximum(0.0, dist - lv["reach"])
    tmove = np.array([base_time(float(d)) if d > 0 else 0.0 for d in travel])
    sw = lv["block"] if prepared else lv["swing"]
    slack = t - tmove - sw
    pp = np.maximum(0.0, lv["window"] - slack) / lv["window"]
    late = slack + sw - lv["block"]
    pp = np.where(slack >= 0, pp, np.where(late >= 0, np.minimum(pp, 0.95), 1.0 - late / lv["window"]))
    ps = (sp - SPEED_FREE) / (lv["max_speed"] - SPEED_FREE)
    pr = np.where(ok, np.maximum(pp, ps), np.inf)
    i = int(np.argmin(pr))
    return float(pr[i]), i


def shot_outcome(p, v, opp_xy, lv, serve_right=None):
    """Evaluate our shot leaving p at v: (score, info). score > 0: a winner by the margin; info: land, end, zc, pmin."""
    land, end, zc, P, V = landing(p, v)
    info = {"land": land, "end": end, "zc": zc}
    if end != "floor":
        return -10.0, info
    if serve_right is None:
        if not in_court(land[0], land[1], +1):
            return -5.0, info
    elif not in_service_court(-land[0], -land[1], serve_right):
        return -5.0, info
    r = int(round(lv["reaction_s"] / CONTROL_DT)) * 10
    pmin, _ = opp_pressure(P[r:], V[r:], opp_xy, lv)
    info["pmin"] = pmin
    return pmin, info


READ_N, READ_AGREE = 6, 4
READ_SIDE_X, READ_SHORT_Y = 0.25, 1.4
READ_SPOT = 0.4
OPP_HOME = np.array([0.0, 3.8 * COURT_SCALE])
ANTICIPATE_BOX = (np.array([-0.8, 0.6]), np.array([0.8, 2.3]))


def read_pattern(lands):
    """The landing point the opponent expects from my habits (its documented rule), or None."""
    L = np.asarray(lands, float).reshape(-1, 2)[-READ_N:]
    if len(L) >= 3 and np.hypot(*(L[-3:] - L[-3:].mean(axis=0)).T).max() <= READ_SPOT:
        return L[-3:].mean(axis=0)
    if len(L) < 4:
        return None
    sd = np.where(L[:, 0] > READ_SIDE_X, 1, np.where(L[:, 0] < -READ_SIDE_X, -1, 0))
    tr = [int(sd[i] == sd[i - 1]) for i in range(1, len(sd)) if sd[i] and sd[i - 1]]
    if len(tr) < READ_AGREE:
        return None
    if sum(tr) >= READ_AGREE:
        nxt = sd[-1] if sd[-1] else None
    elif len(tr) - sum(tr) >= READ_AGREE:
        nxt = -sd[-1] if sd[-1] else None
    else:
        return None
    last3 = L[-3:]
    short = last3[:, 1] < READ_SHORT_Y
    if nxt is None or not (short.all() or (~short).all()):
        return None
    return np.array([nxt * float(np.mean(np.abs(last3[:, 0]))), float(np.mean(last3[:, 1]))])


def opp_ready_spot(lands, lv):
    """Where the opponent waits after its stroke, and whether it hurries there (a habit it read)."""
    if not lands:
        return OPP_HOME.copy(), False
    a = float(lv.get("anticipate", 0.0))
    tgt = OPP_HOME + a * (np.mean(np.asarray(lands, float)[-4:], axis=0) - OPP_HOME)
    rd = read_pattern(lands)
    if rd is not None and lv.get("read", 0.0) > 0.0:
        tgt = OPP_HOME + float(lv["read"]) * (rd - OPP_HOME)
    return np.clip(tgt, ANTICIPATE_BOX[0], ANTICIPATE_BOX[1]), rd is not None and lv.get("read", 0.0) > 0.0


def opp_at(model, t):
    """The opponent's base at time t (s) by a motion model dict(o0, tgt, speed, t0)."""
    o0, tgt = np.asarray(model["o0"], float), np.asarray(model["tgt"], float)
    d = tgt - o0
    dist = float(np.hypot(*d))
    if dist < 1e-9:
        return o0.copy()
    return o0 + d / dist * min(dist, model["speed"] * max(0.0, t - model["t0"]))
