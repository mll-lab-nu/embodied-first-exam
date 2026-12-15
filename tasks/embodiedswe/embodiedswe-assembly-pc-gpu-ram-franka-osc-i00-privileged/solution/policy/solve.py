from __future__ import annotations
"""Closed-loop task-space servo for the Franka OSC preset (numpy, no Isaac imports).

The OSC controller latches `target = current_ee_pose + action[:6] * scale` once per control step
and runs an inertia-shaped PD every physics substep.  It has no gravity term, so a pure
proportional command leaves a large static droop; we add a clamped integral on both the position
and the orientation channel.
"""

import numpy as np

POS_SCALE = 0.02
ROT_SCALE = 0.097


# ----- quaternion helpers (w, x, y, z) -------------------------------------------------------
def qmul(a, b):
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return np.array([
        w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
        w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
        w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
        w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
    ])


def qconj(q):
    return np.array([q[0], -q[1], -q[2], -q[3]])


def qnorm(q):
    q = np.asarray(q, dtype=float)
    return q / max(np.linalg.norm(q), 1e-12)


def qrot(q, v):
    """Rotate vector v by quaternion q."""
    w, x, y, z = q
    R = np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
        [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
        [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
    ])
    return R @ np.asarray(v, dtype=float)


def qmat(q):
    w, x, y, z = q
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - w * z), 2 * (x * z + w * y)],
        [2 * (x * y + w * z), 1 - 2 * (x * x + z * z), 2 * (y * z - w * x)],
        [2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)],
    ])


def qaxisangle(q):
    """World-frame rotation vector of q (shortest path)."""
    q = qnorm(q)
    if q[0] < 0:
        q = -q
    s = np.linalg.norm(q[1:])
    if s < 1e-9:
        return 2.0 * q[1:]
    return 2.0 * np.arctan2(s, q[0]) * q[1:] / s


def qfromaxisangle(v):
    v = np.asarray(v, dtype=float)
    a = np.linalg.norm(v)
    if a < 1e-9:
        return np.array([1.0, 0.0, 0.0, 0.0])
    return np.concatenate(([np.cos(a / 2)], np.sin(a / 2) * v / a))


def qyaw(a):
    return np.array([np.cos(a / 2), 0.0, 0.0, np.sin(a / 2)])


class Servo:
    """PI servo on the hand pose.  `step` returns the 8-vector to hand to env.step."""

    def __init__(self, kp=1.6, ki=0.25, kr=1.6, kir=0.30, ilim=0.30, rlim=1.50,
                 cmd_lim=0.30, rcmd_lim=1.50, ema=0.2, p_thresh=0.008, r_thresh=0.04):
        self.kp, self.ki, self.kr, self.kir = kp, ki, kr, kir
        self.ilim, self.rlim = ilim, rlim
        self.cmd_lim, self.rcmd_lim = cmd_lim, rcmd_lim
        self.ema = ema
        self.p_thresh, self.r_thresh = p_thresh, r_thresh
        self.ip = np.zeros(3)
        self.ir = np.zeros(3)
        self.prev = np.zeros(6)   # the controller's EMA buffer (tracked exactly)
        self.err_p = np.zeros(3)
        self.err_r = np.zeros(3)
        self.tunable = ("kp", "ki", "kr", "kir", "ilim", "rlim", "cmd_lim", "rcmd_lim",
                        "p_thresh", "r_thresh")
        self.defaults = {k: getattr(self, k) for k in self.tunable}

    def reset_gains(self):
        for k, v in self.defaults.items():
            setattr(self, k, v)

    def clear(self):
        self.ip[:] = 0.0
        self.ir[:] = 0.0

    def command(self, p_cur, q_cur, p_des, q_des, fingers):
        ep = np.asarray(p_des) - np.asarray(p_cur)
        er = qaxisangle(qmul(np.asarray(q_des), qconj(qnorm(q_cur))))
        self.err_p, self.err_r = ep, er
        cp = self.kp * ep + self.ip
        cr = self.kr * er + self.ir
        np_, nr = np.linalg.norm(cp), np.linalg.norm(cr)
        # anti-windup on output saturation: keep integrating unless the command is already
        # clipped and the error would push it further out.  (Gating on |error| instead would
        # deadlock: a payload droop larger than the gate never lets the integral build up.)
        if np_ < self.cmd_lim or float(ep @ cp) < 0.0:
            self.ip = np.clip(self.ip + self.ki * ep, -self.ilim, self.ilim)
        if nr < self.rcmd_lim or float(er @ cr) < 0.0:
            self.ir = np.clip(self.ir + self.kir * er, -self.rlim, self.rlim)
        cp = self.kp * ep + self.ip
        cr = self.kr * er + self.ir
        n = np.linalg.norm(cp)
        if n > self.cmd_lim:
            cp = cp * (self.cmd_lim / n)
        n = np.linalg.norm(cr)
        if n > self.rcmd_lim:
            cr = cr * (self.rcmd_lim / n)
        want = np.concatenate([cp / POS_SCALE, cr / ROT_SCALE])
        # invert the controller's own action EMA so `want` is what actually reaches the plant
        a6 = (want - (1.0 - self.ema) * self.prev) / self.ema
        a6 = np.clip(a6, -100.0, 100.0)
        self.prev = self.ema * a6 + (1.0 - self.ema) * self.prev
        a = np.zeros(8)
        a[0:6] = a6
        a[6] = a[7] = fingers
        return a


