"""Kinematics and kinematic collision checks of the YAM pair on a built TopoGym MuJoCo scene (a private copy of the model:
the mount body `robot` can be moved without touching the simulator)."""
import copy
import numpy as np
import mujoco

SRC_TO_CANON = {"aloha": np.array([[0., 0., 1.], [0., 1., 0.], [-1., 0., 0.]]), "panda_robotiq": np.eye(3)}
FLIP = np.diag([-1., -1., 1.])


def q2m(q):
    w, x, y, z = q
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def rotvec(M):
    c = (np.trace(M) - 1.) / 2.
    v = np.array([M[2, 1] - M[1, 2], M[0, 2] - M[2, 0], M[1, 0] - M[0, 1]])
    s = np.linalg.norm(v) / 2.
    if s < 1e-9:
        if c > 0:
            return v / 2.
        _, V = np.linalg.eigh((M + M.T) / 2.)
        return np.pi * V[:, -1]
    return np.arctan2(s, c) * v / (2. * s)


class Kin:
    def __init__(self, session):
        s = session
        w = s.env._world
        self.m = copy.copy(w.model); self.d = mujoco.MjData(self.m)
        self.d.qpos[:] = w.data.qpos
        self.q0 = np.array(w.data.qpos)
        m = self.m
        name = lambda t, i: mujoco.mj_id2name(m, t, i) or ""
        self.rb = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, "robot")
        self.mount0 = (m.body_pos[self.rb].copy(), m.body_quat[self.rb].copy())
        self.arms = list(s.robot.arms)
        self.qadr, self.dadr, self.lo, self.hi, self.b6, self.T6 = {}, {}, {}, {}, {}, {}
        mujoco.mj_forward(m, self.d)
        for arm in self.arms:
            jids = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, n) for n in s.robot.groups[arm].arm_joints]
            self.qadr[arm] = [int(m.jnt_qposadr[j]) for j in jids]; self.dadr[arm] = [int(m.jnt_dofadr[j]) for j in jids]
            self.lo[arm] = np.array([m.jnt_range[j][0] for j in jids]); self.hi[arm] = np.array([m.jnt_range[j][1] for j in jids])
            self.b6[arm] = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, f"{arm}/link_6")
            p, q = s.ee_pose(arm)                       # the Session's TCP, measured at the reset state
            R6 = self.d.xmat[self.b6[arm]].reshape(3, 3)
            a_l, c_l = (np.asarray(v, float) for v in s.robot.axes[arm])
            Lc = np.stack([np.cross(c_l, a_l), c_l, a_l], axis=1)          # canonical (x, closing, approach) in the TCP frame
            self.T6[arm] = (R6.T @ (np.asarray(p) - self.d.xpos[self.b6[arm]]), R6.T @ q2m(q) @ Lc)
        self.home = {arm: self.q0[self.qadr[arm]].copy() for arm in self.arms}
        body_root = lambda b: name(mujoco.mjtObj.mjOBJ_BODY, b)
        self.robot_body = np.array([body_root(b).startswith(tuple(a + "/" for a in self.arms)) for b in range(m.nbody)])
        self.fixed_body = np.array([m.body_weldid[b] == 0 and not self.robot_body[b] and b != self.rb for b in range(m.nbody)])
        self.arm_of_body = {b: body_root(b).split("/")[0] for b in range(m.nbody) if self.robot_body[b]}
        self.body_names = [body_root(b) for b in range(m.nbody)]
        self.table_z = float(self.mount0[0][2])
        # The YAMLab station: the static body "table" stands at the mount pose and moves with the arm pair.
        self.tb = mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, "table")
        self.station = self.tb >= 0 and np.allclose(m.body_pos[self.tb], self.mount0[0]) and np.allclose(m.body_quat[self.tb], self.mount0[1])
        self.fj = {arm: [int(m.jnt_qposadr[mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, n)]) for n in s.robot.groups[arm].finger_joints] for arm in self.arms}
        self.home_self = set()
        self.home_self = {(b1, b2) for b1, b2, _ in self._self_contacts({arm: self.home[arm] for arm in self.arms}, None)}

    def set_mount(self, x, y, yaw_deg):
        h = np.deg2rad(yaw_deg) / 2.
        self.m.body_pos[self.rb] = [x, y, self.mount0[0][2]]; self.m.body_quat[self.rb] = [np.cos(h), 0., 0., np.sin(h)]
        if self.station:
            self.m.body_pos[self.tb] = self.m.body_pos[self.rb]; self.m.body_quat[self.tb] = self.m.body_quat[self.rb]

    def base_xy(self, arm):
        mujoco.mj_kinematics(self.m, self.d)
        return self.d.xpos[mujoco.mj_name2id(self.m, mujoco.mjtObj.mjOBJ_BODY, f"{arm}/arm")][:2].copy()

    def fk(self, arm, q):
        """-> TCP position, canonical tool rotation (columns: x, closing, approach) in the world."""
        self.d.qpos[self.qadr[arm]] = q
        mujoco.mj_kinematics(self.m, self.d)
        R6 = self.d.xmat[self.b6[arm]].reshape(3, 3)
        return self.d.xpos[self.b6[arm]] + R6 @ self.T6[arm][0], R6 @ self.T6[arm][1]

    def ik(self, arm, p, Rc, seeds, iters=80, tol_p=1e-3, tol_r=np.deg2rad(0.5)):
        """Damped least squares from each seed; the first solution inside the joint limits. Rc: canonical tool rotation."""
        jp, jr = np.zeros((3, self.m.nv)), np.zeros((3, self.m.nv))
        lo, hi, da = self.lo[arm], self.hi[arm], self.dadr[arm]
        for seed in seeds:
            q = np.clip(np.asarray(seed, float), lo, hi)
            for _ in range(iters):
                pc, Rm = self.fk(arm, q)
                ep = p - pc; er = rotvec(Rc @ Rm.T)
                if np.linalg.norm(ep) < tol_p and np.linalg.norm(er) < tol_r:
                    return q
                mujoco.mj_comPos(self.m, self.d)
                mujoco.mj_jac(self.m, self.d, jp, jr, pc, self.b6[arm])
                J = np.r_[jp[:, da], jr[:, da]]; e = np.r_[ep, er]
                dq = J.T @ np.linalg.solve(J @ J.T + 1e-4 * np.eye(6), e)
                step = np.max(np.abs(dq))
                if step > .3:
                    dq *= .3 / step
                q = np.clip(q + dq, lo, hi)
        return None

    def seeds(self, arm, p, prev=None, rng=None):
        b = self.base_xy(arm)
        fwd = np.arctan2(*(self.fk(arm, self.home[arm])[0][:2] - b)[::-1])
        yaw = np.arctan2(p[1] - b[1], p[0] - b[0]) - fwd
        yaw = (yaw + np.pi) % (2 * np.pi) - np.pi
        out = [] if prev is None else [prev]
        for j2, j3, j4, j6 in ((1.0, 1.0, 0., 0.), (1.6, 1.6, -1., 0.), (0.6, 0.9, 1., 0.), (2.0, 1.2, 0., 1.5), (1.2, 1.8, 0., -1.5), (1.4, 0.6, -0.5, 0.)):
            out.append([yaw, j2, j3, j4, 0., j6])
        if rng is not None:
            out += [np.r_[yaw, x[1:]] for x in rng.uniform(self.lo[arm], self.hi[arm], size=(4, 6))]
        return out

    GRIP = ("left_finger", "right_finger", "left_pad", "right_pad")

    def _pose(self, q_by_arm, fingers):
        self.d.qpos[:] = self.q0
        for arm, q in q_by_arm.items():
            self.d.qpos[self.qadr[arm]] = q
        for arm, w in (fingers or {}).items():
            self.d.qpos[self.fj[arm]] = float(np.clip(w, 0., 0.0475))
        mujoco.mj_forward(self.m, self.d)

    def _self_contacts(self, q_by_arm, fingers):
        """Two links of ONE arm that touch (any depth: the drives press a folded arm together with hundreds of N), except
        the pairs that touch at home and the finger / pad pairs."""
        self._pose(q_by_arm, fingers); out = []
        for i in range(self.d.ncon):
            c = self.d.contact[i]
            if c.dist > 0.:
                continue
            b1, b2 = int(self.m.geom_bodyid[c.geom1]), int(self.m.geom_bodyid[c.geom2])
            if not (self.robot_body[b1] and self.robot_body[b2]) or self.arm_of_body[b1] != self.arm_of_body[b2]:
                continue
            n1, n2 = self.body_names[b1], self.body_names[b2]
            if n1.split("/")[-1] in self.GRIP and n2.split("/")[-1] in self.GRIP:
                continue
            if (n1, n2) in self.home_self or (n2, n1) in self.home_self:
                continue
            out.append((n1, n2, float(-c.dist)))
        return out

    def collisions(self, q_by_arm, depth=1.5e-3, fingers=None):
        """Robot geoms deeper than `depth` in fixed scene bodies or in the other arm, and two links of one arm that touch, at
        the given arm joints (objects stay at their start pose and are ignored). `fingers`: {arm: one finger's travel in m},
        the gripper's real opening on this row; without it the gripper is posed at its home opening (wide open), which reports
        a finger inside a fixture on rows where the hand is closed on a part. -> list of (robot body, other body, depth_m)."""
        out = self._self_contacts(q_by_arm, fingers)          # poses the model too
        for i in range(self.d.ncon):
            c = self.d.contact[i]
            if c.dist > -depth:
                continue
            b1, b2 = int(self.m.geom_bodyid[c.geom1]), int(self.m.geom_bodyid[c.geom2])
            r1, r2 = self.robot_body[b1], self.robot_body[b2]
            if r1 and r2:
                if self.arm_of_body[b1] != self.arm_of_body[b2]:
                    out.append((self.body_names[b1], self.body_names[b2], float(-c.dist)))
            elif r1 and self.fixed_body[b2]:
                out.append((self.body_names[b1], self.body_names[b2], float(-c.dist)))
            elif r2 and self.fixed_body[b1]:
                out.append((self.body_names[b2], self.body_names[b1], float(-c.dist)))
        return out


