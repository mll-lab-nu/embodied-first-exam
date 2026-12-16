"""Own prediction models: the ball's flight (ball-only copy of the scene) and the ball-blade contact."""
from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import mujoco as mj

HERE = Path(__file__).resolve().parent
SCENE = HERE / "tt_scene.xml"
os.environ.setdefault("RO_ROBOT_XML", str(HERE / "robot_only.xml"))
BALL_R = 0.02
BLADE_HALF = 0.0075
NET_Z = 0.1525


def _scene_root(with_blade: bool):
    tree = ET.parse(SCENE)
    root = tree.getroot()
    wb = root.find("worldbody")
    for b in list(wb):
        if b.tag == "body" and b.get("name") == "base":
            wb.remove(b)
    for el in root.findall("actuator"):
        root.remove(el)
    con = root.find("contact")
    for el in list(con):
        if el.tag == "exclude" or (el.tag == "pair" and (el.get("name") or "").startswith("selfcol")):
            con.remove(el)
        elif el.tag == "pair" and el.get("geom2") == "paddle_blade" and not with_blade:
            con.remove(el)
    root.find("compiler").set("meshdir", str((HERE / "assets").resolve()))
    if with_blade:
        b = ET.SubElement(wb, "body", name="blade", pos="0 -3 1", gravcomp="1")
        ET.SubElement(b, "freejoint", name="blade")
        ET.SubElement(b, "geom", name="paddle_blade", type="box", size="0.0075 0.075 0.075", mass="200",
                      contype="0", conaffinity="0")
    return ET.tostring(root, encoding="unicode")


class BallModel:
    def __init__(self):
        self.m = mj.MjModel.from_xml_string(_scene_root(False))
        self.d = mj.MjData(self.m)
        self.tg = mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_GEOM, "geom_table")
        self.ng = mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_GEOM, "geom_net")

    def set(self, qpos7, qvel6):
        mj.mj_resetData(self.m, self.d)
        self.d.qpos[0:7] = qpos7
        self.d.qvel[0:6] = qvel6
        mj.mj_forward(self.m, self.d)

    def rollout(self, qpos7, qvel6, n, stop=None):
        """n 1 ms steps; returns P (n,3), V (n,3), events [(i, kind, pos)]."""
        self.set(qpos7, qvel6)
        m, d = self.m, self.d
        P = np.zeros((n, 3)); V = np.zeros((n, 3))
        self.Q = np.zeros((n, 7)); self.QV = np.zeros((n, 6))
        ev = []
        prev = False
        prevn = False
        for i in range(n):
            mj.mj_step(m, d)
            P[i] = d.qpos[0:3]; V[i] = d.qvel[0:3]
            self.Q[i] = d.qpos[0:7]; self.QV[i] = d.qvel[0:6]
            cur = False; curn = False
            for c in range(d.ncon):
                g1, g2 = d.contact[c].geom1, d.contact[c].geom2
                if g1 == self.tg or g2 == self.tg:
                    cur = True
                if g1 == self.ng or g2 == self.ng:
                    curn = True
            if cur and not prev:
                ev.append((i, "table", P[i].copy()))
            if curn and not prevn:
                ev.append((i, "net", P[i].copy()))
            prev, prevn = cur, curn
            if stop is not None and stop(i, P[i], V[i]):
                return P[:i + 1], V[:i + 1], ev
            if P[i, 2] < -0.2:
                return P[:i + 1], V[:i + 1], ev
        return P, V, ev

    def state(self):
        return self.d.qpos[0:7].copy(), self.d.qvel[0:6].copy()


