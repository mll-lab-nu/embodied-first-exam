"""Closed-loop dice policy for cutting.dice.franka.osc.

Reads live state through the grading proxy and reacts each control step.
Only env.step(action) changes the world.
"""
from __future__ import annotations

import math
import time

import numpy as np
import torch

# ---------------------------------------------------------------- quaternion helpers (wxyz)
def qmul(a, b):
    a = np.asarray(a, dtype=np.float64); b = np.asarray(b, dtype=np.float64)
    w1, x1, y1, z1 = a[..., 0], a[..., 1], a[..., 2], a[..., 3]
    w2, x2, y2, z2 = b[..., 0], b[..., 1], b[..., 2], b[..., 3]
    return np.stack([
        w1*w2 - x1*x2 - y1*y2 - z1*z2,
        w1*x2 + x1*w2 + y1*z2 - z1*y2,
        w1*y2 - x1*z2 + y1*w2 + z1*x2,
        w1*z2 + x1*y2 - y1*x2 + z1*w2,
    ], axis=-1)

def qconj(q):
    return np.asarray(q, dtype=np.float64) * np.array([1.0, -1.0, -1.0, -1.0])

def qnorm(q):
    q = np.asarray(q, dtype=np.float64)
    return q / np.maximum(np.linalg.norm(q, axis=-1, keepdims=True), 1e-12)

def qrot(q, v):
    q = np.asarray(q, dtype=np.float64); v = np.asarray(v, dtype=np.float64)
    t = 2.0 * np.cross(q[..., 1:], v)
    return v + q[..., 0:1] * t + np.cross(q[..., 1:], t)

def q_to_aa(q):
    q = qnorm(q)
    q = np.where(q[..., 0:1] < 0, -q, q)
    w = np.clip(q[..., 0], -1.0, 1.0)
    angle = 2.0 * np.arccos(w)
    s = np.sqrt(np.maximum(1.0 - w*w, 1e-12))
    return q[..., 1:] / s[..., None] * angle[..., None]

def q_error(q_target, q_cur):
    return q_to_aa(qmul(q_target, qconj(q_cur)))

def q_yaw(angle):
    h = angle / 2.0
    return np.array([math.cos(h), 0.0, 0.0, math.sin(h)])

def mat_to_q(R):
    t = np.trace(R)
    if t > 0:
        S = np.sqrt(t + 1.0) * 2.0
        w = .25*S; x = (R[2,1]-R[1,2])/S; y = (R[0,2]-R[2,0])/S; z = (R[1,0]-R[0,1])/S
    elif R[0,0] > R[1,1] and R[0,0] > R[2,2]:
        S = np.sqrt(1.0+R[0,0]-R[1,1]-R[2,2])*2.0
        w = (R[2,1]-R[1,2])/S; x = .25*S; y = (R[0,1]+R[1,0])/S; z = (R[0,2]+R[2,0])/S
    elif R[1,1] > R[2,2]:
        S = np.sqrt(1.0+R[1,1]-R[0,0]-R[2,2])*2.0
        w = (R[0,2]-R[2,0])/S; x = (R[0,1]+R[1,0])/S; y = .25*S; z = (R[1,2]+R[2,1])/S
    else:
        S = np.sqrt(1.0+R[2,2]-R[0,0]-R[1,1])*2.0
        w = (R[1,0]-R[0,1])/S; x = (R[0,2]+R[2,0])/S; y = (R[1,2]+R[2,1])/S; z = .25*S
    return qnorm([w, x, y, z])

