import os
import sys

os.environ["OPENBLAS_NUM_THREADS"] = "1"
import numpy as np
from tools.fullsim.session import ROOT

sys.path.insert(0, str(ROOT / "sports/tabletennis/sim"))
from rally import BallModel


def unit(a):
    return a / np.linalg.norm(a)


def spin_world(truth):
    q = truth["qpos"][3:7]
    w = np.array(truth["ball_spin"])
    return w + 2 * np.cross(q[1:], np.cross(q[1:], w) + q[0] * w)


def scatter(seed, index, normal):
    """Apply the public stroke planner's seeded execution scatter."""
    rng = np.random.default_rng([seed, 11, index])
    displacement = rng.normal(0, 0.01, 3)
    axis = unit(np.cross(normal, rng.normal(size=3)))
    angle = np.radians(rng.normal(0, 1.5))
    n = normal * np.cos(angle) + np.cross(axis, normal) * np.sin(angle)
    return displacement, n, 1 + rng.normal(0, 0.05)


class Policy:
    def __init__(self):
        self.ball = BallModel()
        self.last = None
        self.receives = 0
        self.toss_request = None
        self.delay = 0
        self.sbase = [0.45, -2.03]

    def stroke(self, index, pos, n, vel, steps, base, reference=None):
        # The service was calibrated with the physical stroke of the first leg.
        # Preserve that stroke as the planner's leg-dependent scatter changes.
        if reference is not None:
            shift, n, amp = scatter(34, reference, n)
            pos, vel = pos + shift, vel * amp
        # Invert the small rotation about its normal-dependent axis.
        cmd_n = n
        for _ in range(4):
            delta, actual, scale = scatter(34, index, cmd_n)
            cmd_n = unit(cmd_n + n - actual)
        return dict(
            type="act",
            pos=(pos - delta).tolist(),
            normal=cmd_n.tolist(),
            vel=(vel / scale).tolist(),
            t=max(1, int(steps) - self.delay) * 0.01,
            base=base,
        )

    def receive(self, truth, P, V):
        # Meet the ball shortly after its bounce, close to the ready position.
        ids = np.arange(9, len(P), 10)
        good = ids[(P[ids, 1] < -0.68) & (P[ids, 1] > -2.0) & (P[ids, 2] > 0.08)]
        if not len(good):
            return None
        # Require a bounce on our court before interception.
        bounced = np.flatnonzero((P[:, 1] < 0) & (V[:, 2] > 0) & (P[:, 2] < 0.04))
        if len(bounced):
            good = good[good > bounced[0]]
            impacts = np.flatnonzero((V[:-1, 2] < 0) & (V[1:, 2] > 0) & (P[:-1, 1] < 0))
            if len(impacts) > 1:
                good = good[good < impacts[1]]
        if not len(good):
            return None
        opponent_serve = truth["leg"]["kind"] == "serve"
        slow_serve = opponent_serve and abs(V[good[0], 1]) < 1.5
        ideal_y = (-0.84 if slow_serve else -0.90) if opponent_serve else -1.23
        i = good[np.argmin((P[good, 1] - ideal_y) ** 2 + 2 * (P[good, 2] - 0.29) ** 2)]
        p, v = P[i], V[i]
        if opponent_serve or abs(truth["opponent_x"]) < 0.18:
            target_x = -0.57 if p[0] < 0 else 0.57
        else:
            target_x = -0.60 if truth["opponent_x"] > 0 else 0.60
        # Approximate the outgoing flight to a wide landing point. Resolve
        # the required change in velocity along the paddle normal.
        flight = 0.42
        desired = np.array(
            [
                (target_x - p[0]) / flight * 1.11,
                (0.75 - p[1]) / flight * 1.11,
                (0.02 - p[2]) / flight + 5.15 * flight,
            ]
        )
        n = unit(desired - v)
        if slow_serve:
            n = unit(n + np.array([0.0, 0.0, 0.16]))
        elif not opponent_serve:
            n = unit(n + np.array([0.0, 0.0, 0.07]))
        vel = n * ((desired + 0.8 * v) @ n / 1.8)
        base = [float(np.clip(p[0], -1, 1)), float(np.clip(p[1] - 0.48, -2.4, -1.5))]
        return self.stroke(self.receives, p - 0.0275 * n, n, vel, (i + 1) // 10, base)

    def act(self, view):
        s, tr = view["state"], view["truth"]
        if s["phase"] == "unit_over":
            return {"type": "ready"}
        leg = tr["leg"]
        k = tr["k"]
        if leg["kind"] == "our_serve" and leg["state"] == "waiting":
            if np.linalg.norm(np.array(s["base_rest"]) - self.sbase) > 0.01:
                return dict(type="move", base=self.sbase)
            if (
                k >= leg["open"] + 5
                and np.linalg.norm(np.array(tr["q"][:2]) - self.sbase) < 0.005
            ):
                self.toss_request = k
                return dict(type="toss", pos=[0.45, -1.41, 0.41], height=0.5)
            return None
        key = (leg["point"], leg["launch"], leg["kind"])
        if key == self.last:
            return None
        if leg["state"] == "toss":
            toss_k = leg["toss"]["k"]
            if self.toss_request is not None:
                self.delay = int(np.clip(toss_k - self.toss_request, 0, 2))
            steps = toss_k + 68 - k
            if steps < 1:
                return None
            P = self.ball.rollout(
                tr["ball_pos"], tr["ball_vel"], spin_world(tr), steps * 10
            )[0]
            n = unit(np.array([0.08, 1, 0.54]))
            self.last = key
            return self.stroke(
                self.receives,
                P[-1] - 0.024 * n,
                n,
                np.array([0.256, 3.2, 0]),
                steps,
                self.sbase,
                reference=0,
            )
        if (
            leg["state"] == "incoming"
            and k >= leg["launch"]
            and tr["ball_vel"][1] < -0.5
        ):
            P, V, _, _ = self.ball.rollout(
                tr["ball_pos"], tr["ball_vel"], spin_world(tr), 1700
            )
            cmd = self.receive(tr, P, V)
            self.last = key
            self.receives += 1
            return cmd
        return None


def make_policy(config):
    return Policy()
