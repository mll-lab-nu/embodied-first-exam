"""Robot badminton at the low level: my own stroke skill in the loop.

Every view: the shuttle's flight is predicted from its state; a planner thread chooses the contact (time, point) and
the launch velocity (a shot the scripted opponent cannot reach when there is one) and builds the joint-target rows
(the base's stance, the swing, the follow-through and the return to the waiting pose), rehearsed on the robot's
servo model with the contact law. The rows are sent so that they start at the step they were planned for; the next
view checks the step they took effect at and re-plans if it differs and the stroke would suffer."""
import math
import sys
import threading
import time
import traceback
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import bmcore as B  # noqa: E402
import brain  # noqa: E402
from stroke import Stroke, hermite, ARM_V_PLAN, ARM_A_PLAN  # noqa: E402

WAIT_BASE = np.array([0.0, -1.6])
TRAJ_MAX = 600
D_SERVE = 14          # control steps between the view that starts a serve plan and the plan's first step
D_RETURN = 26         # ... a return plan
TOSS_OFF = (0.0, 0.85, 1.8)
TOSS_H = 0.5
NOSERVE = (HERE / "NOSERVE").exists()     # development switches (never in the submission)
brain.NOWIN = (HERE / "NOWIN").exists()


def log(*a):
    sys.stderr.write(" ".join(str(x) for x in a) + "\n")
    sys.stderr.flush()


def make_policy(config):
    return Policy(config)