def working_rows(tr, arm, pad=80):
    held = tr[f"{arm}__in_hand"] != ""
    N = len(held)
    if not held.any():
        w = np.zeros(N, bool); w[min(pad, N - 1):] = True
        return w
    w = held.copy()
    for i in np.flatnonzero(np.diff(held.astype(int)) != 0):
        w[max(0, i - pad):min(N, i + pad + 2)] = True
    return w


def source_tool(tr, arm, i):
    """Canonical tool rotation of the source reference at row i (world)."""
    return q2m(tr[f"{arm}__tcp_quat_wxyz"][i]) @ SRC_TO_CANON[str(tr["robot"])] @ (TOOL_ROT if not SEG else _seg_turn(int(i)))


def _rot_of(v):
    M = np.eye(3)
    for part in [x for x in v.split(",") if x]:
        ax, deg = part.split(":"); k = "xyz".index(ax); c, s_ = np.cos(np.deg2rad(float(deg))), np.sin(np.deg2rad(float(deg)))
        i, j = [(1, 2), (2, 0), (0, 1)][k]
        T = np.eye(3); T[i, i] = c; T[j, j] = c; T[i, j] = -s_; T[j, i] = s_
        M = M @ T
    return M


def _expm(v):
    th = float(np.linalg.norm(v))
    if th < 1e-12:
        return np.eye(3)
    k = v / th; Kx = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + np.sin(th) * Kx + (1 - np.cos(th)) * Kx @ Kx


