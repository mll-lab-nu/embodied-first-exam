"""Robot soccer 2 v 2, team A: a striker with the in-walk kick and a positional defender (team frame = world frame)."""
import math

HALF_L, HALF_W = 5.0, 3.5
PEN_X, PEN_Y = 3.0, 2.0
CENTER_R = 1.0
ROLL_DECEL = 0.52
GOAL = (5.0, 0.0)
OWN = (-5.0, 0.0)

P = dict(vmax=0.85, vlat=0.5, wmax=1.0, stage=0.6, lat_tol=0.06, yaw_tol=0.18, approach_v=0.55,
         line=0.16, shoot_m=7.0, sup_frac=0.42, lead=0.3, round_face=1.6)


def wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def clip(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


def hyp(x, y):
    return math.hypot(x, y)


def make_policy(config):
    return Policy(config)


class Policy:
    def __init__(self, config=None):
        self.striker = None
        self.last = {}

    # ------------------------------------------------------------------ helpers
    def ball_ahead(self, b, v, t):
        """the ball's position t s ahead (constant rolling deceleration)"""
        sp = hyp(v[0], v[1])
        if sp < 1e-3:
            return (b[0], b[1])
        ts = min(t, sp / ROLL_DECEL)
        d = sp * ts - 0.5 * ROLL_DECEL * ts * ts
        x, y = b[0] + v[0] / sp * d, b[1] + v[1] / sp * d
        return (clip(x, -HALF_L + 0.1, HALF_L - 0.1) if abs(y) > 1.3 else x, clip(y, -HALF_W + 0.11, HALF_W - 0.11))

    def go(self, me, tgt, face=None, vmax=None, others=(), avoid_ball=None):
        vmax = vmax or P["vmax"]
        x, y, yaw = me["xy"][0], me["xy"][1], me["yaw"]
        ty = clip(tgt[1], -HALF_W + 0.25, HALF_W - 0.25)
        xlim = HALF_L + 0.4 if abs(ty) < 1.0 else HALF_L - 0.25   # the goal mouths are open
        tx = clip(tgt[0], -xlim, xlim)
        ex, ey = tx - x, ty - y
        dist = hyp(ex, ey)
        if face is None:
            face = math.atan2(ey, ex) if dist > 0.25 else yaw
        elif dist > 1.0:
            face = math.atan2(ey, ex)
        vx_w, vy_w = 2.0 * ex, 2.0 * ey
        for o in others:
            rx, ry = x - o[0], y - o[1]
            dd = hyp(rx, ry)
            if 1e-6 < dd < 0.8:
                k = 1.6 * (0.8 - dd) / 0.8
                vx_w += k * rx / dd
                vy_w += k * ry / dd
        if avoid_ball is not None:
            rx, ry = x - avoid_ball[0], y - avoid_ball[1]
            dd = hyp(rx, ry)
            if 1e-6 < dd < 0.5:
                k = 1.5 * (0.5 - dd) / 0.5
                vx_w += k * rx / dd
                vy_w += k * ry / dd
        sp = hyp(vx_w, vy_w)
        if sp > vmax:
            vx_w *= vmax / sp
            vy_w *= vmax / sp
        c, s = math.cos(yaw), math.sin(yaw)
        vx, vy = c * vx_w + s * vy_w, -s * vx_w + c * vy_w
        err = wrap(face - yaw)
        if abs(err) > 0.9:
            vx *= 0.3
            vy *= 0.3
        vx = clip(vx, -0.5 * vmax, vmax)
        vy = clip(vy, -P["vlat"], P["vlat"])
        wz = clip(2.0 * err, -P["wmax"], P["wmax"])
        if abs(vx) < 0.03 and abs(vy) < 0.03 and abs(wz) < 0.05:
            return {"type": "stand"}
        return {"type": "walk", "v": [round(vx, 3), round(vy, 3), round(wz, 3)]}

    # ------------------------------------------------------------------ roles
    def striker_cmd(self, name, me, ball, bv, robots, ref, opps, mates):
        x, y, yaw = me["xy"][0], me["xy"][1], me["yaw"]
        dist_b = hyp(ball[0] - x, ball[1] - y)
        b = self.ball_ahead(ball, bv, P["lead"] + 0.5 * dist_b / P["vmax"])
        stage = P["stage"]
        dgoal = hyp(GOAL[0] - b[0], GOAL[1] - b[1])
        if b[0] < -HALF_L + 0.5 and abs(b[1]) < 1.6:
            # at our goal line: clear it out towards the side, from inside the goal mouth if need be
            sg = 1.0 if b[1] >= 0 else -1.0
            aim = (b[0] + 1.2, b[1] + sg * 2.5)
            stage = 0.45
        elif b[0] > HALF_L - 0.4 and abs(b[1]) < 1.25:
            aim = (b[0] + 2.0, b[1])   # on their goal line: straight in
        else:
            # aim: the goal corner farther from the opponents
            aim = GOAL
            dgoal = hyp(GOAL[0] - b[0], GOAL[1] - b[1])
            if dgoal < P["shoot_m"]:
                best, gap = None, -1.0
                for gy in (0.75, -0.75, 0.0):
                    vx_, vy_ = GOAL[0] - b[0], gy - b[1]
                    n = hyp(vx_, vy_)
                    ux, uy = vx_ / n, vy_ / n
                    d = 9.0
                    for o in opps:
                        ox, oy = o[0] - b[0], o[1] - b[1]
                        along = ox * ux + oy * uy
                        if 0 < along < n:
                            d = min(d, abs(ux * oy - uy * ox))
                    if gy == 0.0:
                        d -= 0.15
                    if d > gap:
                        best, gap = (GOAL[0], gy), d
                aim = best
        ux, uy = aim[0] - b[0], aim[1] - b[1]
        n = max(hyp(ux, uy), 1e-6)
        ux, uy = ux / n, uy / n
        lx, ly = -uy, ux
        rx, ry = x - b[0], y - b[1]
        behind = rx * ux + ry * uy
        lat = rx * lx + ry * ly
        face = math.atan2(uy, ux)
        foot, line = ("right", P["line"]) if lat >= 0 else ("left", -P["line"])
        err_y = wrap(face - yaw)
        kickoff_touch = ref.get("kickoff_touch")
        if -stage - 0.3 < behind < -0.28 and abs(lat - line) < P["lat_tol"] and abs(err_y) < P["yaw_tol"]:
            power = 1.0 if dgoal < P["shoot_m"] else 0.7
            if kickoff_touch:
                power = 0.0
            c, s = math.cos(yaw), math.sin(yaw)
            e_lat = line - lat
            vy = clip(1.5 * e_lat * (-s * lx + c * ly), -P["vlat"], P["vlat"])
            cmd = {"type": "kick", "style": "step", "power": power,
                   "v": [P["approach_v"], round(vy, 3), round(clip(1.8 * err_y, -P["wmax"], P["wmax"]), 3)]}
            if foot != "right":
                cmd["foot"] = foot
            return cmd
        if behind > -0.2:  # not behind the ball: go round it
            side = 1.0 if lat >= 0 else -1.0
            tgt = (b[0] - 0.7 * ux + side * 0.6 * lx, b[1] - 0.7 * uy + side * 0.6 * ly)
            return self.go(me, tgt, face=face if hyp(x - tgt[0], y - tgt[1]) < P["round_face"] else None,
                           others=opps + mates,
                           avoid_ball=b)
        ps = (b[0] - stage * ux + line * lx, b[1] - stage * uy + line * ly)
        dps = hyp(ps[0] - x, ps[1] - y)
        return self.go(me, ps, face=face, vmax=0.35 if dps < 0.3 else None, others=mates)

    def support_cmd(self, name, me, ball, bv, robots, ref, opps, striker_xy):
        b = self.ball_ahead(ball, bv, 0.5)
        tx = OWN[0] + P["sup_frac"] * (b[0] - OWN[0])
        ty = OWN[1] + P["sup_frac"] * (b[1] - OWN[1])
        mx, my = me["xy"]
        if bv[0] < -0.8 and ball[0] > mx + 0.3:
            # a shot or a long ball towards our goal: into its path at our x
            t = (mx - ball[0]) / bv[0]
            yc = ball[1] + bv[1] * t
            if abs(yc) < 2.0:
                face = math.atan2(ball[1] - my, ball[0] - mx)
                return self.go(me, (mx, yc), face=face, others=[])
        tx = min(tx, b[0] - 0.8)
        tx = max(tx, -HALF_L + 0.5)
        if striker_xy is not None and striker_xy[0] < -PEN_X + 0.4 and abs(striker_xy[1]) < PEN_Y + 0.4:
            tx = max(tx, -PEN_X + 0.45)  # never both in our penalty area
        face = math.atan2(b[1] - me["xy"][1], b[0] - me["xy"][0])
        others = list(opps)
        if striker_xy is not None:
            others.append(striker_xy)
        return self.go(me, (tx, ty), face=face, others=others)

    # ------------------------------------------------------------------ main
    def act(self, view):
        try:
            return self._act(view)
        except Exception:
            try:
                if view["state"].get("phase") == "unit_over":
                    return {"type": "ready"}
            except Exception:
                pass
            return None

    def _act(self, view):
        st = view["state"]
        if st.get("phase") == "unit_over":
            return {"type": "ready"}
        if st.get("phase") != "playing":
            return None
        tr = view["truth"]
        rr = tr["referee"]
        ball = tr["ball"]["pos"][:2]
        bv = tr["ball"]["vel"][:2]
        robots = tr["robots"]
        mine = ["A1", "A2"]
        opps = [tuple(robots[o]["xy"]) for o in ("B1", "B2") if not robots[o]["bench"]]
        avail = [r for r in mine if not robots[r]["bench"] and not robots[r]["fallen"]]
        out = []
        ko = rr.get("kickoff")
        ref = {}
        if rr.get("state") == "pso_kick":
            return self.pso(tr, view)
        their_ko = bool(ko and not ko["in_play"] and ko["team"] != "A")
        if ko and ko["team"] == "A" and not ko["touched_outside"] and hyp(ball[0], ball[1]) < CENTER_R:
            ref["kickoff_touch"] = True
        if not avail:
            return None
        dist = {r: hyp(robots[r]["xy"][0] - ball[0], robots[r]["xy"][1] - ball[1]) for r in avail}

        def cost(r):
            p = robots[r]["xy"]
            behind = 0.0 if p[0] < ball[0] else 0.6  # a robot goal-side of the ball is better placed
            return dist[r] + behind

        s = self.striker if self.striker in avail else None
        best = min(avail, key=lambda r: (cost(r), r))
        if s is None or cost(best) + 0.4 < cost(s):
            s = best
        self.striker = s
        for r in avail:
            me = robots[r]
            if me["kicking"]:
                continue
            mates = [tuple(robots[m]["xy"]) for m in mine if m != r and not robots[m]["bench"]]
            if their_ko:
                cmd = self.wait_cmd(r, me, ball, s, opps)
            elif ko and not ko["in_play"] and r != s:
                cmd = {"type": "stand"}
            elif r == s:
                cmd = self.striker_cmd(r, me, ball, bv, robots, ref, opps, mates)
            else:
                sxy = tuple(robots[s]["xy"]) if s is not None else None
                cmd = self.support_cmd(r, me, ball, bv, robots, ref, opps, sxy)
            if cmd is not None:
                cmd = dict(cmd, entity=r[1])
                if cmd["type"] == "kick" or cmd != self.last.get(r):
                    out.append(cmd)
                    self.last[r] = cmd
        return out or None

    def wait_cmd(self, r, me, ball, s, opps):
        if r == s:
            tgt = (ball[0] - CENTER_R - 0.25, ball[1])
        else:
            tgt = (-3.2, 0.0)
        face = math.atan2(ball[1] - me["xy"][1], ball[0] - me["xy"][0])
        return self.go(me, tgt, face=face, others=opps, avoid_ball=None)

    def pso(self, tr, view):
        so = tr["referee"].get("shootout") or {}
        robots = tr["robots"]
        ball = tr["ball"]["pos"][:2]
        bv = tr["ball"]["vel"][:2]
        out = []
        for r in ("A1", "A2"):
            me = robots[r]
            if me["bench"] or me["fallen"] or me["kicking"]:
                continue
            if so.get("striker") == r:
                cmd = self.striker_cmd(r, me, ball, bv, robots, {}, [tuple(robots[o]["xy"]) for o in ("B1", "B2")], [])
            elif so.get("keeper") == r:
                yb = clip(ball[1] + 0.6 * bv[1] if hyp(*bv) > 0.2 else 0.0, -1.0, 1.0)
                cmd = self.go(me, (-HALF_L + 0.25, yb), face=0.0)
            else:
                cmd = {"type": "stand"}
            cmd = dict(cmd, entity=r[1])
            if cmd["type"] == "kick" or cmd != self.last.get(r):
                out.append(cmd)
                self.last[r] = cmd
        return out or None
