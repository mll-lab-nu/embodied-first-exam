import numpy as np
import torch
from scipy.spatial.transform import Rotation as R

V = np.array
Z = V([0.0, 0.0, 1.0])
down = R.from_euler("x", 180, degrees=True)


def ar(t):
    return t.detach().cpu().numpy()[0].copy()


def rot(q):
    return R.from_quat(q[[1, 2, 3, 0]])


def cap(v, n):
    return v * min(1, n / max(1e-10, np.linalg.norm(v)))


class Policy:
    def __init__(self, e):
        self.e = e
        self.s = e.scene
        self.arts = [e.robot.robots[k].articulation for k in ("left", "right")]
        self.ds = [a.data for a in self.arts]
        self.g = [0.04, 0.04]
        self.targets = [self.pose(i) for i in range(2)]
        self.bias = np.zeros((2, 6))
        self.n = 0
        self.device = self.ds[0].joint_pos.device

    def pose(self, i):
        t = ar(self.ds[i].body_state_w)[8]
        r = rot(t[3:7])
        return t[:3] + r.apply(0.103 * Z), r

    def center(self):
        return ar(self.s.syringe.data.root_pos_w)

    def tip(self):
        return ar(self.s.tip_pos())

    def axis(self):
        return ar(self.s.barrel_axis())

    def step(self):
        action = []
        for i, (p, r) in enumerate(self.targets):
            state = ar(self.ds[i].body_state_w)[8]
            cr = rot(state[3:7])
            cur = state[:3] + cr.apply(0.103 * Z)
            ep = p - cur + (cr.apply(Z) - r.apply(Z)) * 0.103
            er = (r * cr.inv()).as_rotvec()
            err = np.r_[ep, er]
            self.bias[i] += np.clip(err, -0.025, 0.025) * 0.075
            self.bias[i] = np.clip(
                self.bias[i], [-0.08] * 3 + [-0.45] * 3, [0.08] * 3 + [0.45] * 3
            )
            precise = hasattr(self, "upr")
            pd = ep * 1.3 - (0.115 * state[7:10] if precise else 0.0)
            rd = er * (3.3 if precise else 1.8) - (
                0.21 * state[10:13] if precise else 0.0
            )
            loaded = i == 0 and hasattr(self, "rpush")
            if loaded:
                rd = 8.5 * er - 1.75 * state[10:13]
            action.extend(
                np.r_[
                    cap(pd, 0.095) + self.bias[i, :3],
                    cap(rd, 2.4 if loaded else (1.25 if precise else 0.9))
                    + self.bias[i, 3:],
                ]
                / np.r_[[0.02] * 3, [0.097] * 3]
            )
            action.extend([self.g[i]] * 2)
        act = torch.tensor([action], dtype=torch.float32)
        self.e.step(act.to(self.device))
        self.n += 1

    def run(self, n):
        for _ in range(n):
            self.step()

    def report(self, tag):
        print(
            tag,
            self.n,
            "L",
            self.pose(0)[0].round(3),
            "R",
            self.pose(1)[0].round(3),
            "ctr",
            self.center().round(3),
            "axis",
            self.axis().round(3),
            "travel",
            ar(self.s.travel()),
            "liq",
            ar(self.s.liquid()),
            "doses",
            ar(self.s.doses()),
            flush=True,
        )

    def move(self, i, p, r, n=32):
        self.targets[i] = (V(p), r)
        self.run(n)

    def pickup(self):
        self.run(12)
        c = self.center() + 0.043 * self.axis()
        r = R.from_euler("y", 32, degrees=True) * down
        self.move(0, c + 0.13 * Z, r, 42)
        for h in np.linspace(0.13, 0.001, 44):
            self.move(0, c + h * Z, r, 1)
        self.run(10)
        self.g[0] = 0.022
        self.run(15)
        for h in np.linspace(0.001, 0.18, 50):
            self.move(0, c + h * Z, r, 1)
        self.report("lift")
        self.g[0] = 0.026
        for j, t in enumerate(np.linspace(0, 1, 65)):
            r = R.from_euler("y", 32 - 90 * t, degrees=True) * down
            self.move(0, (c + 0.18 * Z) * (1 - t) + V([0.075, -0.076, 1.055]) * t, r, 1)
        self.run(35)
        self.report("upright")

    def reservoir(self):
        return ar(self.s.reservoir.data.root_pos_w) + 0.025 * Z

    def plate(self):
        return ar(self.s.plunger_top_w()) - 0.0075 * self.axis()

    def orient(self):
        p, r = self.pose(0)
        a = self.axis()
        cross = np.cross(a, Z)
        ang = np.arctan2(np.linalg.norm(cross), np.dot(a, Z))
        self.upr = R.from_rotvec(cross * ang / max(np.linalg.norm(cross), 1e-8)) * r
        self.off = r.inv().apply(p - self.tip())
        self.rhome = self.targets[1][1]
        self.mouth = self.reservoir() + 0.004 * Z

    def hold(self, p):
        # The nozzle, wrist and finger contact form a single rigid grasp.
        # Convert the desired nozzle position back to the commanded finger frame.
        self.targets[0] = p + self.upr.apply(self.off), self.upr

    def adjust(self, p):
        # Take up small shifts of the barrel within the pads.
        pc, r = self.pose(0)
        self.off = 0.96 * self.off + 0.04 * r.inv().apply(pc - self.tip())
        self.hold(p)

    def settle(self):
        self.orient()
        p0 = self.tip()
        over = self.mouth + 0.07 * Z
        for t in np.linspace(0, 1, 65):
            self.hold((1 - t) * p0 + t * over)
            self.step()
        for t in np.linspace(0, 1, 55):
            self.adjust(over * (1 - t) + self.mouth * t)
            self.step()
        for j in range(75):
            self.adjust(self.mouth)
            self.step()
        self.report("settled reservoir")

    def station(self, p):
        self.correction = np.zeros(3)
        self.mouth = p.copy()
        self.last_tip = self.tip()

    def trim(self):
        tip = self.tip()
        err = self.mouth - tip
        self.fine = 0.55 * err - 2.6 * (tip - self.last_tip)
        self.last_tip = tip
        self.correction = np.clip(
            self.correction + 0.016 * np.clip(err, -0.016, 0.016), -0.045, 0.045
        )

    def tick(self, right=None):
        self.trim()
        self.adjust(self.mouth + self.correction + self.fine)
        if right is not None:
            self.targets[1] = (right + self.correction, self.rhome)
        self.step()

    def grasp_plate(self):
        self.station(self.mouth)
        for j in range(45):
            self.tick()
        for j in range(100):
            # Track the actual plate during approach while the barrel hand settles.
            self.targets[1] = (
                self.plate() + max(0, 0.085 - 0.0013 * max(0, j - 25)) * Z,
                self.rhome,
            )
            self.tick()
        self.g[1] = 0.019
        pos = self.pose(1)[0] - self.correction
        for j in range(30):
            self.tick(pos)
        self.zero = (
            self.pose(1)[0] - self.correction - self.axis() * float(ar(self.s.travel()))
        )
        self.pull_axis = self.axis()

    def stroke(self):
        for j in range(35):
            self.tick(self.zero - 0.004 * self.pull_axis)
        self.report("zero")
        x = -0.002
        for j in range(300):
            if bool(ar(self.s.seated_reservoir())):
                x = min(0.135, x + 0.001)
            self.tick(self.zero + x * self.pull_axis)
            if j % 40 == 39:
                self.report("pull")
            if bool(ar(self.s.drawn())) and float(ar(self.s.travel())) > 0.118:
                break
            if x >= 0.135 and j > 180:
                break
        self.report("end pull")

    def retract(self):
        self.g[1] = 0.04
        start = self.pose(1)[0] - self.correction
        for j in range(22):
            self.tick(start)
        for j in range(36):
            self.tick(start + min(0.10, 0.004 * j) * Z)
        self.prepare_pusher()

    def prepare_pusher(self):
        self.rpush = (
            R.from_euler("z", -20, degrees=True)
            * R.from_euler("x", -65, degrees=True)
            * self.rhome
        )
        p0, r0 = self.pose(1)
        rv = (self.rpush * r0.inv()).as_rotvec()
        for t in np.linspace(0, 1, 50):
            self.targets[1] = (
                (1 - t) * p0 + t * V([0.27, 0.035, 1.32]),
                R.from_rotvec(t * rv) * r0,
            )
            self.tick()

    def carry(self, where):
        start = self.tip()
        # Lift above the rack before crossing its rim.
        high = max(start[2], where[2]) + 0.035
        via = V([start[0], start[1], high])
        above = V([where[0], where[1], high])
        for a, b in [(start, via), (via, above), (above, where)]:
            for t in np.linspace(0, 1, max(16, int(np.linalg.norm(b - a) / 0.003))):
                self.adjust(a + (b - a) * t)
                self.step()
        self.station(where)
        for j in range(65):
            self.tick()

    def dose(self, i):
        where = ar(self.s.well_mouths())[i] + 0.004 * Z
        self.carry(where)
        self.report("at tube " + str(i))
        self.g[1] = 0.0
        for j in range(70):
            above = max(0.028, 0.055 - 0.0009 * max(0, j - 24))
            self.targets[1] = self.plate() + above * Z, self.rpush
            self.tick()
        height = self.plate()[2] + 0.028
        for j in range(400):
            d = ar(self.s.doses())[i]
            if d >= 0.286:
                break
            if bool(ar(self.s.seated_well())[i]):
                height -= 0.0006
            target = self.plate().copy()
            target[2] = max(height, self.mouth[2] + 0.28)
            self.targets[1] = target, self.rpush
            self.tick()
            if j % 80 == 79:
                self.report("press " + str(i))
        start = self.pose(1)[0]
        for j in range(38):
            self.targets[1] = start + min(0.055, 0.002 * j) * Z, self.rpush
            self.tick()
        self.report("dosed " + str(i))

    def park(self):
        self.targets[1] = V([0.31, 0.075, 1.35]), self.rpush
        current = self.pose(0)[0]
        high = current + 0.06 * Z
        clear = V([-0.018, -0.092, high[2]])
        dest = V([-0.018, -0.092, 1.01])
        for start, end, steps in [
            (current, high, 28),
            (high, clear, 70),
            (clear, dest, 65),
        ]:
            for t in np.linspace(0, 1, steps):
                self.move(0, (1 - t) * start + t * end, self.upr, 1)
        rstart = self.upr
        rfinal = R.from_euler("y", 32, degrees=True) * down
        rv = (rfinal * rstart.inv()).as_rotvec()
        for t in np.linspace(0, 1, 65):
            self.move(0, dest, R.from_rotvec(t * rv) * rstart, 1)
        start = self.pose(0)[0]
        resting = V([-0.06, -0.096, 0.79]) + start - self.center()
        for t in np.linspace(0, 1, 80):
            self.move(0, (1 - t) * start + t * resting, rfinal, 1)
        self.run(15)
        self.g[0] = 0.04
        self.run(20)
        for h in np.linspace(0, 0.12, 35):
            self.move(0, resting + h * Z, rfinal, 1)
        self.report("parked")

    def perform(self):
        self.pickup()
        self.settle()
        self.grasp_plate()
        self.stroke()
        if not bool(ar(self.s.drawn())):
            for t in np.linspace(float(ar(self.s.travel())), -0.003, 100):
                self.tick(self.zero + t * self.pull_axis)
            self.stroke()
        self.retract()
        for i in [2, 1, 0]:
            self.dose(i)
        self.park()


def solve(env):
    Policy(env).perform()