def _seg_parse():
    """QN_TOOL_ROT_SEG="0=y:-45;700=y:-45;900=y:-45,z:90": grasp turn keyframes by source row (Lane H). Between two keyframes the
    turn is interpolated (shortest rotation, linear in the row); before the first and after the last it is constant. A hold keeps
    one turn when its rows lie between two keyframes with the same turn; the hand changes its turn only while it is empty."""
    import os
    v = os.environ.get("QN_TOOL_ROT_SEG", "")
    out = []
    for part in [x for x in v.split(";") if x.strip()]:
        r, spec = part.split("="); out.append((int(r), _rot_of(spec.strip())))
    return sorted(out, key=lambda t: t[0])


def _seg_turn(i):
    if i <= SEG[0][0]:
        return SEG[0][1]
    for (ra, Ma), (rb, Mb) in zip(SEG, SEG[1:]):
        if ra <= i <= rb:
            u = (i - ra) / max(1, rb - ra)
            return Ma @ _expm(u * rotvec(Ma.T @ Mb))
    return SEG[-1][1]


def _tool_rot():
    """QN_TOOL_ROT="y:35": the YAM hand takes the part turned by this constant angle (deg) about a canonical tool axis
    (x, y = closing, z = approach) relative to the source hand, about the grasp point: another grasp direction on the
    same faces of the part, where the source's own direction does not fit the YAM's reach. Default: none."""
    import os
    v = os.environ.get("QN_TOOL_ROT", "")
    M = np.eye(3)
    for part in [x for x in v.split(",") if x]:          # "x:-30,y:10": turns applied in this order, each about the already turned hand's axis
        ax, deg = part.split(":"); k = "xyz".index(ax); c, s_ = np.cos(np.deg2rad(float(deg))), np.sin(np.deg2rad(float(deg)))
        i, j = [(1, 2), (2, 0), (0, 1)][k]
        T = np.eye(3); T[i, i] = c; T[j, j] = c; T[i, j] = -s_; T[j, i] = s_
        M = M @ T
    return M


TOOL_ROT = _tool_rot()
SEG = _seg_parse()
