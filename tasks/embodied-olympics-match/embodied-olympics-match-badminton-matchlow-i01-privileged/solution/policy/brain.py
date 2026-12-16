"""Shot choice + stroke planning: where and when to meet the shuttle, where to send it, and the rows that do it."""
import math
import time

import numpy as np

import bmcore as B
import shots

NOWIN = False   # a development switch: play no winners (to test rallies)

LV2 = {"reaction_s": 0.25, "reach": 0.85, "swing": 0.55, "block": 0.45, "window": 0.3, "max_speed": 17.0}


def rank_shots(p, opp_xy, lv, serve_right=None, n_keep=12, z_min_zc=None, fine=False, opp_r=0.1):
    """Candidate launch velocities from p, best first: [(class, score, v_out (3,), land, zc)]. class 0: a robust
    winner, 1: a winner, 2: a weak return for the opponent (pressure > 0.75), 3: a normal return, 4: an attackable one."""
    if serve_right is None:
        A, E, S, V = shots.grid(0.0, 32.0, -15.0, 85.0, 3.0, 14.0, 4.0, 2.5, 1.0)
    else:
        if fine:
            A, E, S, V = shots.grid(-16.0 if serve_right else 16.0, 24.0, 2.0, 62.0, 3.0, 12.0, 1.0, 1.0, 0.3)
        else:
            A, E, S, V = shots.grid(-15.0 if serve_right else 15.0, 27.0, 1.0, 80.0, 3.0, 14.0, 3.0, 2.5, 0.75)
    sc, land, zc = shots.evaluate(p, A, E, S, V, opp_xy, lv, serve_right=serve_right, opp_r=opp_r)
    ok = sc >= 0
    if z_min_zc is not None:
        ok &= ~(zc < z_min_zc)
    ok &= ~(zc < B.NET_TOP + 0.04)               # a little room over the net for every shot
    win = ok & (sc > 1.02)
    rob = shots.erode(win, (1, 1, 1) if not fine else (1, 1, 0))
    weak = ok & (sc > 0.8)
    weak_rob = shots.erode(weak, (1, 1, 1))
    cls = np.full(A.shape, 9)
    safe = ok & ~(zc < B.NET_TOP + 0.15)         # below the winners: well over the net
    cls[safe] = 4
    cls[safe & (sc > 0.4)] = 3
    cls[weak_rob] = 2
    cls[win] = 1
    cls[rob] = 0
    out = []
    flat = np.argsort(cls.ravel(), kind="stable")
    for c in range(5):
        if NOWIN and serve_right is None and c < 3:
            continue
        idx = np.nonzero(cls.ravel() == c)[0]
        if len(idx) == 0:
            continue
        # within a class: the gentlest launch first (an easier stroke), among the best scores; below the winners
        # a shot well inside the lines first
        key = S.ravel()[idx] - 2.0 * np.minimum(sc.ravel()[idx], 2.0)
        if c >= 2:
            L = land.reshape(-1, 2)[idx]
            if serve_right is None:
                marg = np.minimum(np.minimum(B.COURT_X - np.abs(L[:, 0]), L[:, 1]), B.COURT_Y - L[:, 1])
            else:
                marg = np.minimum(B.COURT_X - np.abs(L[:, 0]), np.minimum(np.abs(L[:, 0]),
                                  np.minimum(L[:, 1] - B.SHORT_SERVICE_Y, B.COURT_Y - L[:, 1])))
            key = key - 20.0 * np.minimum(marg, 0.25)
        idx = idx[np.argsort(key)]
        for i in idx:
            out.append((c, float(sc.ravel()[i]), V.reshape(-1, 3)[i].copy(), land.reshape(-1, 2)[i].copy(),
                        float(zc.ravel()[i])))
            if len(out) >= n_keep * (c + 1):
                break
        if len(out) >= n_keep:
            break
    return out[:max(n_keep, 1)]


def robustness(p, v, opp_xy, lv, serve_right=None, d_ang=0.6, d_sp=0.02):
    """The share of slightly perturbed launches (direction +-d_ang deg, speed +-d_sp) that still win."""
    v = np.asarray(v, float)
    sp = float(np.linalg.norm(v))
    az = math.atan2(v[0], v[1]); el = math.asin(v[2] / sp)
    n = good = 0
    for da in (-d_ang, 0.0, d_ang):
        for de in (-d_ang, 0.0, d_ang):
            for ds in (-d_sp, 0.0, d_sp):
                a = az + math.radians(da); e = el + math.radians(de); s_ = sp * (1 + ds)
                vv = np.array([s_ * math.cos(e) * math.sin(a), s_ * math.cos(e) * math.cos(a), s_ * math.sin(e)])
                sc, _ = B.shot_outcome(p, vv, opp_xy, lv, serve_right=serve_right)
                n += 1
                good += sc > 1.0
    return good / n


def contact_times(S, T_min, z_lo=0.85, z_hi=1.9, y_hi=-0.3, step=30, serve=False):
    """Candidate contact ms indices along the predicted shuttle samples S (per ms from the plan's first step)."""
    out = []
    for T in range(int(T_min), len(S) - 15, step):
        x, y, z = S[T]
        if y >= y_hi or y < -B.COURT_Y - 0.6 or abs(x) > B.COURT_X + 0.5:
            continue
        if not (z_lo <= z <= z_hi):
            continue
        out.append(T)
    return out