# ---------------------------------------------------------------- policy
class DicePolicy:
    def __init__(self, env):
        self.env = env
        self.ids = torch.tensor([0], dtype=torch.long)
        self.scene = env.scene
        self.robot = env.robot
        self.art = self.robot.articulation
        self.ee_idx = list(self.art.body_names).index("panda_hand")
        self.cfg = self.scene.cfg
        self.dt = float(env.dt * self.robot.control_period)
        self.edge_local = np.asarray(self.scene.knife_edge(), dtype=np.float64)
        self.planes = list(self.scene.planes)
        self.pairs = list(self.scene.pairs)
        self.n_pieces = len(self.scene.pieces)
        self.board_top = float(self.cfg.surface_z)
        self.steps = 0
        self.t0 = time.monotonic()
        # position-PI integral state (action = pose delta / scale)
        self.ip = np.zeros(3)
        self.ir = np.zeros(3)
        self.grasp_local = None
        self.q_rel = None
        self.q_rest = None
        self.q_y = None
        self.q_hand_x = None
        self.q_hand_y = None
        self.edge_mid = self.edge_local[len(self.edge_local)//2]
        self.Q0 = np.array([0.0, math.sqrt(0.5), math.sqrt(0.5), 0.0])
        self.handle_local = np.array([-0.05, 0.032, 0.0])
        self.grip_close = 0.0015
        self.grip_open = 0.04

    # ---- state reads
    def ee_pose(self):
        p = self.art.data.body_pos_w[0, self.ee_idx].detach().cpu().numpy().astype(np.float64)
        q = self.art.data.body_quat_w[0, self.ee_idx].detach().cpu().numpy().astype(np.float64)
        return p, qnorm(q)

    def scene_state(self):
        st = self.scene.get_state(self.ids)
        knife = st["knife"][0].detach().cpu().numpy().astype(np.float64)
        pieces = st["pieces"][0].detach().cpu().numpy().astype(np.float64)
        cut = st["cut"][0].detach().cpu().numpy().astype(bool)
        return knife, pieces, cut

    def knife_pose(self):
        k, _, _ = self.scene_state()
        return k[:3], qnorm(k[3:7])

    def fingers(self):
        jp = self.art.data.joint_pos[0].detach().cpu().numpy()
        return float(jp[7]), float(jp[8])

    def pieces_count(self):
        return int(self.scene.pieces_count()[0])

    def plane_aim(self, idx):
        return self.scene.plane_aim_w(idx)[0].detach().cpu().numpy().astype(np.float64)

    def plane_axis(self, idx):
        return self.scene.plane_axis_w(idx)[0].detach().cpu().numpy().astype(np.float64)

    # ---- action / servo
    def step(self, action):
        a = torch.as_tensor(np.asarray(action, dtype=np.float32).reshape(1, 8))
        self.env.step(a)
        self.steps += 1

    def servo(self, tp, tq, grip, alpha=0.15, beta=0.3, ar=0.2, br=0.3, amax=3.0, rmax=1.0):
        p, q = self.ee_pose()
        ep = np.asarray(tp, dtype=np.float64) - p
        er = q_error(np.asarray(tq, dtype=np.float64), q)
        alpha = np.asarray(alpha, dtype=np.float64)
        self.ip = np.clip(self.ip + ep * self.dt, -0.03, 0.03)
        self.ir = np.clip(self.ir + er * self.dt, -0.05, 0.05)
        off_p = np.clip(alpha * ep + beta * self.ip, -amax * 0.02, amax * 0.02)
        off_r = np.clip(ar * er + br * self.ir, -rmax * 0.097, rmax * 0.097)
        a = np.zeros(8)
        a[:3] = off_p / 0.02
        a[3:6] = off_r / 0.097
        a[6] = a[7] = grip
        return a, ep, er

    def move(self, tp, tq, grip, steps=120, tol_p=0.01, tol_r=0.12, min_steps=20, verbose=False, **kw):
        tp = np.asarray(tp, dtype=np.float64); tq = qnorm(np.asarray(tq, dtype=np.float64))
        for i in range(steps):
            a, ep, er = self.servo(tp, tq, grip, **kw)
            self.step(a)
            if verbose and i % 25 == 0:
                print(f"  move {i} ep={np.round(ep,4)} er={np.linalg.norm(er):.3f}", flush=True)
            if np.linalg.norm(ep) < tol_p and np.linalg.norm(er) < tol_r and i >= min_steps:
                break
        return self.ee_pose()

    def hold(self, tp, tq, grip, steps=30, **kw):
        for _ in range(steps):
            a, _, _ = self.servo(tp, tq, grip, **kw)
            self.step(a)

    # ---- grasp calibration
    def calibrate_grasp(self):
        kp, kq = self.knife_pose()
        hp, hq = self.ee_pose()
        self.grasp_local = qrot(qconj(kq), hp - kp)
        self.q_rel = qnorm(qmul(qconj(kq), hq))
        # Use the canonical rest chop pose for cutting (edge level, blade normal +x)
        self.q_rest = np.asarray(self.cfg.knife_rot, dtype=np.float64)
        self.q_y = qnorm(qmul(q_yaw(math.pi/2.0), self.q_rest))
        self.q_hand_x = qnorm(qmul(self.q_rest, self.q_rel))
        self.q_hand_y = qnorm(qmul(self.q_y, self.q_rel))
        print("GRASP_CALIB local", np.round(self.grasp_local, 4), "q_rel", np.round(self.q_rel, 4), flush=True)

    def hand_for_knife(self, kp_des, kq_des):
        kp_des = np.asarray(kp_des, dtype=np.float64)
        kq_des = qnorm(np.asarray(kq_des, dtype=np.float64))
        hp = kp_des + qrot(kq_des, self.grasp_local)
        hq = qnorm(qmul(kq_des, self.q_rel))
        return hp, hq

    def edge_world(self, kp, kq):
        return kp[None, :] + qrot(kq[None, :], self.edge_local)

    def knife_target_for_plane(self, idx, z_root):
        aim = self.plane_aim(idx)
        axis = self.plane_axis(idx)
        if abs(axis[0]) >= abs(axis[1]):
            kq = self.q_rest
            ew = qrot(kq, self.edge_mid)
            root_x = aim[0]
            root_y = aim[1] - ew[1]
        else:
            kq = self.q_y
            ew = qrot(kq, self.edge_mid)
            root_x = aim[0] - ew[0]
            root_y = aim[1]
        return np.array([root_x, root_y, z_root]), kq

    def press_plane(self, idx, lift_z=1.18, dwell=160, verbose=True):
        aim = self.plane_aim(idx)
        axis = self.plane_axis(idx)
        kq = self.q_rest if abs(axis[0]) >= abs(axis[1]) else self.q_y
        offset_z = float(qrot(kq, self.edge_mid)[2])
        # press the edge ~6 mm below the flesh centre (release depth)
        press_root_z = float(aim[2]) - offset_z - 0.006
        kp_app, _ = self.knife_target_for_plane(idx, lift_z)
        hp_app, hq = self.hand_for_knife(kp_app, kq)
        self.move(hp_app, hq, self.grip_close, steps=180, tol_p=0.008, tol_r=0.07, verbose=verbose)
        kp_press, _ = self.knife_target_for_plane(idx, press_root_z)
        hp_press, _ = self.hand_for_knife(kp_press, kq)
        # staged slow descent
        n_stages = 8
        for st in range(n_stages):
            frac = (st + 1) / n_stages
            kp_s = kp_app + (kp_press - kp_app) * frac
            hp_s, _ = self.hand_for_knife(kp_s, kq)
            self.move(hp_s, hq, self.grip_close, steps=60, tol_p=0.006, tol_r=0.07,
                      alpha=(0.15, 0.15, 0.12), beta=0.4, verbose=False)
        plane_pairs = [k for k, pr in enumerate(self.pairs) if pr[2] == idx]
        for i in range(dwell):
            aim_live = self.plane_aim(idx)
            prz = float(aim_live[2]) - offset_z - 0.006
            kp_live, _ = self.knife_target_for_plane(idx, prz)
            hp_live, _ = self.hand_for_knife(kp_live, kq)
            a, _, _ = self.servo(hp_live, hq, self.grip_close, alpha=(0.15, 0.15, 0.12), beta=0.5)
            self.step(a)
            if i % 20 == 0:
                _, _, cut = self.scene_state()
                if verbose:
                    kpc, kqc = self.knife_pose()
                    ew = self.edge_world(kpc, kqc)
                    print(f"  press {idx} dwell {i} cut={cut[plane_pairs].astype(int).tolist()} "
                          f"kz={kpc[2]:.4f} edge_z_min={ew[:,2].min():.4f} aim_z={aim_live[2]:.4f} "
                          f"pieces={self.pieces_count()}", flush=True)
                if all(cut[k] for k in plane_pairs):
                    break
        kp_lift, _ = self.knife_target_for_plane(idx, lift_z)
        hp_lift, _ = self.hand_for_knife(kp_lift, kq)
        self.move(hp_lift, hq, self.grip_close, steps=140, tol_p=0.008, tol_r=0.07, verbose=verbose)
        _, _, cut = self.scene_state()
        if verbose:
            print(f"PLANE {idx} cut={cut[plane_pairs].astype(int).tolist()} pieces={self.pieces_count()}", flush=True)
        return all(cut[k] for k in plane_pairs)

    # ---- main
    def run(self):
        print("=== DicePolicy start ===", flush=True)
        # let the knife settle into the rest (it is unstable for the first ~15 steps)
        for _ in range(30):
            self.step([0, 0, 0, 0, 0, 0, self.grip_open, self.grip_open])
        kp0, kq0 = self.knife_pose()
        n = qrot(kq0, np.array([0.0, 0.0, 1.0]))
        yaw = math.atan2(n[1], n[0])
        self.qg = qnorm(qmul(q_yaw(yaw), self.Q0))
        hw = kp0 + qrot(kq0, self.handle_local)
        print("SETTLED knife", np.round(kp0, 4), "handle", np.round(hw, 4),
              "normal", np.round(n, 3), "yaw_deg", round(math.degrees(yaw), 2), flush=True)
        # approach above handle (gentle, stable)
        self.move(hw + [0, 0, 0.15], self.qg, self.grip_open, steps=400, tol_p=0.012, tol_r=0.08, verbose=True)
        # descend
        self.move(hw + [0, 0, 0.100], self.qg, self.grip_open, steps=350, tol_p=0.007, tol_r=0.08, verbose=True)
        # close fingers (track live handle)
        grasped = False
        for i in range(90):
            kpc, kqc = self.knife_pose()
            hwc = kpc + qrot(kqc, self.handle_local)
            g = self.grip_open - (self.grip_open - self.grip_close) * min(1.0, i / 30.0)
            a, ep, er = self.servo(hwc + [0, 0, 0.100], self.qg, g, alpha=(0.2, 0.15, 0.12), beta=0.5)
            self.step(a)
            f1, f2 = self.fingers()
            if i > 35 and 0.0015 < f1 < 0.035 and 0.0015 < f2 < 0.035:
                grasped = True
        print("GRASPED?", grasped, "fingers", self.fingers(), flush=True)
        self.calibrate_grasp()
        # lift clear
        hp0, hq0 = self.ee_pose()
        self.move(hp0 + [0, 0, 0.20], self.qg, self.grip_close, steps=350, tol_p=0.012, tol_r=0.1, verbose=True)
        kpl, kql = self.knife_pose()
        print("LIFTED knife", np.round(kpl, 4), "pieces", self.pieces_count(), flush=True)

        # If knife not lifted (grasp failed), try once more from current pose
        if kpl[2] < self.board_top + 0.06:
            print("Grasp may have failed; retrying", flush=True)
            for _ in range(20):
                self.step([0, 0, 0, 0, 0, 0, self.grip_open, self.grip_open])
            kpc, kqc = self.knife_pose()
            nc = qrot(kqc, np.array([0.0, 0.0, 1.0]))
            self.qg = qnorm(qmul(q_yaw(math.atan2(nc[1], nc[0])), self.Q0))
            hwc = kpc + qrot(kqc, self.handle_local)
            self.move(hwc + [0, 0, 0.15], self.qg, self.grip_open, steps=300, tol_p=0.012, tol_r=0.1)
            self.move(hwc + [0, 0, 0.100], self.qg, self.grip_open, steps=300, tol_p=0.008, tol_r=0.1)
            for i in range(80):
                g = self.grip_open - (self.grip_open - self.grip_close) * min(1.0, i / 25.0)
                a, _, _ = self.servo(hwc + [0, 0, 0.100], self.qg, g, alpha=(0.2, 0.15, 0.12), beta=0.5)
                self.step(a)
            self.calibrate_grasp()
            hp0, hq0 = self.ee_pose()
            self.move(hp0 + [0, 0, 0.20], self.qg, self.grip_close, steps=300, tol_p=0.015, tol_r=0.12)

        # Cut planes
        for idx in [0, 1, 2, 3]:
            self.press_plane(idx, lift_z=1.18, dwell=180, verbose=True)
            if self.pieces_count() >= self.n_pieces:
                print("ALL PIECES SEPARATED", flush=True)
                break
        self.hold(*self.ee_pose(), self.grip_close, steps=40)
        print("=== DicePolicy end pieces", self.pieces_count(), "steps", self.steps,
              "wall", round(time.monotonic() - self.t0, 1), flush=True)


def solve(env) -> None:
    DicePolicy(env).run()


if __name__ == "__main__":
    import sys, os
    sys.path.insert(0, "/opt/efe")
    from rcb_embodiedswe import make_env
    env = make_env()
    solve(env)
    os._exit(0)
