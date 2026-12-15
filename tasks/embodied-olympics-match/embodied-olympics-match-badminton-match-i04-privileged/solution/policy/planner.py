"""Shot search on a private copy of the match: candidate contacts on the incoming flight, candidate shuttle velocities
scored with a replica of the scripted opponent's decision rule, the best ones verified by simulating the private copy."""
import copy
import math
import sys
import time

import numpy as np

from vflight import flights

BM = WC = None
MODEL = None
DT = 0.01
LEAD = 2
VHEAD_MAX = 2.15            # head speed along the normal we ask for at most (m/s)


def init():
    global BM, WC, MODEL
    if BM is None:
        BM = sys.modules["bm"]
        WC = sys.modules["wc"]
        MODEL = BM.Phys().m


def snapshot(g):
    return WC.snapshot(g)


def restore(b):
    return WC.restore(b, MODEL)


# ---------------------------------------------------------------------------------------------- applying commands
def apply_cmd(g, cmd):
    """A command taking effect now on g, as the service's lowering + _take_effect does."""
    t = cmd["type"]
    if t == "toss":
        try:
            g.toss(cmd["pos"], cmd.get("height", 0.0))
        except ValueError:
            pass
        return
    if t == "move":
        g.move(cmd["base"])
        return
    if t == "none":
        g.rt_clear()
        return
    cp = restore(snapshot(g))
    res = WC.plan_on(cp, cmd)
    q = np.asarray(res["plan"] if res["plan"] else np.zeros((0, 9)), np.float64).reshape(-1, 9)
    lo, hi = g.s.lo, g.s.hi
    prev = np.asarray(g.s.target, np.float64)
    vl = BM.VEL_LIMIT * DT * (1 + 1e-6) + 1e-12
    for qi in q:
        if (qi < lo - 1e-9).any() or (qi > hi + 1e-9).any() or (np.abs(qi - prev) > vl).any():
            return
        prev = qi
    if len(q) and BM.base_rows_problem(q[:, :2], g.s.target[:2], g._target_vel()[:2]):
        return
    info = copy.deepcopy(res["info"])
    r2 = {"type": "act", "plan": [x.copy() for x in q], "info": info, "q_hit": res["q_hit"], "ik_seed": None,
          "swing_last": None}
    if len(q):
        g.home = q[-1][:2].copy()
    WC.install(g, r2)


def advance(g, k_to, pending=()):
    """Step g to step k_to applying pending (k_eff, cmd). False if the point ends on the way."""
    while g.k < k_to:
        for ke, c in pending:
            if ke == g.k:
                apply_cmd(g, c)
        n0 = len(g.points)
        g.rt_advance(1)
        if len(g.points) > n0 or g.done:
            return False
    for ke, c in pending:
        if ke == g.k:
            apply_cmd(g, c)
    return True


# ---------------------------------------------------------------------------------------------- the opponent's rule
def base_time_v(d):
    a, vm = BM.BASE_PLAN_AMAX * 0.85, BM.BASE_VMAX * 0.98
    t = np.where(d < vm * vm / a, 2 * np.sqrt(np.maximum(d, 0) / a), d / vm + vm / a) + BM.BASE_TJ
    return np.where(d > 0, t, 0.0)