class ContactModel:
    """The ball meeting a heavy blade moving at constant velocity (no rotation)."""

    def __init__(self):
        self.m = mj.MjModel.from_xml_string(_scene_root(True))
        self.d = mj.MjData(self.m)
        self.bg = mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_GEOM, "paddle_blade")
        j = mj.mj_name2id(self.m, mj.mjtObj.mjOBJ_JOINT, "blade")
        self.bq = self.m.jnt_qposadr[j]
        self.bv = self.m.jnt_dofadr[j]

    def hit(self, ball_q, ball_v, blade_pos, blade_R, blade_vel, n_steps=25):
        """ball state at t0 and blade centre / rotation / velocity at t0. Returns (ball qpos7, qvel6) after n_steps
        (1 ms) and whether it touched."""
        m, d = self.m, self.d
        mj.mj_resetData(m, d)
        d.qpos[0:7] = ball_q
        d.qvel[0:6] = ball_v
        d.qpos[self.bq:self.bq + 3] = blade_pos
        q = np.zeros(4)
        mj.mju_mat2Quat(q, np.asarray(blade_R, float).reshape(9))
        d.qpos[self.bq + 3:self.bq + 7] = q
        d.qvel[self.bv:self.bv + 3] = blade_vel
        d.qvel[self.bv + 3:self.bv + 6] = 0.0
        touched = False
        for i in range(n_steps):
            mj.mj_step(m, d)
            d.qvel[self.bv:self.bv + 3] = blade_vel
            d.qvel[self.bv + 3:self.bv + 6] = 0.0
            for c in range(d.ncon):
                if d.contact[c].geom1 == self.bg or d.contact[c].geom2 == self.bg:
                    touched = True
        return d.qpos[0:7].copy(), d.qvel[0:6].copy(), touched


def frame_from_normal(n, handle_hint=(0.0, 0.0, 1.0)):
    """A rotation with column 0 = n and column 2 as close to handle_hint as possible."""
    n = np.asarray(n, float); n = n / np.linalg.norm(n)
    h = np.asarray(handle_hint, float)
    h = h - (h @ n) * n
    if np.linalg.norm(h) < 1e-6:
        h = np.array([1.0, 0.0, 0.0]) - n[0] * n
    h /= np.linalg.norm(h)
    y = np.cross(h, n)
    return np.column_stack([n, y, h])


_VZ = {}


def vz_for_height(bm, h):
    """The referee's toss law (Law 2.6.2 form): the smallest upward speed rising h metres (bisection)."""
    h = float(h)
    if h in _VZ:
        return _VZ[h]
    p0 = np.array([0.0, -2.6, 1.5, 1.0, 0.0, 0.0, 0.0])

    def rise(vz):
        P, _, _ = bm.rollout(p0, np.array([0.0, 0.0, vz, 0.0, 0.0, 0.0]), 1200)
        return float(P[:, 2].max() - p0[2])
    lo, hi = 0.5, 8.0
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        lo, hi = (mid, hi) if rise(mid) < h else (lo, mid)
    _VZ[h] = round(hi, 6)
    return _VZ[h]


class FastBall:
    """The ball-only model rolled out by MuJoCo's native loop; contacts from distance sensors."""

    def __init__(self):
        from mujoco import rollout
        root = ET.fromstring(_scene_root(False))
        sensors = ET.SubElement(root, "sensor")
        for geom in ("geom_table", "geom_net", "floor"):
            ET.SubElement(sensors, "distance", geom1="geom_ball", geom2=geom, cutoff="10")
        self.m = mj.MjModel.from_xml_string(ET.tostring(root, encoding="unicode"))
        self.d = mj.MjData(self.m)
        self.native = rollout.Rollout(nthread=0)

    def rollout(self, qpos7, qvel6, n):
        state0 = np.r_[0.0, qpos7, qvel6]
        states, dist = self.native.rollout(self.m, self.d, state0, nstep=n)
        st = states[0]
        P, V = st[:, 1:4], st[:, 8:11]
        Q, QV = st[:, 1:8], st[:, 8:14]
        D = dist[0]
        ev = []
        for g, kind in ((0, "table"), (1, "net"), (2, "floor")):
            c = D[:, g] <= 0
            on = np.flatnonzero(c & ~np.r_[False, c[:-1]])
            for i in on:
                if i > 0 and D[i - 1, g] > 0:
                    f = D[i - 1, g] / (D[i - 1, g] - D[i, g])
                    pos = P[i - 1] + f * (P[i] - P[i - 1])
                else:
                    pos = P[i].copy()
                ev.append((int(i), kind, pos))
        ev.sort(key=lambda e: e[0])
        self.Q, self.QV = Q, QV
        return P, V, ev