"""Env driver: state reads + closed-loop pose moves (works on the real env and on the graded proxy)."""

import time

import numpy as np
import torch



def np_(x):
    return x.detach().cpu().numpy() if hasattr(x, "detach") else np.asarray(x)


class Driver:
    def __init__(self, env, verbose=True):
        self.env = env
        self.verbose = verbose
        names = list(env.robot.articulation.body_names)
        self.hi = names.index("panda_hand")
        self.servo = Servo()
        self.t = 0
        self.log = []
        self.t0 = time.monotonic()
        self.budget_s = 1500.0      # graded run allows 1800 s including simulator boot
        self.refresh()

    def out_of_time(self):
        return time.monotonic() - self.t0 > self.budget_s

    # ----- state ---------------------------------------------------------------------------
    def refresh(self):
        st = self.env.get_states()
        sc = st["scene"]
        self.card = np_(sc["card"])[0]
        self.rams = [np_(sc[f"ram_{k}"])[0] for k in range(2)]
        self.held = np_(sc["grasp_held"])[0].astype(bool)
        self.jp = np_(st["robot"]["joint_pos"])[0]
        self.jv = np_(st["robot"]["joint_vel"])[0]
        art = self.env.robot.articulation
        self.hp = np_(art.data.body_pos_w)[0, self.hi].astype(float)
        self.hq = qnorm(np_(art.data.body_quat_w)[0, self.hi].astype(float))
        self.fingers = float(self.jp[7] + self.jp[8])
        return st

    def part(self, name):
        s = self.card if name == "card" else self.rams[int(name[-1])]
        return s[0:3].astype(float), qnorm(s[3:7].astype(float))

    # ----- stepping ------------------------------------------------------------------------
    def act(self, a):
        self.env.step(torch.from_numpy(np.ascontiguousarray(a, dtype=np.float32)).reshape(1, 8))
        self.t += 1
        self.refresh()

    def targets(self, p_des, q_des, hold):
        """Desired hand pose from a desired pose of `hold` (None -> the hand itself)."""
        if hold is None:
            return np.asarray(p_des, float), qnorm(q_des)
        pp, pq = self.part(hold)
        dq = qmul(qnorm(q_des), qconj(pq))
        return np.asarray(p_des, float) + qrot(dq, self.hp - pp), qnorm(qmul(dq, self.hq))

    def go(self, p_des, q_des, fingers=0.04, hold=None, tol=0.001, rtol=0.01, n=60, settle=3,
           clear=False, tag="", vmax=0.02, wmax=0.06, stall=0, stop_fn=None, **kw):
        """Servo until the (part or hand) pose error stays under tol for `settle` steps.

        The reference advances toward the goal at most vmax (m) / wmax (rad) per step, so the
        servo error stays small and the motion does not overshoot into obstacles."""
        if clear:
            self.servo.clear()
        self.servo.reset_gains()
        for k, v in kw.items():
            setattr(self.servo, k, v)
        p_des = np.asarray(p_des, float)
        q_des = qnorm(q_des)
        if hold is None:
            rp, rq = self.hp.copy(), self.hq.copy()
        else:
            rp, rq = self.part(hold)
            rp = rp.copy()
        ok = 0
        ep = er = 0.0
        frozen = 0
        last = None
        for i in range(n):
            if self.out_of_time():
                break
            # advance the reference
            d = p_des - rp
            nd = np.linalg.norm(d)
            if nd > vmax:
                d = d * (vmax / nd)
            rp = rp + d
            dq = qmul(q_des, qconj(rq))
            av = qaxisangle(dq)
            na = np.linalg.norm(av)
            if na > wmax:
                av = av * (wmax / na)
            rq = qnorm(qmul(qfromaxisangle(av), rq))
            p_t, q_t = self.targets(rp, rq, hold)
            a = self.servo.command(self.hp, self.hq, p_t, q_t, fingers)
            self.act(a)
            if hold is None:
                ep = np.linalg.norm(p_des - self.hp)
                er = np.linalg.norm(qaxisangle(qmul(q_des, qconj(self.hq))))
            else:
                pp, pq = self.part(hold)
                ep = np.linalg.norm(p_des - pp)
                er = np.linalg.norm(qaxisangle(qmul(q_des, qconj(pq))))
            self.log.append((self.t, tag, ep, er))
            if stop_fn is not None and stop_fn():
                break
            if stall and ep > tol:
                # pressed against something: the pose has stopped changing, no point pushing on
                if last is not None and abs(ep - last) < 2e-5:
                    frozen += 1
                    if frozen >= stall:
                        break
                else:
                    frozen = 0
                last = ep
            if ep < tol and er < rtol:
                ok += 1
                if ok >= settle:
                    break
            else:
                ok = 0
        if self.verbose:
            print(f"[{tag}] n={i+1} err_p={ep*1000:.2f}mm err_r={np.degrees(er):.2f}deg "
                  f"hand={self.hp.round(4)} held={self.held.astype(int)} "
                  f"Ip={self.servo.ip.round(3)} Ir={self.servo.ir.round(3)}", flush=True)
        return ep, er

    def dwell(self, n, fingers=0.04, p_des=None, q_des=None, hold=None, tag="dwell"):
        if p_des is None:
            if hold is None:
                p_des, q_des = self.hp, self.hq
            else:
                p_des, q_des = self.part(hold)
        return self.go(p_des, q_des, fingers=fingers, hold=hold, n=n, tol=-1, tag=tag)