def opp_eval(F, o, lv, serve_right=None, react=22, pred=None):
    """Vectorised opponent decision for flights F that start at our contact. Returns (lands_in, pressure, never)."""
    S, Sv, A = F["S"], F["Sv"], F["alive"]
    land = F["land"]
    N = len(land)
    if serve_right is None:
        lands_in = (~F["net"]) & (np.abs(land[:, 0]) <= BM.COURT_X) & (land[:, 1] > 0) & (land[:, 1] <= BM.COURT_Y)
    else:
        x, y = -land[:, 0], -land[:, 1]
        xs = (x >= 0) & (x <= BM.COURT_X) if serve_right else (x <= 0) & (x >= -BM.COURT_X)
        lands_in = (~F["net"]) & xs & (y >= -BM.COURT_Y) & (y <= -BM.SHORT_SERVICE_Y)
    lands_in &= np.isfinite(land[:, 0])
    if S.shape[1] <= react:
        return lands_in, np.full(N, np.inf), np.ones(N, bool)
    Pc = S[:, react:]
    sp = np.linalg.norm(Sv[:, react:], axis=2)
    ok = A[:, react:] & (Pc[:, :, 1] > 0.3) & (Pc[:, :, 2] >= BM.OPP_Z[0]) & (Pc[:, :, 2] <= BM.OPP_Z[1])
    j = np.arange(1, Pc.shape[1] + 1)[None, :]
    dist = np.hypot(Pc[:, :, 0] - o[0], Pc[:, :, 1] - o[1])
    tmove = base_time_v(np.maximum(0.0, dist - lv["reach"]))
    sw = np.full(N, lv["swing"])
    if pred is not None and serve_right is None:
        prepared = np.hypot(land[:, 0] - pred[0], land[:, 1] - pred[1]) <= BM.READ_HIT
        sw = np.where(prepared, lv.get("block", lv["swing"]), sw)
    sw = sw[:, None]
    slack = j * DT - tmove - sw
    W = lv["window"]
    pp = np.maximum(0.0, W - slack) / W
    late = slack + sw - lv["block"]
    pp = np.where(slack >= 0, pp, np.where(late >= 0, np.minimum(pp, 0.95), 1.0 - late / W))
    ps = (sp - BM.SPEED_FREE) / (lv["max_speed"] - BM.SPEED_FREE)
    pr = np.where(ok, np.maximum(pp, ps), np.inf)
    never = ~ok.any(axis=1)
    return lands_in, pr.min(axis=1), never


def vel_grid(pc, serve_right=None):
    """Candidate shuttle velocities from contact pc."""
    vs = []
    if serve_right is None:
        sps = np.arange(1.5, 9.76, 0.75)
        els = np.arange(-35, 88.1, 5.0)
        azs = np.radians(np.arange(-60, 60.1, 6.0))
    else:
        sps = np.arange(3.0, 9.76, 0.5)
        els = np.arange(4, 80.1, 4.0)
        azs = np.radians(np.arange(-55, 55.1, 4.0))
    for sp in sps:
        for el in np.radians(els):
            ce, se = math.cos(el), math.sin(el)
            for az in azs:
                vs.append((sp * ce * math.sin(az), sp * ce * math.cos(az), sp * se))
    return np.array(vs)


def sky_grid(pc):
    """Fine grid of high shots that may land just over the net (out of the opponent's envelope)."""
    vs = []
    dx0, dy0 = -pc[0], 0.15 - pc[1]
    az0 = math.atan2(dx0, dy0)
    for sp in np.arange(2.0, 9.76, 0.4):
        for el in np.radians(np.arange(30, 88.6, 1.5)):
            ce, se = math.cos(el), math.sin(el)
            for daz in np.radians(np.arange(-20, 20.1, 10.0)):
                az = az0 + daz
                vs.append((sp * ce * math.sin(az), sp * ce * math.cos(az), sp * se))
    return np.array(vs)


def rot_perturb(v, d_el, d_az, f_sp):
    sp = np.linalg.norm(v, axis=1)
    el = np.arcsin(np.clip(v[:, 2] / sp, -1, 1)) + d_el
    az = np.arctan2(v[:, 0], v[:, 1]) + d_az
    sp = sp * f_sp
    return np.stack([sp * np.cos(el) * np.sin(az), sp * np.cos(el) * np.cos(az), sp * np.sin(el)], axis=1)


def score_pressure(lands_in, pr, never, land):
    """A value per candidate: 3 + margin for a sure winner, 2.x weak return, 1.x normal, 0.x attack, -1 out."""
    s = np.where(pr > 1.0, 3.0 + np.minimum(pr - 1.0, 0.5),
                 np.where(pr > 0.78, 2.0 + (pr - 0.78), np.where(pr >= 0.35, 1.0 + pr, 0.5 * pr)))
    s = np.where(never, 3.6, s)
    return np.where(lands_in, s, -1.0)


