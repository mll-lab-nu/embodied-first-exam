import numpy as np
import torch
from scipy.spatial.transform import Rotation as R

ez = np.array([0.0, 0.0, 1.0])
pad = 0.103


def pose(data):
    a = data.detach().cpu().numpy()
    return a[:3].copy(), R.from_quat(a[[4, 5, 6, 3]])


def limit(x, m):
    return x * min(1.0, m / max(np.linalg.norm(x), 1e-9))


def frame(x, z):
    z = z / np.linalg.norm(z)
    y = np.cross(z, x)
    y /= np.linalg.norm(y)
    return R.from_matrix(np.column_stack((np.cross(y, z), y, z)))


class Work:
    """Feedback policy for two hands sharing the same simulator step."""

    def __init__(self, env):
        self.env = env
        self.art = [env.robot.robots[s].articulation for s in ("left", "right")]
        self.device = self.art[0].data.joint_pos.device
        self.legs = env.scene.legs
        self.prev = np.zeros((2, 6))
        self.bias = np.zeros((2, 6))
        self.spin = [False, False]
        self.homing = [False, False]
        self.monitor = False
        self.targets = [self.hand(i) for i in range(2)]
        self.ready = list(self.targets)
        self.fingers = [0.04, 0.04]

    def hand(self, i):
        return pose(self.art[i].data.body_state_w[0, 8])

    def leg(self, k):
        return pose(self.legs[k].data.root_state_w[0])

    def table(self):
        return pose(self.env.scene.table.data.root_state_w[0])

    def neutral_delta(self, i):
        """Resolve a return to the arm's neutral posture into OSC hand deltas."""
        data = self.art[i].data
        bodies = data.body_state_w[0].detach().cpu().numpy()
        arm = bodies[1:8]
        hand = bodies[8]
        axes = R.from_quat(arm[:, [4, 5, 6, 3]]).as_matrix()[:, :, 2]
        linear_axes = np.cross(axes, hand[:3] - arm[:, :3])
        neutral = np.array([-1.3003, -0.4015, 1.1791, -2.1493, 0.4001, 1.9425, 0.4754])
        joints = data.joint_pos[0, :7].detach().cpu().numpy()
        speeds = data.joint_vel[0, :7].detach().cpu().numpy()
        acceleration = 10.0 * (neutral - joints) - np.sqrt(40.0) * speeds
        v = data.body_lin_vel_w[0, 8].detach().cpu().numpy()
        omega = data.body_ang_vel_w[0, 8].detach().cpu().numpy()
        dp = (acceleration @ linear_axes + 20.0 * v) / 100.0
        dr = (acceleration @ axes + np.sqrt(120.0) * omega) / 30.0
        return limit(dp, 0.22), limit(dr, 1.85)

    def unwind(self, i):
        self.bias[i] = 0
        self.homing[i] = True
        self.fingers[i] = 0.04
        for _ in range(60):
            yield
        self.homing[i] = False
        self.bias[i] = 0
        self.targets[i] = self.hand(i)
        print(
            "neutral config", i, self.art[i].data.joint_pos[0, :7].tolist(), flush=True
        )

    def step(self):
        # Invert the controller action filter so each arm tracks its current target.
        a = np.zeros((2, 8))
        for i, (p, r) in enumerate(self.targets):
            cur, rot = self.hand(i)
            ep = p - cur
            er = (r * rot.inv()).as_rotvec()
            self.bias[i, :3] = limit(self.bias[i, :3] + 0.13 * limit(ep, 0.014), 0.07)
            self.bias[i, 3:] = limit(self.bias[i, 3:] + 0.13 * limit(er, 0.08), 0.65)
            dp = limit(ep * 1.8 + self.bias[i, :3], 0.12)
            dr = limit(er * 2.3 + self.bias[i, 3:], 2.15 if self.spin[i] else 1.0)
            if self.homing[i]:
                dp, dr = self.neutral_delta(i)
            u = np.r_[dp / 0.02, dr / 0.097]
            a[i, :6] = 5 * u - 4 * self.prev[i]
            self.prev[i] = u
            a[i, 6:] = self.fingers[i]
        self.env.step(
            torch.tensor(a.reshape(1, 16), dtype=torch.float32, device=self.device)
        )

    def run(self, *motions):
        # A motion yields once per action. Both arms advance before the shared step.
        completed = {}
        active = list(motions)
        while active:
            waiting = []
            for motion in active:
                try:
                    next(motion)
                    waiting.append(motion)
                except StopIteration as finished:
                    completed[motion] = finished.value
            if waiting:
                self.step()
                if self.monitor and self.env.scene.success().item():
                    break
            active = waiting
        return [completed.get(motion) for motion in motions]

    def move(self, i, tip, r, f, n=35):
        self.targets[i] = (tip - r.apply(ez * pad), r)
        self.fingers[i] = f
        for _ in range(n):
            yield

    def pick(self, i, k, sign=1):
        p, r = self.leg(k)
        axis = r.apply(ez)
        g = frame(sign * axis, -ez)
        point = p + axis * 0.145
        phases = [
            (0.15, 0.04, 30),
            (0.028, 0.04, 12),
            (0.001, 0.04, 12),
            (0.001, 0.0, 8),
            (0.20, 0.0, 24),
        ]
        if k < 2:
            phases = [
                (0.17, 0.04, 45),
                (0.045, 0.04, 20),
                (0.001, 0.04, 18),
                (0.001, 0.0, 12),
                (0.20, 0.0, 30),
            ]
        if k == 3:
            phases = [
                (0.17, 0.04, 40),
                (0.045, 0.04, 18),
                (0.001, 0.04, 18),
                (0.001, 0.0, 10),
                (0.20, 0.0, 26),
            ]
        for h, f, n in phases:
            yield from self.move(i, point + h * ez, g, f, n)
        return self.leg(k)[0][2] > point[2] + 0.10

    def take_top(self, i, k):
        foot, leg = self.leg(k)
        facing = [1, 0, 0] if i == 0 else [-1, 0, 0]
        if k != 2:
            grip = frame(facing, -leg.apply(ez))
            for d, f, n in [(0.388, 0.04, 25), (0.278, 0.04, 15), (0.276, 0.0, 9)]:
                foot, leg = self.leg(k)
                yield from self.move(i, foot + leg.apply(d * ez), grip, f, n)
            return

        # Clear the standing leg before swinging the wrist over its free end.
        grip = frame(facing, -ez)
        wrist, _ = self.hand(i)
        clear = wrist.copy()
        clear[2] = max(wrist[2], foot[2] + 0.475)
        self.targets[i] = (clear, grip)
        self.fingers[i] = 0.04
        for _ in range(20):
            yield
        print("stand clear", np.round(self.leg(k)[1].apply(ez), 3), flush=True)
        for height, count in [(0.375, 22), (0.282, 16)]:
            for _ in range(count):
                foot, leg = self.leg(k)
                axis = leg.apply(ez)
                if axis[2] < 0.8:
                    return
                tip = foot + leg.apply(0.275 * ez) + (height - 0.275) * ez
                self.targets[i] = (tip - grip.apply(ez * pad), grip)
                yield
        self.fingers[i] = 0
        for _ in range(8):
            yield

    def retreat(self, i, d=0.16):
        p, r = self.hand(i)
        self.fingers[i] = 0.04
        for _ in range(5):
            yield
        self.targets[i] = (p - r.apply(ez * d), r)
        for _ in range(16):
            yield

    def thread_top(self, i, k, xy, resume=False):
        """Drive the wrist around the stud, opening the fingers on each return stroke."""
        facing = np.array([1.0, 0, 0]) if i == 0 else np.array([-1.0, 0, 0])
        p, r = self.leg(k)
        hand, grip = self.hand(i)
        length = np.dot(hand - p, r.apply(ez))
        print("top grip height", length, flush=True)

        grasp_offset = grip.inv().apply(hand - (p + r.apply(0.275 * ez)))

        def track(h, yaw, f, n):
            for _ in range(n):
                table, tr = self.table()
                up = tr.apply(ez)
                foot, leg = self.leg(k)
                hand, grip = self.hand(i)
                pos = table + tr.apply([*xy, h])
                desired = tr * R.from_rotvec(ez * yaw) * frame(facing, -ez)
                if f == 0:
                    ax = grip.inv().apply(leg.apply(ez))
                    corr = np.cross(desired.apply(ax), up)
                    if k >= 2:
                        axis_sine = np.linalg.norm(corr)
                        angle = np.arctan2(axis_sine, np.dot(desired.apply(ax), up))
                        corr = corr * (angle / max(axis_sine, 1e-8))
                        desired = R.from_rotvec(limit(corr, 0.85)) * desired
                    else:
                        desired = R.from_rotvec(limit(corr, 0.38)) * desired
                    # Translate the midpoint to the thread axis. Its lever arm
                    # keeps lateral corrections well conditioned after engagement.
                    lever = 0.15 if h < 0.025 else 0.025
                    tracked = foot + leg.apply(lever * ez)
                    displacement = pos + lever * up - tracked
                    if k >= 2:
                        velocity = (
                            self.legs[k].data.root_lin_vel_w[0].detach().cpu().numpy()
                        )
                        displacement = displacement - 0.065 * velocity
                    target = hand + limit(displacement, 0.026 if k == 2 else 0.24)
                    nominal = pos + up * length
                    self.targets[i] = (nominal + limit(target - nominal, 0.09), desired)
                else:
                    self.targets[i] = (
                        pos + 0.275 * up + desired.apply(grasp_offset),
                        desired,
                    )
                if h < 0.026:
                    self.bias[i, :3] *= 0.88
                    self.bias[i, 3:] *= 0.93
                self.fingers[i] = f
                yield
            return self.env.scene.welded[0, k].item()

        approach_yaw = 0.8 - self.table()[1].as_euler("xyz")[2] if k >= 2 else 0.8
        if k >= 2 and not resume:
            # Lift clear before translating the long cantilevered part. Interpolate
            # the wrist pose to keep inertial loads on the fingertip pads small.
            table, tr = self.table()
            goal = table + tr.apply([*xy, 0.083])
            reference = tr * R.from_rotvec(ez * approach_yaw) * frame(facing, -ez)
            local_axis = grip.inv().apply(r.apply(ez))
            correction = np.cross(reference.apply(local_axis), tr.apply(ez))
            destination = R.from_rotvec(limit(correction, 0.22)) * reference
            final_hand = goal + destination.apply(grip.inv().apply(hand - p))
            raised = hand + ez * (0.073 if k == 2 else 0.027)
            for tick in range(14):
                u = (tick + 1) / 14
                u = u * u * (3 - 2 * u)
                self.targets[i] = (hand + u * (raised - hand), grip)
                yield
            arc = (destination * grip.inv()).as_rotvec()
            for tick in range(38):
                u = (tick + 1) / 38
                u = u * u * (3 - 2 * u)
                self.targets[i] = (
                    raised + u * (final_hand - raised),
                    R.from_rotvec(u * arc) * grip,
                )
                yield
            for _ in range(7):
                yield
        if not resume:
            for h, n in [
                (0.083 if k >= 2 else 0.10, 20 if k >= 2 else 38),
                (0.051, 19),
                (0.035, 13),
                (0.028, 12),
                (0.0234, 16),
            ]:
                if (yield from track(h, approach_yaw, 0, n)):
                    return True
                # Finish centring the bore before letting its threads contact the stud.
                for _ in range(12):
                    tb, tr = self.table()
                    fp, fr = self.leg(k)
                    delta = tr.inv().apply(fp - tb) - np.r_[xy, h]
                    tilt = np.linalg.norm(np.cross(fr.apply(ez), tr.apply(ez)))
                    if (
                        h > 0.06
                        or (np.linalg.norm(delta[:2]) < 0.0006 and tilt < 0.008)
                        or h < 0.025
                    ):
                        break
                    yield from track(h, approach_yaw, 0, 4)
                print("align", k, h, np.round(delta, 4), round(tilt, 3), flush=True)
        # Centre the angular sweep in the available range of the wrist joint.
        current_yaw = (self.table()[1].inv() * self.hand(i)[1]).as_euler("xyz")[2] - (
            np.pi if i else 0
        )
        current_yaw = np.arctan2(np.sin(current_yaw), np.cos(current_yaw))
        neutral = current_yaw + float(self.art[i].data.joint_pos[0, 6])
        high = neutral + 2.30
        low = neutral - 2.30
        self.spin[i] = True

        def sweep(goal, h, opening):
            for tick in range(48):
                tr = self.table()[1]
                yaw = (tr.inv() * self.hand(i)[1]).as_euler("xyz")[2] - (
                    np.pi if i else 0
                )
                yaw += np.round((neutral - yaw) / (2 * np.pi)) * 2 * np.pi
                error = goal - yaw
                lead = np.clip(error, -1.12, 1.12)
                if (yield from track(h, yaw + lead, opening, 1)):
                    return True
                if abs(error) < 0.07:
                    break
            return (yield from track(h, goal, opening, 2))

        for cycle in range(18):
            table, tr = self.table()
            foot, leg = self.leg(k)
            current = tr.inv().apply(foot - table)
            print("thread", k, cycle, np.round(current, 4), flush=True)
            if cycle > 0 and (
                leg.apply(ez)[2] < 0.85
                or np.linalg.norm(current[:2] - xy) > 0.045
                or (cycle > 1 and float(self.art[i].data.joint_pos[0, -1]) < 0.008)
            ):
                break
            h = max(0.004, min(0.024, current[2] - 0.0018))
            if (yield from sweep(low, h, 0)):
                self.spin[i] = False
                return True
            table, tr = self.table()
            h = tr.inv().apply(self.leg(k)[0] - table)[2]
            if (yield from track(h, low, 0.024, 3)) or (
                yield from sweep(high, h, 0.024)
            ):
                self.spin[i] = False
                return True
            if (yield from track(h, high, 0, 5)):
                self.spin[i] = False
                return True
        self.spin[i] = False
        return False

    def stand(self, k, xy):
        i = 1
        for h in [0.040, 0.020, 0.014, 0.011]:
            for _ in range(15):
                foot, leg = self.leg(k)
                hand, grip = self.hand(i)
                table, tr = self.table()
                inclin = np.cross(leg.apply(ez), tr.apply(ez))
                centre = table + tr.apply([*xy, h])
                self.targets[i] = (
                    hand + limit(centre - foot, 0.045),
                    R.from_rotvec(limit(inclin, 0.16)) * grip,
                )
                yield
        print("stand before opening", k, np.round(leg.apply(ez), 3), flush=True)
        hand, grip = self.hand(i)
        self.targets[i] = (hand, grip)
        self.bias[i] *= 0.15
        for f, n in [(0.016, 4), (0.020, 5), (0.025, 5), (0.04, 6)]:
            self.fingers[i] = f
            for _ in range(n):
                yield
        print("stand open", k, np.round(self.leg(k)[1].apply(ez), 3), flush=True)
        back = -grip.apply(ez)
        back[2] = 0
        back /= np.linalg.norm(back)
        for j in range(18):
            u = min((j + 1) / 14, 1.0)
            self.targets[i] = (hand + 0.12 * u * back, grip)
            yield
        print("stand withdrawn", k, np.round(self.leg(k)[1].apply(ez), 3), flush=True)

    def present(self, k, receiver):
        # Rotate the horizontal part into the handoff pose over the slab.
        xy = (0.07, 0) if receiver == 0 else (0.09, -0.09)
        if k >= 2:
            table, tr = self.table()
            station = np.array([-0.45 + xy[0], xy[1], table[2]])
            xy = tr.inv().apply(station - table)[:2]
        heading = [-1, 0.25, 0] if receiver == 0 else [-1, 0, 0]
        yield from self.turn_upright(1, k, xy, heading)
        if receiver == 1 and k == 2:
            yield from self.stand(k, xy)
        elif receiver == 1:
            for h in [0.038, 0.011]:
                for _ in range(15):
                    foot, leg = self.leg(k)
                    hand, grip = self.hand(1)
                    tb, tr = self.table()
                    pt = tb + tr.apply([*xy, h])
                    tilt = np.cross(leg.apply(ez), tr.apply(ez))
                    self.targets[1] = (
                        hand + limit(pt - foot, 0.05),
                        R.from_rotvec(limit(tilt, 0.25)) * grip,
                    )
                    yield
            yield from self.retreat(1)
        yield from self.take_top(receiver, k)
        if receiver == 0:
            yield from self.retreat(1)

    def turn_upright(self, i, k, xy, heading):
        """Raise the leg vertically in the shared workspace for the top grasp."""
        hand, grip = self.hand(i)
        foot, leg = self.leg(k)
        shaft = grip.inv().apply(leg.apply(ez))
        along = 1 if shaft[0] > 0 else -1
        ref = frame(along * ez, np.array(heading, dtype=float))
        if k >= 2:
            ref = self.table()[1].inv() * ref
        h = 0.07
        for t in range(90):
            table, tr = self.table()
            foot, leg = self.leg(k)
            hand, grip = self.hand(i)
            desired = tr * ref
            # Compensate small shifts of the shaft between the pads.
            ax = grip.inv().apply(leg.apply(ez))
            tilt = np.cross(desired.apply(ax), tr.apply(ez))
            desired = R.from_rotvec(limit(tilt, 0.85)) * desired
            centre = table + tr.apply([*xy, h])
            self.targets[i] = (hand + limit(centre - foot, 0.25), desired)
            yield
            if (
                t >= 27
                and np.linalg.norm(centre - foot) < 0.008
                and leg.apply(ez)[2] > 0.994
            ):
                break
        print("upright", k, np.round(foot, 4), np.round(leg.apply(ez), 3), flush=True)

    def acquire(self, k, receiver):
        for attempt in range(3):
            if (yield from self.pick(1, k, sign=-1 if k >= 2 else 1)):
                break
        else:
            print("pick failed", k, flush=True)
            return False
        yield from self.present(k, receiver)
        p, r = self.leg(k)
        hp, hr = self.hand(receiver)
        grasp_distance = np.linalg.norm(
            p + r.apply(0.275 * ez) - hp - hr.apply(pad * ez)
        )
        print("top grasp", k, round(grasp_distance, 3), flush=True)
        if grasp_distance < 0.045 and r.apply(ez)[2] > 0.85:
            return True
        if k == 2:
            self.fingers[receiver] = 0.04
            hand, rot = self.hand(receiver)
            self.targets[receiver] = (hand + 0.105 * ez, rot)
            for _ in range(16):
                yield
            # Return above the bench before turning the unloaded arm away from its limits.
            self.targets[receiver] = self.ready[receiver]
            for _ in range(30):
                yield
            yield from self.unwind(receiver)
            foot, leg = self.leg(k)
            axis = leg.apply(ez)
            if axis[2] < 0.70:
                radial = foot + axis * 0.145 - np.array([0.25, -0.25, 0.994])
                sign = 1 if np.dot(radial[:2], axis[:2]) > 0 else -1
                if not (yield from self.pick(receiver, k, sign=sign)):
                    return False
                yield from self.present(k, receiver)
            else:
                yield from self.take_top(receiver, k)
            foot, leg = self.leg(k)
            hand, rot = self.hand(receiver)
            return (
                np.linalg.norm(
                    foot + leg.apply(0.275 * ez) - hand - rot.apply(pad * ez)
                )
                < 0.038
            )
        return False

    def install(self, i, k, xy, home, acquire=False):
        if acquire and not (yield from self.acquire(k, i)):
            self.targets[i] = home[i]
            return
        ok = yield from self.thread_top(i, k, xy)
        print("seated", k, ok, flush=True)
        yield from self.retreat(i)
        self.targets[i] = home[i]
        for _ in range(12):
            yield

    def slide(self):
        """Push off-centre on the edge to bring the two far studs forward."""
        i = 0
        p, r = self.table()
        down = frame([1, 0, 0], -ez)

        def tip(x, y, z):
            return p + r.apply([x, y, z])

        yield from self.move(i, tip(0.165, 0.318, 0.12), down, 0.005, 30)
        yield from self.move(i, tip(0.165, 0.317, -0.021), down, 0.005, 22)
        for t in range(115):
            table, tr = self.table()
            if (table + tr.apply([0.25, 0.25, 0]))[1] < 0.075:
                break
            target = table + tr.apply([0.165, 0.255, -0.021])
            self.targets[i] = (target - down.apply(ez * pad), down)
            yield
        print("slid", t, self.table()[0], self.table()[1].as_euler("xyz"), flush=True)
        hp, _ = self.hand(i)
        self.targets[i] = (hp + 0.16 * ez, down)
        for _ in range(15):
            yield

    def snug(self, i, k):
        """Apply axial pressure with closed pads to settle the locked connection."""
        facing = [1, 0, 0] if i == 0 else [-1, 0, 0]
        grip = frame(facing, -ez)
        foot, leg = self.leg(k)
        top = foot + leg.apply(0.290 * ez)
        yield from self.move(i, top + ez * 0.055, grip, 0.005, 26)
        for depth in [0.01, -0.004, -0.014, -0.026]:
            yield from self.move(i, top + ez * depth, grip, 0.005, 10)

    def finish(self):
        if not self.env.scene.welded.all().item():
            return
        # A locked joint can still settle slightly when the gripper withdraws.
        # Hold the offending connections under load while checking the assembled pose.
        for _ in range(4):
            seated = self.env.scene.seated()[0].tolist()
            if all(seated):
                return
            motions = []
            for i, legs in enumerate([(0, 3), (1, 2)]):
                k = next((k for k in legs if not seated[k]), None)
                if k is not None:
                    motions.append(self.snug(i, k))
            self.run(*motions)


def solve(env):
    w = Work(env)
    home = list(w.targets)
    for left_leg, right_leg, y in [(0, 1, -0.25), (3, 2, 0.25)]:
        if left_leg == 3:
            # Turn the free slab on the bench to bring both remaining studs
            # inside the wrists' working ranges.
            w.run(w.slide())
            w.targets[0] = home[0]
        (left_ready,) = w.run(w.acquire(left_leg, 0))
        w.targets[1] = home[1]
        installs = []
        if left_ready:
            installs.append(w.install(0, left_leg, (-0.25, y), home))
        installs.append(w.install(1, right_leg, (0.25, y), home, acquire=True))
        w.monitor = y > 0
        w.run(*installs)
        if env.scene.success().item():
            return
    w.finish()