class Policy:
    def __init__(self, config):
        self.lv = None
        self.stk = Stroke()
        self.lock = threading.Lock()
        self.job = None            # the job being planned (dict)
        self.result = None         # (job id, plan or None)
        self.cv = threading.Condition(self.lock)
        self.job_id = 0
        self.opp_obs = []          # (k, opponent xy) of the last views
        self.lands_at_hit = None
        self.last_leg = None
        self.our_lands = []        # where my rally shots were going (the opponent anticipates them)
        self.serve_cache = {}      # (court, base) -> the serve's plan (the same situation every time)
        self.dur = {"serve": 2.0, "return": 3.4, "serve_pre": 2.0}   # planning wall times (s), running estimates
        self.thread = threading.Thread(target=self._worker, daemon=True)
        self.thread.start()
        self.reset_point()

    # ------------------------------------------------------------------ per point
    def reset_point(self):
        self.traj = None           # dict(rows (n, 9), k_eff, k_view, verified)
        self.leg_key = None        # the leg the current plan/job is for
        self.planned_for = None
        self.pending = None        # a finished plan waiting to be sent: dict
        self.tossed = False
        self.toss_view = None
        self.serve_plan = None     # the serve's stroke planned before the toss (rows from the toss step)
        self.serve_job = None
        self.serve_sent = False
        self.attempts = 0
        with self.lock:
            self.job = None
            self.result = None

    # ------------------------------------------------------------------ the rows in force
    def in_force(self, k_from, n, view):
        """The targets in force for steps k_from .. k_from + n - 1 (rows applied in the steps k -> k + 1)."""
        st = view["state"]
        tgt = np.asarray(st["q_target"], float)
        if self.traj is None:
            return np.tile(tgt, (n, 1))
        rows, k_eff = self.traj["rows"], self.traj["k_eff"]
        out = []
        for k in range(k_from, k_from + n):
            i = k - k_eff
            out.append(rows[min(max(i, 0), len(rows) - 1)] if i >= 0 else tgt)
        return np.array(out).reshape(-1, 9)

    # ------------------------------------------------------------------ planner thread
    def _worker(self):
        while True:
            with self.cv:
                while self.job is None or self.job.get("taken"):
                    self.cv.wait()
                job = self.job
                job["taken"] = True
            t0 = time.monotonic()
            try:
                plan = self._plan(job)
            except Exception:  # noqa: BLE001
                log("PLAN ERROR", traceback.format_exc())
                plan = None
            dt = time.monotonic() - t0
            kd = job["kind"]
            dk = job.get("dur_key", kd)
            self.dur[dk] = max(dt, 0.7 * self.dur.get(dk, dt) + 0.3 * dt) if dk != "return_serve" else dt
            with self.cv:
                self.result = (job["id"], plan, kd)

    def start_job(self, **kw):
        with self.cv:
            self.job_id += 1
            kw["id"] = self.job_id
            self.job = kw
            self.result = None
            self.cv.notify_all()
        return self.job_id

    def _plan(self, job):
        t0 = time.monotonic()
        stk = self.stk
        st = job["state"]
        stk.sim.reset(st["q"], st["qd"], st["q_target"], st["servo"])
        pre = job["pre_rows"]
        if len(pre):
            stk.sim.roll_ms(pre)
        snap = stk.sim.snapshot()
        if len(pre) >= 2:
            th = (pre[-1], pre[-2], pre[-3] if len(pre) >= 3 else pre[-2])
        elif len(pre) == 1:
            th = (pre[-1], np.asarray(st["q_target"]), np.asarray(st["servo"]["q_target_prev"]))
        else:
            th = (np.asarray(st["q_target"]), np.asarray(st["servo"]["q_target_prev"]),
                  np.asarray(st["servo"]["q_target_prev"]))
        S, V = job["S"], job["V"]
        lv = job["lv"]
        opp = np.asarray(job["opp_xy"], float)
        if job.get("opp_model") is not None:
            om, k_s0, react = job["opp_model"], job["k_s"], float(lv.get("reaction_s", 0.25))
            opp = lambda T: B.opp_at(om, k_s0 * 0.01 + T * 0.001 + react)  # noqa: E731
        if job["kind"] in ("serve", "serve_pre"):
            pre_ = job["kind"] == "serve_pre"
            Ts = [T for T in range(120, len(S) - 20, 10 if pre_ else 20) if 0.75 <= S[T][2] <= 1.12 and S[T][1] < -0.5]
            Ts.sort(key=lambda T: abs(float(S[T][2]) - 1.03))
            plan = brain.plan_shot(stk, snap, th, S, V, opp, lv, Ts, serve_right=job["right"],
                                   base_hold=th[0][:2], budget_s=job["budget"], exhaustive=pre_,
                                   max_T=6 if pre_ else 4, fine=pre_, n_keep=8 if pre_ else 6, sort_T=False,
                                   min_T=3 if pre_ else 1, min_tries=3 if pre_ else 0)
        else:
            Ts = brain.contact_times(S, job.get("T_min", 220))
            if len(Ts) > 9:
                Ts = Ts[:: int(math.ceil(len(Ts) / 9))]
            plan = brain.plan_shot(stk, snap, th, S, V, opp, lv, Ts, budget_s=job["budget"],
                                   opp_r=job.get("opp_r", 0.1))
        if plan is None:
            log("plan none", job["kind"], "k_s", job["k_s"], "%.2fs" % (time.monotonic() - t0))
            if brain.NOWIN:                  # (development only: keep the failed job for a look)
                import pickle
                with open("/tmp/failed_job_%d.pkl" % job["k_s"], "wb") as f:
                    pickle.dump({k: v for k, v in job.items() if k != "taken"}, f)
            return None
        rows = self.finish_rows(plan["rows"], plan["n_c"], th[0])
        # the same rows one step late (the command taking effect a step later than planned)
        late = stk.rehearse(snap, np.vstack([th[0][None], rows[: plan["n_c"] + 20]]), S, V)
        late_ok = False
        if late["hit"] is not None and not late["reflex"] and not late["contact"]:
            i, p_new, v_new, off, u = late["hit"]
            srv = job["kind"] in ("serve", "serve_pre")
            o_i = opp(i) if callable(opp) else opp
            sc, _ = B.shot_outcome(p_new, v_new, o_i, lv, serve_right=job.get("right") if srv else None)
            late_ok = sc > 0.75 and (not srv or (v_new[2] > 0 and p_new[2] < B.SERVE_MAX_Z - 0.01))
        plan.update(rows=rows, late_ok=late_ok, k_s=job["k_s"], leg_key=job["leg_key"], kind=job["kind"])
        log("plan", job["kind"], "k_s", job["k_s"], "cls", plan["cls"], "score %.2f" % plan["score"], "T", plan["T"],
            "land", np.round(plan["land"][:2], 2), "late_ok", late_ok, "tried", plan["tried"],
            "%.2fs" % (time.monotonic() - t0))
        return plan

    def finish_rows(self, rows, n_c, t0):
        """The stroke's rows up to the end of its follow-through, then the arm back to the ready pose and the base to
        its waiting spot, then rest (padded to TRAJ_MAX rows)."""
        rows = np.asarray(rows, float)
        n_keep = len(rows)
        for i in range(max(n_c + 5, 3), len(rows)):      # the follow-through ends where the rows stand still
            if np.max(np.abs(rows[i] - rows[i - 1])) < 1e-12 and np.max(np.abs(rows[i - 1] - rows[i - 2])) < 1e-12:
                n_keep = i + 1
                break
        n_keep = max(min(n_keep, TRAJ_MAX - 100), 3)
        rows = rows[:n_keep]
        last = rows[-1]
        # the return: base by its go-to law, the arm by a cubic within the limits
        q_s = last[2:]
        dq = np.abs(B.Q0_ARM - q_s)
        n_r = int(math.ceil(max(float(np.max(1.5 * dq / ARM_V_PLAN)),
                                float(np.max(np.sqrt(6.0 * dq / ARM_A_PLAN)))) / 0.01)) + 2
        n_r = max(n_r, 10)
        arm = hermite(q_s, np.zeros(7), B.Q0_ARM, np.zeros(7), n_r * 0.01, n_r)
        v_b = (rows[-1][:2] - rows[-2][:2]) / 0.01
        a_b = (rows[-1][:2] - 2 * rows[-2][:2] + rows[-3][:2]) / 0.01 ** 2
        n_b = TRAJ_MAX - n_keep
        base, _ = self.stk.K.base_plan(last[:2], v_b, WAIT_BASE, n_b, a_b)
        arm_full = np.vstack([arm, np.tile(B.Q0_ARM, (max(0, n_b - len(arm)), 1))])[:n_b]
        ret = np.concatenate([base, arm_full], 1)
        out = self.stk.clip_rows(np.vstack([rows, ret]), np.asarray(t0, float))
        return out

    # ------------------------------------------------------------------ the policy
    def act(self, view):
        try:
            return self._act(view)
        except Exception:  # noqa: BLE001
            log("ACT ERROR", traceback.format_exc())
            if view.get("state", {}).get("phase") == "unit_over":
                return {"type": "ready"}
            return None

    def _act(self, view):
        st = view["state"]
        ph = st.get("phase")
        if ph == "unit_over":
            self.reset_point()
            return {"type": "ready"}
        if ph != "playing":
            return None
        tr = view["truth"]
        if self.lv is None:
            self.lv = dict(tr["opponent_parameters"])
        k = int(tr["k"])
        self.opp_obs = (self.opp_obs + [(k, np.asarray(tr["opponent_xy"], float))])[-3:]
        leg = tr["leg"]
        lk = (leg.get("point"), leg.get("kind"), leg.get("launch"))
        if lk != self.last_leg:
            self.last_leg = lk
            self.lands_at_hit = list(self.our_lands)
        key = (leg.get("point"), leg.get("kind"), leg.get("launch") if leg.get("kind") != "our_serve" else 0)
        cmd = self.check_traj(view, k)
        if cmd is not None:
            return cmd
        # a plan that finished: send it (prefixed by the rows in force up to its first step)
        with self.lock:
            res = self.result
        if res is not None and res[2] == "serve_pre":
            res = None
        if res is not None and res[0] == self.job_id and res[1] is not None and self.pending is None:
            p = res[1]
            if p["leg_key"] == key:
                self.pending = p
            with self.lock:
                self.result = None
        if res is not None and res[0] == self.job_id and res[1] is None:
            with self.lock:
                self.result = None
            self.planned_for = None          # failed: plan again (later start)
        if self.pending is not None:
            p = self.pending
            if p["leg_key"] != key or k > p["k_s"]:
                log("plan too late or stale: k", k, "k_s", p["k_s"])
                self.pending = None
                self.planned_for = None
            else:
                n_pre = p["k_s"] - k
                if p.get("kind") == "return" and p.get("land") is not None:
                    self.our_lands = (self.our_lands + [[float(p["land"][0]), float(p["land"][1])]])[-6:]
                pre = self.in_force(k, n_pre, view)
                rows = np.vstack([pre, p["rows"]])[:TRAJ_MAX]
                self.pending = None
                return self.send_traj(rows, k, p)
        # our serve
        if leg.get("kind") == "our_serve":
            if NOSERVE:
                return None
            return self.serve(view, k, key, leg, st, tr)
        if leg.get("state") == "incoming" and leg.get("kind") in ("serve", "return") and self.planned_for != key:
            launch = int(leg.get("launch", k))
            if leg["kind"] == "serve":
                k_s = max(launch, k + self.lead("return"))
                budget = max(3.2, min(8.0, 0.5 * 0.2 * (k_s - k)))
                self.plan_now(view, key, "return", k_s, budget=budget, launch=launch, dur_key="return_serve")
            elif k >= launch:
                self.plan_now(view, key, "return", k + self.lead("return"), budget=3.2)
        return None

    def send_traj(self, rows, k, plan):
        """The command for rows taking effect at step k (the first rows carry tiny marks on the last joint, 1e-7 rad
        each, so that the next view tells the step they took effect at even while the robot holds still)."""
        rows = np.array(rows[:TRAJ_MAX], float)
        n = min(12, len(rows))
        rows[:n, 8] += (np.arange(n) + 1) * 1e-7
        rows[:, 2:] = np.clip(rows[:, 2:], self.stk.lo[2:] + 1e-6, self.stk.hi[2:] - 1e-6)
        self.traj = {"rows": rows, "k_eff": k, "k_view": k, "verified": False, "plan": plan}
        return {"type": "traj", "q": rows.tolist()}

    def lead(self, kind):
        """Control steps from now to a plan's first step: the planning time expected, with a margin."""
        d = self.dur.get(kind, 3.0)
        return int(math.ceil((1.25 * d + 0.7) / 0.2))

    def serve(self, view, k, key, leg, st, tr):
        b = np.asarray(st["q"][:2], float)
        toss_p = np.array([b[0] + TOSS_OFF[0], b[1] + TOSS_OFF[1], TOSS_OFF[2]])
        if leg.get("state") == "held":
            # the serve's stroke is planned before the toss: the toss's flight is known
            ckey = (bool(leg.get("service_court_right")), round(float(b[0]), 4), round(float(b[1]), 4),
                    tuple(round(float(x), 3) for x in tr["opponent_xy"]))
            if self.serve_job is None and self.serve_plan is None and ckey in self.serve_cache \
                    and np.allclose(st["q"], st["q_target"], atol=1e-9) and max(abs(x) for x in st["qd"]) < 1e-9:
                self.serve_plan = self.serve_cache[ckey]
                vz = B.toss_vz(TOSS_H)
                P, V, _ = B.predict(toss_p, (0.0, 0.0, vz), n_max=2500)
                self.serve_S = np.vstack([toss_p, P])
                self.serve_job = -1
                log("serve plan from the cache", ckey)
            if self.serve_job is None:
                self.serve_ckey = ckey
                vz = B.toss_vz(TOSS_H)
                P, V, _ = B.predict(toss_p, (0.0, 0.0, vz), n_max=2500)
                S = np.vstack([toss_p, P]); Vv = np.vstack([[0.0, 0.0, vz], V])
                self.serve_S = S
                self.serve_job = self.start_job(kind="serve_pre", state=st, pre_rows=np.zeros((0, 9)), S=S, V=Vv,
                                                k_s=0, leg_key=key, lv=self.lv, opp_xy=tr["opponent_xy"],
                                                right=leg.get("service_court_right"), budget=20.0)
                log("job serve_pre k", k)
            with self.lock:
                res = self.result
            if res is not None and res[0] == self.serve_job and self.serve_plan is None:
                self.serve_plan = res[1] if res[1] is not None else False
                if res[1] is not None and res[1]["cls"] == 0:
                    self.serve_cache[self.serve_ckey] = res[1]
                with self.lock:
                    self.result = None
            ready_k = leg.get("ready", 10 ** 9)
            late = k >= leg.get("deadline", 10 ** 9) - 150
            if k >= ready_k and (self.serve_plan is not None or late):
                if self.tossed and self.toss_view is not None and k <= self.toss_view + 3:
                    return None              # (a toss refused: sent again after a few steps)
                self.tossed = True
                self.toss_view = k
                return {"type": "toss", "pos": [float(x) for x in toss_p], "height": TOSS_H}
            return None
        if leg.get("state") != "falling":
            return None
        if self.serve_plan and not self.serve_sent and self.traj is None and self.toss_view is not None:
            self.serve_sent = True
            S = self.serve_S
            sh = np.asarray(tr["shuttle_pos"], float)
            for d in range(0, 6):
                i0 = k - (self.toss_view + d)
                if 0 <= i0 and i0 * 10 < len(S) and np.allclose(S[i0 * 10], sh, atol=1e-9, rtol=0):
                    rows = self.serve_plan["rows"]
                    tgt = np.asarray(st["q_target"], float)
                    if np.allclose(rows[: i0 + 3], tgt, atol=1e-12, rtol=0):
                        self.planned_for = key
                        log("serve rows sent: toss at", k - i0, "k", k)
                        return self.send_traj(rows[i0:], k, self.serve_plan)
                    log("serve rows not holding:", np.abs(rows[: i0 + 3] - tgt).max(axis=1))
                    break
            log("serve: the precomputed stroke does not fit; planning now")
        if self.planned_for != key and self.pending is None:
            self.plan_now(view, key, "serve", k + self.lead("serve"), budget=2.0)
        return None

    def plan_now(self, view, key, kind, k_s, budget, launch=None, dur_key=None):
        tr, st = view["truth"], view["state"]
        k = int(tr["k"])
        p = tr["shuttle_pos"]; v = tr["shuttle_vel"]
        P, V, _ = B.predict(p, v, n_max=3000)
        S = np.vstack([p, P]); Vv = np.vstack([v, V])
        if launch is not None and not tr["shuttle_live"] and launch > k:
            n_hold = (launch - k) * 10
            S = np.vstack([np.tile(p, (n_hold, 1)), S]); Vv = np.vstack([np.tile([0.0, 0.0, 0.0], (n_hold, 1)), Vv])
        off = (k_s - k) * 10
        if off >= len(S) - 50:
            return
        pre = self.in_force(k, k_s - k, view)
        self.planned_for = key
        o_model, o_r = self.opp_predict(k, k_s, tr, launch)
        self.start_job(kind=kind, state=st, pre_rows=pre, S=S[off:], V=Vv[off:], k_s=k_s, leg_key=key,
                       lv=self.lv, opp_xy=tr["opponent_xy"], opp_model=o_model, opp_r=o_r,
                       right=tr["leg"].get("service_court_right"), budget=budget, dur_key=dur_key or kind)
        log("job", kind, "k", k, "k_s", k_s)

    def opp_predict(self, k, k_s, tr, launch=None):
        """The opponent's motion from now on (its documented behaviour): after its serve it walks home from the
        launch; after its stroke it stays `follow` s, then goes to where it waits for my next shot (towards where my
        shots have been going). Returns (motion model for bmcore.opp_at, uncertainty radius)."""
        o = np.asarray(tr["opponent_xy"], float)
        leg = tr["leg"]
        lv = self.lv
        if leg.get("kind") == "serve":
            t0 = max(k, int(leg.get("launch", k))) * 0.01
            return {"o0": o, "tgt": B.OPP_HOME, "speed": min(float(lv.get("recover", 0.6)), 2.0), "t0": t0}, 0.1
        k_h = int(leg.get("launch", k))
        tgt, hurry = B.opp_ready_spot(self.lands_at_hit if self.lands_at_hit is not None else self.our_lands, lv)
        speed = 2.0 if hurry else min(float(lv.get("recover", 0.6)), 2.0)
        t0 = max(k * 0.01, k_h * 0.01 + float(lv.get("follow", 0.35)))
        return {"o0": o, "tgt": tgt, "speed": speed, "t0": t0}, 0.12

    def check_traj(self, view, k):
        """Did the traj take effect at the step it was planned for? (the target in force now tells)"""
        t = self.traj
        if t is None or t["verified"]:
            return
        tgt = np.asarray(view["state"]["q_target"], float)
        rows = t["rows"]
        found = [d for d in (0, 1, 2, 3)
                 if 0 <= k - 1 - (t["k_view"] + d) < len(rows)
                 and np.allclose(rows[k - 1 - (t["k_view"] + d)], tgt, atol=1e-9, rtol=0)]
        if not found:
            if k - t["k_view"] > 4:
                log("traj not in force (refused?) k", k, "sent at", t["k_view"])
                self.traj = None
                self.planned_for = None
            return
        if len(found) > 1:
            return                           # not yet distinguishable (the rows hold still)
        found = found[0]
        t["verified"] = True
        if found:
            t["k_eff"] = t["k_view"] + found
            p = t["plan"]
            n_done = k - t["k_view"]
            if np.allclose(rows[: n_done + 2], rows[0], atol=1e-5, rtol=0) and \
                    np.allclose(rows[0], np.asarray(view["state"]["q"], float), atol=1e-4, rtol=0) and \
                    float(np.max(np.abs(view["state"]["qd"]))) < 1e-3:
                # the robot has been holding still all along: the rows from where the plan is now, exactly
                log("traj took effect", found, "step(s) late while holding: re-sent aligned")
                return self.send_traj(rows[n_done:], k, p)
            log("traj took effect", found, "step(s) late; late_ok", p.get("late_ok"))
            if not (found == 1 and p.get("late_ok")):
                self.planned_for = None      # re-plan from the state now
        return None