def robust_scores(pc, V, o, lv, serve_right, pred, vin):
    """Scores of V with execution perturbations (the minimum over them)."""
    out = None
    perts = [(0, 0, 1.0), (0.012, 0, 1.0), (-0.012, 0, 1.0), (0, 0.012, 1.0), (0, -0.012, 1.0), (0, 0, 1.025),
             (0, 0, 0.975)]
    land0 = None
    for de, da, fs in perts:
        Vp = rot_perturb(V, de, da, fs)
        F = flights(pc, Vp)
        li, pr, nv = opp_eval(F, o, lv, serve_right, pred=pred)
        s = score_pressure(li, pr, nv, F["land"])
        if land0 is None:
            land0 = F["land"]
        out = s if out is None else np.minimum(out, s)
    return out, land0


def racket_cmd(v_out, v_in):
    sp = float(np.linalg.norm(v_out))
    n = v_out / sp
    u = (sp - BM.E_SHUTTLE * max(0.0, -float(np.dot(v_in, n)))) / BM.RACKET_GAIN
    return n, max(0.05, u) * n, u


def head_ok(V, vin):
    sp = np.linalg.norm(V, axis=1)
    n = V / sp[:, None]
    u = (sp - BM.E_SHUTTLE * np.maximum(0.0, -(n @ vin))) / BM.RACKET_GAIN
    return u <= VHEAD_MAX


# ---------------------------------------------------------------------------------------------- outcome by simulation
def simulate_outcome(g, cmds, k_stop_max):
    """g: a copy at the effect step of cmds[0] (k_eff, cmd) list. Steps until the point ends or the opponent hits.
    Returns dict outcome."""
    pend = list(cmds)
    n_legs0 = len(g.legs)
    pts0 = len(g.points)
    hit = None
    while g.k < k_stop_max:
        for ke, c in pend:
            if ke == g.k:
                apply_cmd(g, c)
        g.rt_advance(1)
        if len(g.points) > pts0 or g.done:
            p = g.points[pts0] if len(g.points) > pts0 else g.points[-1]
            won = p["winner"] == "you"
            gap = 0.0
            for L in g.legs[n_legs0 - 1:]:
                if L.get("opp_leave") and "opp_miss" not in L:
                    gap = 0.3
                elif L.get("opp_gap") is not None:
                    gap = float(L["opp_gap"])
            return {"end": True, "won": won, "how": p["how"], "k": g.k, "hit": hit, "gap": gap}
        leg = g.leg
        if hit is None:
            for L in g.legs[n_legs0 - 1:]:
                if L.get("hit") is not None and L.get("state") in ("to_opp", "done"):
                    hit = L["hit"]
        if len(g.legs) > n_legs0 and g.leg.get("kind") == "return":
            prev = g.legs[-2]
            rec = prev.get("opp", {})
            return {"end": False, "returned": True, "mode": rec.get("mode"), "pressure": rec.get("pressure"),
                    "shot": rec.get("shot"), "k": g.k, "hit": hit, "g": g}
    return {"end": False, "returned": None, "k": g.k, "hit": hit}


def outcome_value(o):
    if o.get("end"):
        return 10.0 + min(o.get("gap") or 0.0, 0.3) if o["won"] else -10.0
    if o.get("returned"):
        p = o.get("pressure") or 0.0
        m = o.get("mode")
        return {"weak": 2.0, "normal": 1.0, "attack": 0.0}.get(m, 0.5) + min(p, 1.0)
    return -5.0


def reach_check(g, k_now):
    """After the opponent's return (g at the step after its hit): can we meet it? Returns the best slack (s)."""
    p, v = np.array(g.s.sh_p), np.array(g.s.sh_v)
    P, V = BM.predict(p, v)
    base = np.array(g.s.target[:2])
    best = -9.0
    for i in range(29, len(P), 10):
        q = P[i]
        if not (0.65 <= q[2] <= 2.0 and q[1] <= -0.32):
            continue
        st = BM.stance(q)
        tb = BM.base_time(float(np.hypot(*(st - base))))
        t = (i + 1) * 1e-3
        best = max(best, t - max(tb + 0.1, 0.45))
    return best


