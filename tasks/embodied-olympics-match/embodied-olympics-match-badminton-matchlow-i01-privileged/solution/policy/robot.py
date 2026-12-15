"""The robot's model for my stroke planner: the toolkit's servo model (bm_servo.RobotSim) rolled out with the racket's
pose recorded at every 1 ms physics step (what the contact law reads), and the toolkit's kinematics."""
import copy
import os
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bm_servo as BS  # noqa: E402
from bm_kinematics import RacketKinematics  # noqa: E402

XML = str(HERE / "robot_only.xml")


class MsSim(BS.RobotSim):
    """RobotSim whose step records the racket head centre and face normal after every 1 ms mj_step (the pose at the
    start of that physics step, as the match's contact check reads it)."""

    def __init__(self):
        super().__init__(XML, meshdir=str(HERE / "assets"))
        self.rec = []

    def step(self, q_new):
        mj, m, d = self.mj, self.m, self.d
        qa, va = self.qadr, self.vadr
        q_new = np.asarray(q_new, float)
        prev = self.target
        rd0 = (q_new - prev) / BS.CONTROL_DT
        b_acc0 = (np.zeros(2) if self.steady < 2 else
                  (q_new[:2] - 2.0 * prev[:2] + self.target_prev[:2]) / BS.CONTROL_DT ** 2)
        lo, hi = m.actuator_ctrlrange[:, 0], m.actuator_ctrlrange[:, 1]
        site = self.site
        for j in range(1, BS.SUBSTEPS + 1):
            r = prev + (q_new - prev) * (j / BS.SUBSTEPS)
            rd, b_acc = rd0, b_acc0
            mj.mj_fullM(m, self.M, d.qM)
            M = self.M
            if self.reflex_at is None and np.any(np.abs(d.qvel[va[2:]]) > BS.REFLEX * BS.ARM_VEL):
                if self.bl is None:
                    bl = self.bl = BS.base_setpoints(self.base_v, self.base_a)
                    bl.reset(r[:2], np.clip(rd[:2], -bl.V, bl.V), np.clip(b_acc, -bl.A, bl.A))
                bl = self.bl
                stop = bl.q + bl.qd * np.abs(bl.qd) / (2.0 * bl.A) + bl.qd * (bl.A / bl.J)
                self.reflex_at = (float(d.time), d.qpos[qa].copy(), np.clip(stop, self.base_lo, self.base_hi))
                self.reflexes += 1
            if self.reflex_at is not None and d.time - self.reflex_at[0] >= BS.REFLEX_RECOVER_S - 1e-9:
                self.reflex_at = None
            if self.reflex_at is not None:
                r = np.r_[self.reflex_at[2], self.reflex_at[1][2:]]
                rd = np.zeros(9)
            if self.bl is not None:
                b_sp, bd_sp, b_acc = self.bl.step(r[:2], rd[:2])
            else:
                b_sp, bd_sp = r[:2], rd[:2]
            fb = (self.kp[:2] * (b_sp - d.qpos[qa[:2]]) + self.kd[:2] * (bd_sp - d.qvel[va[:2]])
                  + d.qfrc_bias[va[:2]])
            d.ctrl[:2] = np.clip(fb, lo[:2], hi[:2])
            Ma = M[np.ix_(va[2:], va[2:])]
            q_sp, qd_sp, qdd_sp = self.jl.step(r[2:], rd[2:], BS.jerk_caps(Ma))
            e = q_sp - d.qpos[qa[2:]]
            tau = Ma @ qdd_sp + self.kp[2:] * e + self.kd[2:] * (qd_sp - d.qvel[va[2:]]) + d.qfrc_bias[va[2:]]
            tau = tau + M[np.ix_(va[2:], va[:2])] @ b_acc
            t = np.clip(tau, self.tau - BS.ARM_DTAU * BS.PHYS_DT, self.tau + BS.ARM_DTAU * BS.PHYS_DT)
            self.tau = np.clip(t, -BS.ARM_TAU, BS.ARM_TAU)
            d.ctrl[2:] = self.tau
            if np.max(np.abs(e)) > BS.RESYNC:
                big = np.abs(e) > BS.RESYNC
                jl = self.jl
                jl.q[big] = d.qpos[qa[2:]][big] + np.sign(e[big]) * BS.RESYNC
                jl.qd[big] = np.clip(d.qvel[va[2:]], -jl.V, jl.V)[big]
                jl.qdd[big] = 0.0
            mj.mj_step(m, d)
            if d.ncon:
                self.contact_steps += 1
            if self.recording:
                self.rec.append((d.site_xpos[site].copy(), d.site_xmat[site].reshape(3, 3)[:, 0].copy()))
        self.target_prev, self.target = prev.copy(), q_new.copy()
        self.steady += 1

    recording = False

    def snapshot(self):
        """The whole rollout state (to branch several rollouts from a common start)."""
        return (copy.copy(self.d), self.jl.q.copy(), self.jl.qd.copy(), self.jl.qdd.copy(), self.tau.copy(), self.target.copy(),
                self.target_prev.copy(), self.steady, self.bl, self.reflex_at, self.contact_steps, self.reflexes)

    def restore(self, s):
        self.d = copy.copy(s[0])
        self.jl.reset(s[1], s[2], s[3])
        self.tau = s[4].copy(); self.target = s[5].copy(); self.target_prev = s[6].copy(); self.steady = s[7]
        self.bl = s[8]
        if self.bl is not None:
            b = BS.base_setpoints(self.base_v, self.base_a)
            b.reset(s[8].q, s[8].qd, s[8].qdd)
            self.bl = b
        self.reflex_at = s[9]; self.contact_steps = s[10]; self.reflexes = s[11]

    def roll_ms(self, rows):
        """Follow the rows recording the racket per ms: returns (C (N*10, 3) centres, Nn (N*10, 3) normals)."""
        self.rec = []
        self.recording = True
        try:
            for r in rows:
                self.step(r)
        finally:
            self.recording = False
        if not self.rec:
            return np.zeros((0, 3)), np.zeros((0, 3))
        C = np.array([x[0] for x in self.rec])
        N = np.array([x[1] for x in self.rec])
        return C, N

    def state_q(self):
        return self.d.qpos[self.qadr].copy(), self.d.qvel[self.vadr].copy()
