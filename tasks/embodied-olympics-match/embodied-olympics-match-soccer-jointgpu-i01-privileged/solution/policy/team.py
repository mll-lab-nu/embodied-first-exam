"""Team plan (our frame: we attack +x): one robot plays the ball (gets behind it and dribbles it at the goal), the
other guards the line ball -> own goal. Velocity commands go to the learned gait (gait.py)."""
import math
import numpy as np

HALF_L, HALF_W, GOAL_W = 5.0, 3.5, 2.6
VX, VY, WZ = (-0.6, 1.3), (-0.5, 0.5), (-1.5, 1.5)
P = dict(drib_v=1.2, rush_v=1.3, drib_lat=0.22, drib_face=0.6, behind=0.35, guard_d=1.3, guard_v=1.2,
         yield_allow=0.12, yield_r=0.75, aim_y=0.0, keeper=0, keeper_x=0.0, vx_max=1.3, board_m=0.4, drib_yr=0.55, around=0.55, stuck_s=11.0, clear_x=-3.0, mark=0, mark_d=0.7, evade=0, evade_r=0.9, evade_a=1.2, around_far=0, mark_ball=0)
import os as _os, json as _json
_CFG = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "config.json")
if _os.path.exists(_CFG):
    P.update(_json.load(open(_CFG)))
P.update(_json.loads(_os.environ.get("TEAM_P", "{}")))
VX = (-0.6, P["vx_max"])


def wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def unit(a):
    return np.array([math.cos(a), math.sin(a)])


def go(pos, yaw, target, face, obst, speed, slow_r=0.0):
    """body-frame velocity command toward target, facing `face`, yielding to obstacles (robots)"""
    mouth = abs(target[1]) < GOAL_W / 2 - 0.2
    tx = float(np.clip(target[0], -HALF_L + (0.05 if mouth else 0.3), HALF_L - (0.1 if mouth else 0.35)))
    target = np.array([tx, float(np.clip(target[1], -HALF_W + 0.35, HALF_W - 0.35))])
    err = target - pos
    v = err * 2.5
    for ax, lim in ((0, HALF_L), (1, HALF_W)):
        gap = lim - abs(pos[ax])
        if gap < 0.45 and not (ax == 0 and abs(pos[1]) < GOAL_W / 2 - 0.2):
            v[ax] -= math.copysign(2.0 * (0.45 - gap), pos[ax])
    mag = float(np.hypot(*v))
    if mag > speed:
        v *= speed / mag
    for ob in obst:
        od = ob - pos
        dd = float(np.hypot(*od))
        if 0.05 < dd < P["yield_r"] + 0.35:
            toward = od / dd
            closing = float(v @ toward)
            allowed = P["yield_allow"] if dd < P["yield_r"] else P["yield_allow"] + (dd - P["yield_r"]) * 1.5
            if closing > allowed:
                v = v - (closing - allowed) * toward
                tangent = np.array([-toward[1], toward[0]])
                if tangent @ err < 0:
                    tangent = -tangent
                v = v + tangent * 0.3
    for ax, lim in ((0, HALF_L), (1, HALF_W)):       # never run over a board (leaving the field)
        gap = lim - abs(pos[ax])
        if ax == 0 and abs(pos[1]) < GOAL_W / 2 - 0.1:
            gap = lim + 0.2 - abs(pos[ax]) if pos[0] > 0 else lim + 0.35 - abs(pos[ax])
        out_v = v[ax] * math.copysign(1.0, pos[ax])
        allow = max(0.0, (gap - P["board_m"]) * 2.0)
        if out_v > allow:
            v[ax] -= math.copysign(out_v - allow, pos[ax])
        if gap < P["board_m"] - 0.1:
            v[ax] -= math.copysign(3.0 * (P["board_m"] - 0.1 - gap), pos[ax])
    wz = float(np.clip(wrap(face - yaw) * 2.5, *WZ))
    vx, vy = float(v @ unit(yaw)), float(v @ unit(yaw + math.pi / 2))
    if float(np.hypot(*err)) < 0.05 and abs(wz) < 0.1:
        return np.zeros(3)
    # turning first when the error in heading is large and the target is close
    return np.array([np.clip(vx, *VX), np.clip(vy, *VY), wz])


