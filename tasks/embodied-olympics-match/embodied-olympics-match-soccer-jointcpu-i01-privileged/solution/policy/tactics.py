"""Team positioning and ball pursuit using the public simulator's low-level locomotion weights."""

import math
from pathlib import Path

import numpy as np


def unit(v):
    return v / max(1e-8, np.linalg.norm(v))


def clip(a, m):
    return min(m, max(-m, a))


STANCE = np.array([-0.2, 0, 0, 0.4, -0.25, 0] * 2)


class Policy:
    def __init__(self):
        with np.load(Path(__file__).with_name("gait.npz")) as z:
            self.mean = z["mean"].astype(float)
            self.den = z["std"].astype(float) + z["eps"]
            self.layers = [
                (z["w%d" % i].astype(float), z["b%d" % i].astype(float))
                for i in range(sum(k.startswith("w") for k in z.files))
            ]
            self.scale = float(z["action_scale"])
            self.hz = float(z["gait_hz"])
        self.phase = [0.0, 0.0]
        self.last = np.zeros((2, 12))
        self.lead = 0
        self.speed = 0.94
        self.cover = 1.9
        self.aim = 0.60
        self.leadtime = 0.24
        self.approach = 0.35

    def act(self, view):
        st, tr = view["state"], view["truth"]
        if st["phase"] == "unit_over":
            self.last.fill(0.0)
            self.phase = [0.0, 0.0]
            return {"type": "ready"}
        ref = st["referee"]
        q = np.asarray(tr["qpos"])
        dq = np.asarray(tr["qvel"])
        b = np.array(tr["ball"][:2])
        bv = np.array(tr["ball_v"][:2])
        ball = np.clip(b + bv * self.leadtime, [-4.95, -3.45], [4.95, 3.45])
        rob = tr["robots"]
        states = [rob["us1"], rob["us2"]]
        pos = [np.array([r["x"], r["y"]]) for r in states]
        cost = [
            np.linalg.norm(ball - p) + max(0, p[0] - ball[0]) * 0.9 + 100 * (r["fallen"] or r["bench"])
            for r, p in zip(states, pos)
        ]
        if cost[1 - self.lead] + 0.55 < cost[self.lead]:
            self.lead = 1 - self.lead
        aim_y = clip(ball[1] * self.aim, 0.83)
        fwd = unit(np.array([5.15, aim_y]) - ball)
        left = np.array([-fwd[1], fwd[0]])
        cmds = []
        for i, (p, r) in enumerate(zip(pos, states)):
            name = str(i + 1)
            if r["fallen"] or r["bench"] or st["robots"][name].get("held_s", 0) > 0:
                self.phase[i] = 0.0
                self.last[i].fill(0.0)
                continue
            yaw = r["yaw"]
            rel = ball - p
            face = math.atan2(rel[1], rel[0])
            ko, fk = ref.get("kickoff"), ref.get("free_kick")
            blocked = any(a and not a["ours"] and not a["ball_in_play"] for a in (ko, fk))
            shoot = ref.get("shootout", {}).get("current") or {}
            speed = self.speed
            if blocked:
                target = ball + unit(np.array([-5.0, 0]) - ball) * (1.53 if i == self.lead else 3)
                if fk and fk["kind"] == "goal_kick":
                    target[0] = min(2.55, target[0])
            elif shoot.get("keeper") == "us" + name:
                target = np.array([-4.66, clip(b[1] + 0.25 * bv[1], 1.02)])
            elif i == self.lead or shoot.get("striker") == "us" + name:
                along, lateral = rel @ fwd, rel @ left
                if along > 0.02 and abs(lateral) < 0.25 + 0.13 * along:
                    target = ball + fwd * 0.83 - left * clip(lateral * 0.05, 0.10)
                elif along < 0.18 and np.linalg.norm(rel) < 1.2:
                    target = ball - fwd * 0.5 - math.copysign(0.52, lateral) * left
                else:
                    target = ball - fwd * self.approach
                if np.linalg.norm(rel) < 1.35:
                    face = math.atan2(fwd[1], fwd[0])
            else:
                target = ball + self.cover * unit(np.array([-5.0, 0]) - ball)
                target[0] = max(-4.52, target[0])
            target = np.clip(target, [-4.78, -3.24], [5.12 if abs(target[1]) < 1.12 else 4.80, 3.24])
            v = (target - p) * 3.6
            v *= min(1.0, speed / max(0.001, np.linalg.norm(v)))
            cs, sn = math.cos(yaw), math.sin(yaw)
            cmd = [
                max(-0.8, min(1.6, cs * v[0] + sn * v[1])),
                clip(-sn * v[0] + cs * v[1], 0.7),
                clip(2.8 * ((face - yaw + math.pi) % (2 * math.pi) - math.pi), 1.6),
            ]
            iq, iv = 7 + 19 * i, 6 + 18 * i
            w, x, y, z = q[iq + 3 : iq + 7]
            g = [2 * (w * y - x * z), -2 * (w * x + y * z), 2 * (x * x + y * y) - 1]
            ph = self.phase[i] * 2 * math.pi
            obs = np.concatenate(
                [
                    g,
                    0.25 * dq[iv + 3 : iv + 6],
                    cmd,
                    q[iq + 7 : iq + 19] - STANCE,
                    0.05 * dq[iv + 6 : iv + 18],
                    self.last[i],
                    [math.sin(ph), math.cos(ph)],
                ]
            )
            h = (obs - self.mean) / self.den
            for n, (W, bias) in enumerate(self.layers):
                h = h @ W + bias
                if n + 1 < len(self.layers):
                    h = np.maximum(h, 0) + np.expm1(np.minimum(h, 0))
            self.last[i] = np.clip(h, -1, 1)
            self.phase[i] = (self.phase[i] + 0.02 * self.hz) % 1
            cmds.append(dict(type="joints", entity=name, q=(STANCE + self.scale * self.last[i]).tolist()))
        return cmds
