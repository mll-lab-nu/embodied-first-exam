import math
import numpy as np

STANCE = np.array([-0.2, 0.0, 0.0, 0.4, -0.25, 0.0] * 2)


class Gait:
    def __init__(self, path):
        z = np.load(path)
        self.mean, self.std, self.eps = (np.asarray(z[k], np.float64) for k in ("mean", "std", "eps"))
        n = sum(1 for k in z.files if k.startswith("w"))
        self.W = [np.asarray(z[f"w{i}"], np.float64) for i in range(n)]
        self.b = [np.asarray(z[f"b{i}"], np.float64) for i in range(n)]
        self.scale = float(z["action_scale"])
        self.hz = float(z["gait_hz"])
        self.dec = int(z["dec"]) if "dec" in z.files else 1

    def __call__(self, x):
        x = (np.asarray(x, np.float64) - self.mean) / (self.std + self.eps)
        for i, (W, b) in enumerate(zip(self.W, self.b)):
            x = x @ W + b
            if i < len(self.W) - 1:
                x = np.where(x > 0, x, np.expm1(np.minimum(x, 0)))
        return x


def rot_inv(q, v):
    w, x = q[0], np.asarray(q[1:], float)
    t = 2.0 * np.cross(x, v)
    return v - w * t + np.cross(x, t)


class Walker:
    """one robot's gait state"""
    def __init__(self, gait):
        self.g = gait
        self.reset()

    def reset(self):
        self.phase = 0.0
        self.act = np.zeros(12)
        self.k = None

    def step(self, rs, cmd, k=None):
        """rs: the robot's state dict from view['state']['robots'][n]; cmd: [vx, vy, wz] body frame"""
        if k is not None:
            if self.k is not None:
                self.phase = math.fmod(self.phase + self.g.hz * 0.02 * max(0, min(k - self.k, 10)), 1.0)
            self.k = k
        q = np.asarray(rs["trunk_quat"], float)
        g = rot_inv(q, np.array([0.0, 0.0, -1.0]))
        wb = np.asarray(rs["gyro"], float)
        ph = 2 * math.pi * self.phase
        obs = np.concatenate([g, 0.25 * wb, np.asarray(cmd, float), np.asarray(rs["joint_pos"], float) - STANCE,
                              0.05 * np.asarray(rs["joint_vel"], float), self.act, [math.sin(ph), math.cos(ph)]])
        a = np.clip(self.g(obs), -1.0, 1.0)
        self.act = a
        if k is None:
            self.phase = math.fmod(self.phase + self.g.hz * 0.02, 1.0)
        return [float(x) for x in STANCE + self.g.scale * a]