Q_PICK = np.array([0.0, 0.70710678, 0.70710678, 0.0])       # top-down, fingers close along world x
Q_REL_CARD = np.array([0.0, 1.0, 0.0, 0.0])                # hand pose in the card's local frame
IDENT = np.array([1.0, 0.0, 0.0, 0.0])
CARD_GRIP = np.array([-0.0138, 0.0154, 0.1005])            # grip band point at the card's COM xy
RAM_GRIP = np.array([-0.00005, 0.0, 0.0401])
PINCH = 0.1034


class Task:
    def __init__(self, env, verbose=True):
        self.D = Driver(env, verbose=verbose)
        self.env = env
        sc = env.scene
        self.case_p = np_(sc.case.data.root_pos_w)[0].astype(float)
        self.case_q = qnorm(np_(sc.case.data.root_quat_w)[0].astype(float))
        c = getattr(sc, "cfg", None)
        gsp = getattr(c, "gpu_seat_pos", (-0.01595, 0.0293, 0.0035))
        rsp = getattr(c, "ram_seat_pos", ((-0.1426893, -0.0678899, 0.0002058),
                                          (-0.1237320, -0.0678899, 0.0002058)))
        self.gpu_seat = self.case_p + qrot(self.case_q, np.array(gsp, float))
        self.ram_seat = [self.case_p + qrot(self.case_q, np.array(p, float)) for p in rsp]
        self.gpu_mouth = self.case_p[2] + float(getattr(c, "gpu_slot_mouth_z", 0.0085))
        self.ram_mouth = self.case_p[2] + float(getattr(c, "ram_slot_mouth_z", 0.0046456))
        self.verbose = verbose

    def say(self, *a):
        if self.verbose:
            print(*a, flush=True)

    # ----- helpers ---------------------------------------------------------------------------
    def grip_pose(self, name, dz=0.0):
        p, q = self.D.part(name)
        off = (CARD_GRIP if name == "card" else RAM_GRIP) + np.array([0, 0, PINCH + dz])
        qr = Q_REL_CARD if name == "card" else Q_PICK
        return p + qrot(q, off), qnorm(qmul(q, qr))

    def close_on(self, name, target, n=40, reopen=0.04):
        idx = 0 if name == "card" else 1 + int(name[-1])
        for dz in (0.0, -0.004, 0.004, -0.008):
            gp, gq = self.grip_pose(name, dz=dz)
            self.D.go(gp, gq, fingers=reopen, n=25, tag="reopen", tol=0.0015, rtol=0.02, vmax=0.004)
            for i in range(n):
                self.D.dwell(1, fingers=target, p_des=gp, q_des=gq, tag="close")
                if self.D.held[idx]:
                    self.say(f"  grasped {name} dz={dz} after {i+1} steps, "
                             f"aperture {self.D.fingers*1000:.1f}mm")
                    return True
            self.say(f"  grasp miss {name} dz={dz} aperture {self.D.fingers*1000:.1f}mm")
        self.say(f"  FAILED to grasp {name}; held={self.D.held}")
        return False

    def release(self, n=25):
        p, q = self.D.hp.copy(), self.D.hq.copy()
        for i in range(n):
            self.D.dwell(1, fingers=0.04, p_des=p, q_des=q, tag="open")
            if not self.D.held.any():
                return True
        return not self.D.held.any()

    def seated(self):
        return np_(self.env.scene.seated())[0].astype(bool)

    # ----- card ------------------------------------------------------------------------------
    def install_card(self):
        D = self.D
        if D.out_of_time():
            return False
        D.go(D.hp, Q_PICK, fingers=0.04, n=60, tag="card:reorient", clear=True, wmax=0.06)
        gp, gq = self.grip_pose("card", dz=0.07)
        D.go(gp, gq, fingers=0.04, n=80, tag="card:above", vmax=0.02)
        gp, gq = self.grip_pose("card")
        D.go(gp, gq, fingers=0.04, n=60, tag="card:at", tol=0.0012, rtol=0.012, vmax=0.006, wmax=0.02)
        if not self.close_on("card", 0.016):
            return False
        pp, pq = D.part("card")
        D.go(pp + [0, 0, 0.13], pq, fingers=0.016, hold="card", n=60, tag="card:lift", vmax=0.01)
        # upright, seated heading, staged clear of the case
        stage = np.array([0.42, -0.16, 0.30])
        D.go(stage, IDENT, fingers=0.016, hold="card", n=110, tag="card:stage", vmax=0.012, wmax=0.04,
             tol=0.0015, rtol=0.01)
        # over the slot, a little forward of the rear panel
        seat = self.gpu_seat
        pre = np.array([seat[0], seat[1], 0.27])
        D.go(pre, IDENT, fingers=0.016, hold="card", n=110, tag="card:over", vmax=0.012, wmax=0.03,
             tol=0.002, rtol=0.012)
        low = np.array([seat[0], seat[1], self.gpu_mouth + 0.012])
        D.go(low, IDENT, fingers=0.016, hold="card", n=90, tag="card:lower", vmax=0.006, wmax=0.02,
             tol=0.001, rtol=0.008)
        D.go(low, IDENT, fingers=0.016, hold="card", n=70, tag="card:align", vmax=0.002, wmax=0.008,
             tol=0.0006, rtol=0.004)
        self.press("card", seat, 0.016, depth_gate=0.004)
        self.say("  card seated:", self.seated())
        self.release()
        D.go(D.hp + [0, 0, 0.22], D.hq, fingers=0.04, n=50, tag="card:retract", vmax=0.01)
        return bool(self.seated()[0])

    # ----- ram --------------------------------------------------------------------------------
    def install_ram(self, k):
        D = self.D
        if D.out_of_time():
            return False
        name = f"ram_{k}"
        if D.hp[2] < 0.38:      # reorienting low down (near the stands) diverges; climb first
            D.go(D.hp + [0, 0, 0.40 - D.hp[2]], D.hq, fingers=0.04, n=50,
                 tag=f"ram{k}:clear", vmax=0.01)
        D.go(D.hp, Q_PICK, fingers=0.04, n=60, tag=f"ram{k}:reorient", clear=True, wmax=0.05)
        gp, gq = self.grip_pose(name, dz=0.06)
        D.go(gp, gq, fingers=0.04, n=90, tag=f"ram{k}:above", vmax=0.015, wmax=0.04,
             tol=0.002, rtol=0.02)
        gp, gq = self.grip_pose(name, dz=0.02)
        D.go(gp, gq, fingers=0.008, n=40, tag=f"ram{k}:preclose", tol=0.0015, rtol=0.015,
             vmax=0.006, wmax=0.02)
        gp, gq = self.grip_pose(name)
        D.go(gp, gq, fingers=0.008, n=60, tag=f"ram{k}:at", tol=0.001, rtol=0.01, vmax=0.004, wmax=0.012)
        if not self.close_on(name, 0.003, reopen=0.010):
            return False
        pp, pq = D.part(name)
        D.go(pp + [0, 0, 0.09], pq, fingers=0.003, hold=name, n=50, tag=f"ram{k}:lift", vmax=0.008)
        seat = self.ram_seat[k]
        over = np.array([seat[0], seat[1], 0.26])
        D.go(over, IDENT, fingers=0.003, hold=name, n=110, tag=f"ram{k}:over", vmax=0.012, wmax=0.03,
             tol=0.002, rtol=0.012)
        low = np.array([seat[0], seat[1], self.ram_mouth + 0.012])
        D.go(low, IDENT, fingers=0.003, hold=name, n=90, tag=f"ram{k}:lower", vmax=0.005, wmax=0.015,
             tol=0.001, rtol=0.008)
        D.go(low, IDENT, fingers=0.003, hold=name, n=70, tag=f"ram{k}:align", vmax=0.002, wmax=0.008,
             tol=0.0005, rtol=0.004)
        self.press(name, seat, 0.003, depth_gate=0.0037)
        self.say(f"  ram{k} seated:", self.seated())
        self.release()
        D.go(D.hp + [0, 0, 0.22], D.hq, fingers=0.04, n=50, tag=f"ram{k}:retract", vmax=0.01)
        return bool(self.seated()[1 + k])

    # ----- pressing ---------------------------------------------------------------------------
    def press(self, name, seat, fingers, depth_gate=0.004, tries=4):
        """Press straight down until the part bottoms out; re-align and retry if it stalls."""
        D = self.D
        idx = 0 if name == "card" else 1 + int(name[-1])
        mouth = self.gpu_mouth if name == "card" else self.ram_mouth
        done = lambda: bool(self.seated()[idx])
        for t in range(tries):
            # small lateral search: the blade may be resting on the channel lip
            dx = (0.0, 0.0004, -0.0004, 0.0008)[t % 4]
            goal = np.array([seat[0] + dx, seat[1], seat[2] - 0.0002])
            D.go(goal, IDENT, fingers=fingers, hold=name, n=110, tag=f"{name}:press{t}",
                 vmax=0.0012, wmax=0.008, tol=0.0003, rtol=0.005, stall=14,
                 cmd_lim=0.10, rcmd_lim=0.8, stop_fn=done)
            eng = np_(self.env.scene.engaged())[0, idx]
            self.say(f"  press {t}: engaged {eng*1000:.2f}mm seated={self.seated()}")
            if done():
                return True
            # stalled on the mouth: lift clear of the slot, re-align, then press again
            up = np.array([seat[0], seat[1], mouth + 0.012])
            D.go(up, IDENT, fingers=fingers, hold=name, n=60, tag=f"{name}:backoff", vmax=0.003,
                 wmax=0.012, tol=0.0008, rtol=0.008)
            D.go(up, IDENT, fingers=fingers, hold=name, n=50, tag=f"{name}:realign", vmax=0.0015,
                 wmax=0.006, tol=0.0005, rtol=0.004)
        return False

    def run(self):
        ok_card = self.install_card()
        ok0 = self.install_ram(0)
        ok1 = self.install_ram(1)
        self.say("FINAL seated", self.seated(), "success", np_(self.env.scene.success()))
        return ok_card and ok0 and ok1


# --------------------------------------------------------------------------------------------- entry point
BUILD = "083946"


def solve(env) -> None:
    """Install the graphics card and both DIMM sticks.  World changes only through env.step."""
    print("BUILD", BUILD, flush=True)
    t = Task(env, verbose=True)
    print("seats gpu", t.gpu_seat.round(5), "ram", [p.round(5) for p in t.ram_seat], flush=True)
    try:
        t.install_card()
    except Exception as exc:                                    # keep going: partial progress still counts
        print("card phase failed:", repr(exc), flush=True)
    for k in (0, 1):
        try:
            t.install_ram(k)
        except Exception as exc:
            print(f"ram{k} phase failed:", repr(exc), flush=True)
    print("steps", t.D.t, "seated", t.seated(), flush=True)


if __name__ == "__main__":
    import sys
    sys.path.insert(0, "/opt/efe")
    from rcb_embodiedswe import make_env
    solve(make_env())