def plan_shot(stk, snap, tgt_hist, S, V, opp_xy, lv, T_list, serve_right=None, base_hold=None, budget_s=6.0,
              verbose=False, q_seed=None, exhaustive=False, max_T=4, fine=False, n_keep=6, sort_T=True, min_T=1, min_tries=0, opp_r=0.1):
    """Try contact times and launch velocities until a rehearsed stroke delivers a good shot. Returns the best plan
    dict (rows, outcome...) or None."""
    t_start = time.monotonic()
    best = None
    tried = 0
    pool = []
    if sort_T:
        T_list = sorted(T_list, key=lambda T: abs(float(S[T][2]) - 1.35) + (0.3 if T < 330 else 0.0))
    opp_of = opp_xy if callable(opp_xy) else (lambda T: opp_xy)
    for iT, T in enumerate(T_list[:max_T]):
        p = np.asarray(S[T], float)
        for ri, (c, sc, v_out, land, zc) in enumerate(rank_shots(p, opp_of(T), lv, serve_right=serve_right,
                                                                  n_keep=n_keep, fine=fine, opp_r=opp_r)):
            pool.append((c, ri if c >= 2 else -min(sc, 2.0), T, v_out, land))
        if time.monotonic() - t_start > budget_s * 0.35 and iT + 1 >= min_T:
            break
    if NOWIN and serve_right is None:
        pool = [x for x in pool if x[0] >= 3]
    pool.sort(key=lambda x: (x[0], x[1]))
    for c, nsc, T, v_out, land in pool:
        if time.monotonic() - t_start > budget_s and tried >= min_tries:
            break
        if best is not None and best["cls"] <= c and not exhaustive:
            break
        if best is not None and best["cls"] < c:
            break
        tried += 1
        r = stk.plan(snap, tgt_hist, S, V, T, v_out, None, base_hold=base_hold, q_seed=q_seed)
        if r is None or r["perr"] > 0.02 or r["nerr"] > 3.0:
            continue
        full = stk.rehearse(snap, r["rows"], S, V)
        if full["reflex"] or full["contact"] or full["hit"] is None:
            if verbose:
                print("  rejected: reflex", full["reflex"], "contact", full["contact"], "hit", full["hit"] is not None)
            continue
        i, p_new, v_new, off, u = full["hit"]
        o_T = opp_of(i)
        score, info = B.shot_outcome(p_new, v_new, o_T, lv, serve_right=serve_right)
        if score < (1.0 if c <= 1 else 0.0) and time.monotonic() - t_start < budget_s:
            # the stroke delivered a slightly different launch: ask for the difference once more
            v2 = np.asarray(v_out, float) + (np.asarray(v_out, float) - np.asarray(v_new, float))
            r2 = stk.plan(snap, tgt_hist, S, V, T, v2, None, base_hold=base_hold, q_seed=q_seed)
            if r2 is not None and r2["perr"] <= 0.02 and r2["nerr"] <= 3.0:
                f2 = stk.rehearse(snap, r2["rows"], S, V)
                if not (f2["reflex"] or f2["contact"] or f2["hit"] is None):
                    sc2, info2 = B.shot_outcome(f2["hit"][1], f2["hit"][2], opp_of(f2["hit"][0]), lv,
                                                serve_right=serve_right)
                    if serve_right is not None:
                        h2 = f2["hit"]
                        if h2[1][2] - 0.002 * h2[2][2] / max(1e-9, float(np.linalg.norm(h2[2]))) > B.SERVE_MAX_Z - 0.01 \
                                or h2[2][2] <= 0:
                            sc2 = -9.0
                    if sc2 > score:
                        r, full, score, info = r2, f2, sc2, info2
                        i, p_new, v_new, off, u = full["hit"]
        if serve_right is not None:
            ps_z = p_new[2] - 0.002 * v_new[2] / max(1e-9, float(np.linalg.norm(v_new)))
            if ps_z > B.SERVE_MAX_Z - 0.01 or v_new[2] <= 0:
                score = -9.0
        cls = 0 if score > 1.05 else 1 if score > 1.0 else 2 if score > 0.75 else 3 if score > 0.35 else 4 \
            if score >= 0 else 9
        if verbose:
            print(f"  T {T} cls_pred {c} -> cls {cls} score {score:.2f} land {np.round(info['land'][:2], 2)} "
                  f"perr {r['perr']*100:.1f}cm nerr {r['nerr']:.1f} verr {r['verr']:.2f} off {off:.3f} hit_ms {i} v {np.round(v_new, 2)} want {np.round(v_out, 2)}")
        rb = robustness(p_new, v_new, opp_of(i), lv, serve_right) if (exhaustive and cls <= 1) else 0.0
        if verbose and exhaustive:
            print("     robustness", rb)
        if best is None or (cls, -rb, -score) < (best["cls"], -best["rob"], -best["score"]):
            best = dict(r, cls=cls, score=score, T=T, v_out=v_out, hit=full["hit"], land=info["land"],
                        rows=r["rows"], rob=rb)
        if cls == 0 and not exhaustive:
            break
    if best is not None:
        best["tried"] = tried
        best["plan_s"] = time.monotonic() - t_start
    return best