class Team:
    def __init__(self):
        self.order = ["1", "2"]
        self.k_switch = -10 ** 9
        self.aim_y = 0.0
        self.both_in = 0
        self.anchor, self.stuck_k = None, 0

    def choose_aim(self, b, opps):
        best, by = -1e9, 0.0
        for y in (-0.85, -0.45, 0.0, 0.45, 0.85):
            aim = np.array([HALF_L, y])
            u = aim - b
            L = float(np.hypot(*u))
            u /= max(L, 1e-6)
            score = -0.3 * abs(y)
            clear = 3.0
            for o in opps:
                r = o - b
                s = float(r @ u)
                if 0 < s < L:
                    clear = min(clear, abs(float(r @ np.array([-u[1], u[0]]))))
            score += clear
            if abs(y - self.aim_y) < 1e-6:
                score += 0.15                     # hysteresis
            if score > best:
                best, by = score, y
        self.aim_y = by
        return np.array([HALF_L, by])

    def rush(self, pos, yaw, b, obst, aim):
        delta = b - pos
        dist = float(np.hypot(*delta))
        u = aim - b
        shot = math.atan2(u[1], u[0])
        f, l = unit(shot), unit(shot + math.pi / 2)
        rel = pos - b
        behind, lat = float(rel @ f), float(rel @ l)
        if behind < -0.05 and abs(lat) < P["drib_lat"] and abs(wrap(shot - yaw)) < P["drib_face"]:
            near = [o for o in obst if float(np.hypot(*(o - pos))) < P["drib_yr"]]
            return go(pos, yaw, b + 0.8 * f - 0.6 * lat * l, shot, near, P["drib_v"])
        if behind > -0.25 and (dist < 1.2 or P["around_far"]):
            side = 1 if lat >= 0 else -1
            return go(pos, yaw, b - P["around"] * f + side * P["around"] * l, shot, obst, 1.0)
        target = b - P["behind"] * f
        face = shot if dist < 1.0 else math.atan2(delta[1], delta[0])
        return go(pos, yaw, target, face, obst, P["rush_v"] if dist > 1.0 else 0.8)

    def update_order(self, rob, b, k):
        def cost(r):
            st = rob["us" + r]
            if st["fallen"] or st["bench"]:
                return 1e9
            xy = np.array([st["x"], st["y"]])
            return float(np.hypot(*(xy - b))) + (0.7 if xy[0] > b[0] + 0.3 else 0.0)
        lead, other = self.order
        cl, co = cost(lead), cost(other)
        if (cl >= 1e9 and co < 1e9) or (co + 0.6 < cl and (k - self.k_switch) * 0.02 > 2.0):
            self.order = [other, lead]
            self.k_switch = k

    def commands(self, view):
        tr = view["truth"]
        st = view["state"]
        ref = st["referee"]
        rob = tr["robots"]
        k = tr.get("k", st.get("step", 0))
        b = np.array(tr["ball"][:2], float)
        opps = [np.array([rob[o]["x"], rob[o]["y"]]) for o in ("them1", "them2") if not rob[o]["bench"]]
        if ref.get("state") == "pso_kick" and (ref.get("shootout") or {}).get("current"):
            return self.shootout(ref["shootout"]["current"], rob, b)
        self.update_order(rob, b, k)
        lead, other = self.order
        if self.anchor is None or float(np.hypot(*(b - self.anchor))) > 0.3:
            self.anchor, self.stuck_k = b.copy(), k
        stuck = (k - self.stuck_k) * 0.02 > P["stuck_s"]
        dists = {n: float(np.hypot(rob[n]["x"] - b[0], rob[n]["y"] - b[1])) for n in rob if not rob[n]["bench"]}
        ko = ref.get("kickoff") or {}
        ko_wait = ref.get("state") == "kickoff" and not ko.get("ball_in_play", True)
        out = {}
        aim = self.choose_aim(b, opps)
        for r in ("1", "2"):
            s = rob["us" + r]
            if s["fallen"] or s["bench"]:
                continue
            pos, yaw = np.array([s["x"], s["y"]]), float(s["yaw"])
            mate = [np.array([rob["us" + m]["x"], rob["us" + m]["y"]]) for m in ("1", "2")
                    if m != r and not rob["us" + m]["bench"]]
            obst = opps + mate
            if ko_wait and not (ko.get("ours") and r == lead):
                if ko.get("ours"):
                    spot = pos if pos[0] < -0.2 and float(np.hypot(*pos)) > 1.15 else np.array([-1.5, -1.0])
                else:
                    spot = np.array([-1.5, 0.0]) if r == lead else np.array([-3.5, 0.0])
                    if float(np.hypot(*pos)) > 1.2 and pos[0] < -0.2 and r == lead:
                        spot = pos
                out[r] = go(pos, yaw, spot, 0.0, obst, 0.6)
                continue
            if stuck and dists and min(dists, key=dists.get) == "us" + r:
                away = pos - b
                away = away / max(float(np.hypot(*away)), 1e-6)
                out[r] = go(pos, yaw, b + 1.4 * away, math.atan2(-away[1], -away[0]), obst, 0.8)
                continue
            if r == lead:
                a = aim
                if b[0] < P["clear_x"]:                 # own penalty area: clear the ball the way we face it
                    dvec = b - pos
                    dvec = dvec / max(float(np.hypot(*dvec)), 1e-6)
                    if dvec[0] < 0.25:
                        dvec[0] = 0.25
                        dvec = dvec / float(np.hypot(*dvec))
                    a = b + 3.0 * dvec
                if P["evade"]:
                    f0 = a - b
                    f0 = f0 / max(float(np.hypot(*f0)), 1e-6)
                    blk = [o for o in opps if float(np.hypot(*(o - b))) < P["evade_r"] and
                           float((o - b) @ f0) > 0.5 * float(np.hypot(*(o - b)))]
                    if blk:
                        o = min(blk, key=lambda q: float(np.hypot(*(q - b))))
                        best = None
                        for sgn in (1, -1):
                            ang = math.atan2(f0[1], f0[0]) + sgn * P["evade_a"]
                            dv = unit(ang)
                            tgt = b + 1.5 * dv
                            room = min(HALF_W - abs(tgt[1]), HALF_L - abs(tgt[0])) - 0.3 * abs(float(np.hypot(*(o - b - 0.5 * dv))) < 0.5)
                            sc = room + 0.5 * float(np.hypot(*(o - tgt)))
                            if dv[0] < -0.2:
                                sc -= 2.0
                            if best is None or sc > best[0]:
                                best = (sc, tgt)
                        a = best[1]
                out[r] = self.rush(pos, yaw, b, obst, a)
            else:
                own = np.array([-HALF_L, 0.0])
                u = own - b
                du = float(np.hypot(*u))
                face = math.atan2(b[1] - pos[1], b[0] - pos[0])
                lp = np.array([rob["us" + lead]["x"], rob["us" + lead]["y"]])
                lead_in = lp[0] < -3.0 and abs(lp[1]) < 2.0 and not rob["us" + lead]["bench"]
                me_in = pos[0] < -2.95 and abs(pos[1]) < 2.05
                self.both_in = self.both_in + 1 if (lead_in and me_in) else 0
                live = [o for o in ("them1", "them2") if not rob[o]["bench"] and not rob[o]["fallen"]]
                if P["mark"] and live and not (P["keeper"] and b[0] < P["keeper_x"]):
                    tl = min(live, key=lambda o: (rob[o]["x"] - b[0]) ** 2 + (rob[o]["y"] - b[1]) ** 2)
                    tp = np.array([rob[tl]["x"], rob[tl]["y"]])
                    tb = b - tp
                    dtb = float(np.hypot(*tb))
                    if dtb > 0.05:
                        spot = tp + min(P["mark_d"], 0.8 * dtb) * tb / dtb
                        spot = spot + 0.15 * (np.array([-HALF_L, 0.0]) - spot) / max(1e-6, float(np.hypot(*(np.array([-HALF_L, 0.0]) - spot))))
                        if lead_in:
                            spot[0] = max(spot[0], -2.8)
                        tface = math.atan2(tp[1] - pos[1], tp[0] - pos[0])
                        mobst = [o for o in obst if float(np.hypot(*(o - tp))) > 0.05] + [tp]
                        if P["mark_ball"]:
                            mobst = mobst + [b]
                        out[r] = go(pos, yaw, spot, tface, mobst, P["rush_v"])
                        continue
                if P["keeper"] and b[0] < P["keeper_x"]:
                    gx = -4.4
                    gy = float(np.clip(b[1] * (gx + HALF_L) / max(0.5, b[0] + HALF_L), -0.85, 0.85))
                    spot = np.array([gx, gy])
                    if float(np.hypot(*(b - pos))) < 0.7 and pos[0] < b[0] - 0.1:
                        out[r] = self.rush(pos, yaw, b, obst, aim)
                        continue
                else:
                    d = min(P["guard_d"], 0.6 * du)
                    spot = b + d * u / max(du, 1e-6)
                    spot[0] = max(spot[0], -4.5)
                if lead_in and (not P["keeper"] or self.both_in > 150 or not me_in):
                    spot[0] = max(spot[0], -2.8)
                out[r] = go(pos, yaw, spot, face, obst, P["guard_v"])
        return out

    def shootout(self, cur, rob, b):
        out = {}
        for r in ("1", "2"):
            s = rob["us" + r]
            if s["fallen"] or s["bench"]:
                continue
            pos, yaw = np.array([s["x"], s["y"]]), float(s["yaw"])
            if cur.get("we_shoot"):
                kp = rob.get(cur.get("keeper", "them1"), {"y": 0.0})
                ky = float(kp.get("y", 0.0))
                ay = -0.8 if ky > 0.1 else 0.8
                out[r] = self.rush(pos, yaw, b, [], np.array([HALF_L + 0.3, ay]))
            else:
                if b[0] < -3.8 or float(np.hypot(*b - np.array([-3.5, 0.0]))) > 0.25:
                    gy = float(np.clip(b[1], -1.0, 1.0))
                else:
                    gy = -0.45
                out[r] = go(pos, yaw, np.array([-4.65, gy]), 0.0, [], 1.0)
        return out