# ---------------------------------------------------------------------------------------------- the rally shot
def contacts_for(g, k0, jmin=32):
    """Candidate contacts: (jc steps after k0, position, incoming velocity)."""
    p, v = np.array(g.s.sh_p), np.array(g.s.sh_v)
    P, V = BM.predict(p, v)
    base = np.array(g.s.target[:2])
    out = []
    for jc in range(jmin, len(P) // 10):
        q = P[jc * 10 - 1]
        if not (0.65 <= q[2] <= 2.0 and q[1] <= -0.32 and abs(q[0]) <= 1.9):
            continue
        st = BM.stance(q)
        tb = BM.base_time(float(np.hypot(*(st - base))))
        if tb > jc * DT - 0.1:
            continue
        out.append((jc, q.copy(), V[jc * 10 - 1].copy()))
    return out


def search_rally(snap, k0, pending=(), budget_s=12.0, n_verify=6):
    """From the snapshot, advance to k0 (the effect step of our act) and find our best act."""
    init()
    t_start = time.monotonic()
    g = restore(snap)
    if k0 is None:
        # through our shot and the opponent's return: the act then takes effect a few steps after its hit
        n_legs = len(g.legs)
        n_pts = len(g.points)
        while True:
            for ke, c in pending:
                if ke == g.k:
                    apply_cmd(g, c)
            g.rt_advance(1)
            if len(g.points) > n_pts or g.done:
                return {"status": "point_over"}
            if len(g.legs) > n_legs and g.leg.get("kind") == "return":
                break
            if g.k > 100000:
                return {"status": "point_over"}
        k0 = g.k + 3
        pending = [p for p in pending if p[0] > g.k]
    if not advance(g, k0, pending):
        return {"status": "point_over"}
    cons = contacts_for(g, k0)
    if not cons:
        return {"status": "no_contact"}
    if len(cons) > 8:
        idx = np.linspace(0, len(cons) - 1, 8).round().astype(int)
        cons = [cons[i] for i in sorted(set(idx))]
    lv = g.lv
    pred = BM.read_pattern(getattr(g, "our_lands", [])) if lv.get("read", 0.0) > 0 else None
    cands = []
    for jc, q, vin in cons:
        k_hit = k0 + jc
        o = g.opp_xy(k_hit + 22)
        V = np.vstack([vel_grid(q), sky_grid(q)])
        V = V[head_ok(V, vin)]
        if len(V) == 0:
            continue
        F = flights(q, V)
        li, pr, nv = opp_eval(F, o, lv, None, pred=pred)
        s = score_pressure(li, pr, nv, F["land"])
        top = np.argsort(-s)[:40]
        top = top[s[top] > 0]
        if len(top) == 0:
            continue
        rs, land = robust_scores(q, V[top], o, lv, None, pred, vin)
        for i, idx in enumerate(top):
            cands.append((float(rs[i]) + 0.02 * jc * DT, jc, q, vin, V[idx], float(s[idx])))
    if not cands:
        return {"status": "no_candidate"}
    cands.sort(key=lambda c: -c[0])
    # verify the best candidates by simulation (distinct contacts first)
    chosen, seen = [], {}
    for c in cands:
        if seen.get(c[1], 0) >= 2:
            continue
        seen[c[1]] = seen.get(c[1], 0) + 1
        chosen.append(c)
        if len(chosen) >= n_verify:
            break
    best = None
    results = []
    for c in chosen:
        if best is not None and time.monotonic() - t_start > budget_s:
            break
        sc, jc, q, vin, vout, s0 = c
        res = verify_shot(g, k0, jc, q, vin, vout)
        results.append((res["value"], sc, jc))
        if best is None or res["value"] + 0.1 * sc > best["value"] + 0.1 * best["score"]:
            best = dict(res, score=sc)
        if res["value"] >= 10.0 and sc >= 3.0:
            break
    best["status"] = "ok"
    best["k0"] = k0
    best["n_cands"] = len(cands)
    best["tried"] = results
    best["search_s"] = time.monotonic() - t_start
    return best


def verify_shot(g, k0, jc, q, vin, vout, iters=2):
    """Simulate the act on copies of g (at k0); correct the commanded shuttle velocity once from the simulated hit."""
    v_cmd = np.array(vout, float)
    best = None
    for it in range(iters):
        n, vel, u = racket_cmd(v_cmd, vin)
        cmd = {"type": "act", "t": round(jc * DT, 4), "pos": [float(x) for x in q], "normal": [float(x) for x in n],
               "vel": [float(x) for x in vel]}
        g2 = restore(snapshot(g))
        o = simulate_outcome(g2, [(k0, cmd)], k0 + jc + 400)
        val = outcome_value(o)
        if o.get("returned") and o.get("g") is not None:
            sl = reach_check(o["g"], o["k"])
            val += -3.0 if sl < 0 else min(sl, 0.3)
        o.pop("g", None)
        r = {"value": val, "cmd": cmd, "outcome": o, "vout": [float(x) for x in vout]}
        if best is None or val > best["value"]:
            best = r
        h = o.get("hit")
        if val >= 10.0 or h is None or it == iters - 1:
            break
        v_act = np.array(h["v_out"], float)
        v_cmd = v_cmd + (np.asarray(vout) - v_act)
    return best


# ---------------------------------------------------------------------------------------------- our serve
def _z_after(z0, vz, n):
    z = z0
    for _ in range(n):
        vz -= BM.GRAV * 1e-3 + BM.K_DRAG * abs(vz) * vz * 1e-3
        z += vz * 1e-3
    return z, vz


SERVE_D = 22                # control steps from the toss to the serve's contact (the shuttle at its apex then)


SERVE_D_DROP = 32           # the drop toss: released from rest this many steps before the contact (or rising first)


def toss_for(pc, k_t, k_hit, mode="apex"):
    """Toss (z0, height). apex: the shuttle reaches its apex exactly at pc at step k_hit (a toss a step early or late
    changes the contact by a millimetre only). drop: it falls into the racket as if released from rest SERVE_D_DROP
    steps before the contact (an earlier toss rises to that apex first)."""
    n = (k_hit - k_t) * 10
    if n <= 0:
        return None
    if mode == "drop":
        drop, _ = _z_after(0.0, 0.0, SERVE_D_DROP * 10)
        z_apex = float(pc[2] - drop)
        if k_hit - k_t <= SERVE_D_DROP:
            z0 = float(pc[2] - _z_after(0.0, 0.0, n)[0])
            return (z0, 0.0) if 0.5 <= z0 <= 1.8 else None
        lo, hi = 0.0, 0.5
        for _ in range(40):
            h = 0.5 * (lo + hi)
            z, _ = _z_after(z_apex - h, BM.toss_vz(h), n)
            if z > pc[2]:
                hi = h
            else:
                lo = h
        h = 0.5 * (lo + hi)
        z0 = z_apex - h
        return (float(z0), float(h)) if 0.5 <= z0 <= 1.8 else None
    lo, hi = 0.0, 0.5
    for _ in range(50):
        h = 0.5 * (lo + hi)
        _, vz = _z_after(0.0, BM.toss_vz(h), n)
        if vz > 0:
            hi = h
        else:
            lo = h
    h = 0.5 * (lo + hi)
    rise, _ = _z_after(0.0, BM.toss_vz(h), n)
    z0 = float(pc[2] - rise)
    if not (0.5 <= z0 <= 1.8):
        return None
    return z0, float(h)


def toss_d(mode):
    return SERVE_D_DROP if mode == "drop" else SERVE_D


def h_v(oc):
    h = oc.get("hit")
    return None if h is None else [round(x, 2) for x in h["v_out"]]


def search_serve(snap, k_act, k_hit, budget_s=60.0, n_verify=10):
    """Our serve: act effect at k_act (base held at the spot), contact at k_hit; the toss chosen to meet it."""
    init()
    t0 = time.monotonic()
    g = restore(snap)
    if not advance(g, k_act):
        return {"status": "point_over"}
    spot = np.array(g.spot, float)
    right = bool(g.leg["service_court_right"])
    o = g.opp_xy(k_hit + 22)
    lv = g.lv
    cands = []
    # contact points: towards the far side of the diagonal court first (where the winners were found)
    tx_sign = -1.0 if right else 1.0
    xs = sorted(np.arange(spot[0] - 0.3, spot[0] + 0.61, 0.3), key=lambda x: tx_sign * x)
    pts = [np.array([cx, cy, cz]) for cz in (1.05, 0.9) for cy in (-0.85, -1.05, -1.3) for cx in xs]
    n_good = 0
    for pc in pts:
        cx, cy, cz = pc
        if np.hypot(cx - spot[0], cy - spot[1]) > 0.95:
            continue
        if n_good >= 6 or time.monotonic() - t0 > 0.5 * budget_s:
            break
        V = vel_grid(pc, right)
        vin = np.zeros(3)
        V = V[head_ok(V, vin)]
        F = flights(pc, V)
        li, pr, nv = opp_eval(F, o, lv, right)
        s = score_pressure(li, pr, nv, F["land"])
        top = np.argsort(-s)[:15]
        top = top[s[top] > 0]
        if len(top) == 0:
            continue
        rs, _ = robust_scores(pc, V[top], o, lv, right, None, vin)
        for i, idx in enumerate(top):
            cands.append((float(rs[i]) + 0.3 * float(s[idx]), pc, V[idx]))
            n_good += int(rs[i] >= 3.0)
    if not cands:
        return {"status": "no_candidate"}
    cands.sort(key=lambda c: -c[0])
    best = None
    tried = []
    for sc, pc, vout in cands[:n_verify]:
        if best is not None and time.monotonic() - t0 > budget_s:
            break
        for mode in ("apex", "drop"):
            k_t = k_hit - toss_d(mode)
            tz = toss_for(pc, k_t, k_hit, mode)
            if tz is None:
                continue
            v_cmd = np.array(vout)
            fault = False
            for it in range(2):
                vin = np.zeros(3) if mode == "apex" else np.array([0.0, 0.0, -2.8])
                n, vel, u = racket_cmd(v_cmd, vin)
                act = {"type": "act", "t": round((k_hit - k_act) * DT, 4), "pos": [float(x) for x in pc],
                       "normal": [float(x) for x in n], "vel": [float(x) for x in vel],
                       "base": [float(spot[0]), float(spot[1])]}
                toss = {"type": "toss", "pos": [float(pc[0]), float(pc[1]), tz[0]], "height": tz[1]}
                g2 = restore(snapshot(g))
                oc = simulate_outcome(g2, [(k_act, act), (k_t, toss)], k_hit + 400)
                val = outcome_value(oc)
                if oc.get("returned") and oc.get("g") is not None:
                    sl = reach_check(oc["g"], oc["k"])
                    val += -3.0 if sl < 0 else min(sl, 0.3)
                oc.pop("g", None)
                tried.append((round(val, 2), round(sc, 2), mode, (oc.get("how") or "")[:30], h_v(oc)))
                r = {"value": val, "score": sc, "act": act, "pc": [float(x) for x in pc], "outcome": oc,
                     "vout": [float(x) for x in vout], "k_hit": k_hit, "k_act": k_act, "toss_mode": mode}
                if best is None or val + 0.1 * sc > best["value"] + 0.1 * best["score"]:
                    best = r
                fault = "serve_fault" in (oc.get("how") or "")
                h = oc.get("hit")
                if val >= 10 or h is None:
                    break
                v_cmd = v_cmd + (np.asarray(vout) - np.array(h["v_out"]))
            if not fault:
                break
        n_win = sum(1 for t in tried if t[0] >= 10)
        if best is not None and best["value"] >= 10 and (best["value"] >= 10.08 or n_win >= 3):
            break
    if best is None:
        return {"status": "no_candidate"}
    best["status"] = "ok"
    best["tried"] = tried
    best["search_s"] = time.monotonic() - t0
    return best
