"""Robot badminton against the scripted opponent: a private copy of the match (the public simulator) kept in step with
the formal one, shots chosen by searching on copies of it (planner.py) in worker processes."""
import math
import multiprocessing as mp
import os
import sys
import threading
import time
import traceback
from concurrent.futures import ProcessPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

DT = 0.01
LEAD = 2
VIEW_EVERY = 5


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, file=sys.stderr, flush=True)


def _warm():
    import planner
    planner.init()
    return os.getpid()


def make_policy(config):
    return Policy(config)


class Policy:
    def __init__(self, config):
        cfg = ((config or {}).get("spec") or {}).get("cfg") or {}
        level = int(cfg.get("level") or 5)
        seed = int(cfg.get("seed") or 1034)
        from tools.fullsim.session import Session
        self.S = Session("badminton", level=level, seed=seed)
        import planner as PL
        self.PL = PL
        PL.init()
        self.BM = PL.BM
        self.g = self.S.match.g
        self.pending = []                # (k_eff, cmd) for the private copy
        self.pre = {}                    # k_eff -> (state key, plan result) computed in a thread
        self.pre_thread = None
        try:
            if os.environ.get("BM_THREADS"):
                raise RuntimeError("threads requested")
            self.pool = ProcessPoolExecutor(max_workers=2, mp_context=mp.get_context("fork"))
            for f in [self.pool.submit(_warm) for _ in range(2)]:
                f.result(timeout=15)
        except Exception:
            log("no process pool, using threads", traceback.format_exc())
            from concurrent.futures import ThreadPoolExecutor
            self.pool = ThreadPoolExecutor(max_workers=1)
        self.jobs = {}                   # tag -> (future, meta)
        self.results = {}                # tag -> result
        self.sent = set()                # tags acted on
        self.last_act = None             # dict(k_obs, k_eff, cmd, snap, k_hit)
        self.serve = {}                  # our serve state for the current point
        self.review_t0 = None
        self.point_seen = None

    # ------------------------------------------------------------------ the private copy
    def _apply_pending_at(self, k):
        g = self.g
        due = [c for ke, c in self.pending if ke == k]
        self.pending = [(ke, c) for ke, c in self.pending if ke > k]
        for c in due:
            if c["type"] == "act":
                pre = self.pre.pop(k, None)
                if pre is not None and pre[0] == self.PL.WC.state_key(g):
                    self._install(pre[1])
                    continue
            self.PL.apply_cmd(g, c)

    def _install(self, res):
        PL, g = self.PL, self.g
        q = np.asarray(res["plan"] if res["plan"] else np.zeros((0, 9)), np.float64).reshape(-1, 9)
        import copy
        r2 = {"type": "act", "plan": [x.copy() for x in q], "info": copy.deepcopy(res["info"]), "q_hit": res["q_hit"],
              "ik_seed": None, "swing_last": None}
        if len(q):
            g.home = q[-1][:2].copy()
        PL.WC.install(g, r2)

    def _precompute(self, snap, k_eff, cmd, pending):
        """Thread: the plan the service will install at k_eff (so the sync does not stall)."""
        try:
            PL = self.PL
            cp = PL.restore(snap)
            if not PL.advance(cp, k_eff, [p for p in pending if p[0] < k_eff]):
                return
            key = PL.WC.state_key(cp)
            res = PL.WC.plan_on(cp, cmd)
            self.pre[k_eff] = (key, res)
        except Exception:
            log("precompute failed", traceback.format_exc())

    def sync(self, K, tr):
        g = self.g
        if self.pre_thread is not None and self.pre_thread.is_alive():
            self.pre_thread.join(timeout=3.0)
        ended = False
        while g.k < K and not g.done:
            self._apply_pending_at(g.k)
            n0 = len(g.points)
            g.rt_advance(1)
            if len(g.points) > n0:
                self.pending = []
                self.pre = {}
                ended = True
                if g.k < K:
                    log("private point ended early", g.k, K)
                break
        # consistency with the formal truth
        if list(g.score) != list(tr["score"]):
            log("score mismatch", g.score, tr["score"], "k", g.k, K)
            self._recover_point(K, tr)
            return
        if g.k != K:
            log("step mismatch", g.k, K)
            return
        self._check_state(tr)

    def _check_state(self, tr):
        g = self.g
        ph = g.s
        dq = float(np.max(np.abs(np.asarray(tr["qpos"]) - ph.d.qpos[ph.qa])))
        dsh = float(np.max(np.abs(np.asarray(tr["shuttle_pos"]) - np.asarray(ph.sh_p))))
        la = self.last_act
        if dq > 1e-6 or dsh > 1e-7:
            if la is not None and not la.get("fix_tried"):
                la["fix_tried"] = True
                if self._fix_last_act(tr):
                    return
            log("inject: dq %.2e dsh %.2e at k %d" % (dq, dsh, g.k))
            import mujoco as mj
            ph.d.qpos[ph.qa] = tr["qpos"]
            ph.d.qvel[ph.va] = tr["qvel"]
            mj.mj_forward(ph.m, ph.d)
            ph.sh_p = tuple(float(x) for x in tr["shuttle_pos"])
            ph.sh_v = tuple(float(x) for x in tr["shuttle_vel"])
            ph.sh_live = bool(tr["shuttle_live"])
            if ph._prev is not None:
                ph._prev = (ph._prev[0], ph._prev[1], ph.sh_p)

    def _fix_last_act(self, tr):
        """The last act may have taken effect later than assumed (a late request or a late plan): replay it."""
        la = self.last_act
        PL = self.PL
        K = tr["k"]
        t0 = time.monotonic()
        for late, replan in ((1, True), (1, False), (2, True), (2, False), (3, True), (3, False)):
            if time.monotonic() - t0 > 3.0:
                break
            if la["cmd"]["type"] != "act" and replan:
                continue
            g = PL.restore(la["snap"])
            k_eff = la["k_eff"] + late
            if k_eff >= K:
                break
            cmd = dict(la["cmd"])
            if cmd["type"] == "act" and replan:
                cmd["t"] = round(cmd["t"] - late * DT, 6)
            pend = [(k_eff if c is la["cmd"] else ke, cmd if c is la["cmd"] else c) for ke, c in la["pending"]]
            ok = PL.advance(g, K, [p for p in pend if p[0] < K])
            if not ok:
                continue
            dq = float(np.max(np.abs(np.asarray(tr["qpos"]) - g.s.d.qpos[g.s.qa])))
            dsh = float(np.max(np.abs(np.asarray(tr["shuttle_pos"]) - np.asarray(g.s.sh_p))))
            if dq < 1e-6 and dsh < 1e-7:
                log("fixed last act: late", late)
                self.g = g
                self.pending = [p for p in pend if p[0] >= K]
                self.pre = {}
                return True
        return False

    def _recover_point(self, K, tr):
        """The formal point ended differently: put the private copy at the next point with the formal score."""
        g = self.g
        BM = self.BM
        try:
            while len(g.points) < sum(tr["score"]) and not g.done:
                n = len(g.points)
                win = 0 if tr["score"][0] > g.score[0] else 1
                g._close_our_leg(win == 0, "recovered")
                g._end_point(win, "recovered")
                if len(g.points) == n:
                    break
            g.score = list(tr["score"])
        except Exception:
            log("recover failed", traceback.format_exc())
        self.pending = []
        self.pre = {}

    # ------------------------------------------------------------------ jobs
    def _launch(self, tag, fn, *args):
        if tag in self.jobs or tag in self.results:
            return
        fut = self.pool.submit(fn, *args)
        self.jobs[tag] = (fut, time.monotonic())
        log("job", tag, fn.__name__)

    def _poll(self):
        for tag, (fut, t0) in list(self.jobs.items()):
            if fut.done():
                del self.jobs[tag]
                try:
                    r = fut.result()
                except Exception:
                    r = {"status": "error", "error": traceback.format_exc()}
                self.results[tag] = r
                log("result", tag, r.get("status"), "value", r.get("value"), "score", r.get("score"),
                    "tried", r.get("tried"), "%.1fs" % (time.monotonic() - t0), r.get("outcome", {}).get("how"))

    def _send(self, K, cmd, replan=True):
        """Send cmd now (assumed to arrive at step K, effect K + LEAD); mirror it on the private copy."""
        k_eff = K + LEAD
        snap = self.PL.snapshot(self.g)
        pend_before = list(self.pending)
        self.pending.append((k_eff, cmd))
        self.last_act = {"k_obs": K, "k_eff": k_eff, "cmd": cmd, "snap": snap, "pending": list(self.pending),
                         "checked": False, "replan": replan}
        if cmd["type"] == "act":
            self.pre_thread = threading.Thread(target=self._precompute, args=(snap, k_eff, cmd, pend_before),
                                               daemon=True)
            self.pre_thread.start()
        log("send k=%d" % K, cmd)
        if cmd["type"] == "act" or (cmd["type"] == "toss"):
            g = self.g
            if g.leg["kind"] != "our_serve" or cmd["type"] == "toss":
                tag = (len(g.points), len(g.legs) + 1)
                self._launch(tag, self.PL.search_rally, snap, None, list(self.pending), 22.0, 10)
        return cmd

    # ------------------------------------------------------------------ the review
    def review(self, K):
        self._poll()
        g = self.g
        if self.review_t0 is None:
            self.review_t0 = time.monotonic()
            self.serve = {}
            self.sent = set()
            self.results = {k: v for k, v in self.results.items() if k[0] == len(g.points) or k[0] == "serve"}
            log("review: score", g.score, "points", len(g.points), "next server", g.leg.get("kind"))
        if g.done:
            return {"type": "ready"}
        waited = time.monotonic() - self.review_t0
        tag = self._prep_point()
        if tag is not None and tag not in self.results and waited < 150:
            time.sleep(0.5)
            return None
        self.review_t0 = None
        return {"type": "ready"}

    def _prep_point(self, serve_budget=90.0):
        """Start the search for the coming point's first shot (our serve or the return of its serve)."""
        g = self.g
        PL = self.PL
        n = len(g.points)
        leg = g.leg
        hold = int(leg["hold_from"])
        if leg["kind"] == "our_serve":
            tag = ("serve", n)
            k_hit = int(leg["ready"]) + 36
            self._launch(tag, PL.search_serve, PL.snapshot(g), hold + LEAD, k_hit, serve_budget, 14)
            return tag
        if leg["kind"] == "serve":
            tag = (n, len(g.legs))
            k0 = int(leg["launch"]) + LEAD
            self._launch(tag, PL.search_rally, PL.snapshot(g), k0, [], 40.0, 10)
            return tag
        return None

    # ------------------------------------------------------------------ playing
    def decide(self, K, st, tr):
        self._poll()
        g = self.g
        leg = g.leg
        n = len(g.points)
        if self.point_seen != n:
            self.point_seen = n
            self.review_t0 = None
            if (n == 0) or not any(t for t in self.jobs if (t[0] == n or t == ("serve", n))):
                self._prep_point(serve_budget=25.0)
        if leg["kind"] == "our_serve" and leg["state"] in ("held", "falling"):
            return self._our_serve(K, st, tr)
        # the shot coming to us: its search result
        if leg["state"] == "incoming":
            tag = (n, len(g.legs))
            if tag not in self.sent:
                if tag not in self.results and tag not in self.jobs:
                    k0 = K + LEAD + VIEW_EVERY * 2
                    self._launch(tag, self.PL.search_rally, self.PL.snapshot(g), k0, list(self.pending), 6.0, 4)
                r = self.results.get(tag)
                if r is not None and r.get("status") == "ok":
                    k_eff = K + LEAD
                    if leg["kind"] == "serve" and k_eff <= leg["launch"]:
                        return None
                    if k_eff < r["k0"]:
                        return None
                    cmd = dict(r["cmd"])
                    k_hit = r["k0"] + int(round(cmd["t"] / DT))
                    T = (k_hit - k_eff) * DT
                    if T < 0.25:
                        self.sent.add(tag)
                        return None
                    cmd["t"] = round(T, 4)
                    self.sent.add(tag)
                    return self._send(K, cmd)
                if r is not None and r.get("status") != "ok":
                    self.sent.add(tag)
                    log("no shot", r.get("status"))
            return None
        if leg["state"] == "to_opp" and leg.get("opp_hit_k") is not None and "opp_miss" not in leg \
                and not leg.get("opp_leave"):
            tag = (n, len(g.legs) + 1)
            k_o = int(leg["opp_hit_k"])
            kv = K
            while kv < k_o - 1:
                kv += VIEW_EVERY
            k0 = kv + LEAD
            self._launch(tag, self.PL.search_rally, self.PL.snapshot(g), k0, list(self.pending), 12.0, 8)
        return None

    def _our_serve(self, K, st, tr):
        g = self.g
        leg = g.leg
        n = len(g.points)
        tag = ("serve", n)
        sv = self.serve
        r = self.results.get(tag)
        deadline = int(leg["deadline"])
        ready = int(leg["ready"])
        if r is None:
            if tag not in self.jobs:
                self._prep_point()
            if K + LEAD < deadline - 60:
                return None
            r = {"status": "fallback"}
            self.results[tag] = r
        if r.get("status") != "ok":
            r = self._fallback_serve(K)
            self.results[tag] = r
        if "act_sent" not in sv:
            k_eff = K + LEAD
            D = self.PL.toss_d(r.get("toss_mode", "apex"))
            k_hit = max(int(r["k_hit"]), ready + LEAD + D, k_eff + 90)
            cmd = dict(r["act"])
            cmd["t"] = round((k_hit - k_eff) * DT, 4)
            sv["act_sent"] = K
            sv["k_hit"] = k_hit
            return self._send(K, cmd, replan=True)
        if "toss_sent" not in sv:
            com = st.get("command")
            if isinstance(com, dict) and isinstance(com.get("contact_in_s"), (int, float)):
                kh = K + int(round(com["contact_in_s"] / DT))
                if kh != sv["k_hit"]:
                    log("serve contact step differs", kh, sv["k_hit"])
                    sv["k_hit"] = kh
            k_t = K + LEAD
            d = sv["k_hit"] - k_t
            mode = r.get("toss_mode", "apex")
            D = self.PL.toss_d(mode)
            if k_t >= ready and (d <= D + VIEW_EVERY - 1 or K + LEAD + VIEW_EVERY >= deadline - 5):
                if d < D:
                    log("toss later than planned", d)
                tz = self.PL.toss_for(np.array(r["pc"]), k_t, sv["k_hit"], mode)
                if tz is None:
                    tz = (min(1.8, r["pc"][2] + 0.3), 0.0)
                cmd = {"type": "toss", "pos": [r["pc"][0], r["pc"][1], round(tz[0], 6)], "height": round(tz[1], 6)}
                sv["toss_sent"] = K
                return self._send(K, cmd)
        return None

    def _fallback_serve(self, K):
        g = self.g
        spot = np.array(g.spot, float)
        right = bool(g.leg["service_court_right"])
        pc = [float(spot[0] + 0.3), float(spot[1] + 0.55), 1.0]
        tx = -0.5 if right else 0.5
        v = np.array([tx - pc[0], 1.8 - pc[1], 3.0])
        v = v / np.linalg.norm(v) * 6.0
        n, vel, u = self.PL.racket_cmd(v, np.array([0.0, 0.0, -2.5]))
        act = {"type": "act", "t": 1.0, "pos": pc, "normal": [float(x) for x in n], "vel": [float(x) for x in vel],
               "base": [float(spot[0]), float(spot[1])]}
        return {"status": "ok", "act": act, "pc": pc, "k_hit": max(K + LEAD + 90, int(g.leg["ready"]) + 30)}

    # ------------------------------------------------------------------ entry
    def act(self, view):
        st, tr = view["state"], view["truth"]
        K = int(tr["k"])
        ph = st["phase"]
        try:
            self.sync(K, tr)
        except Exception:
            log("sync failed", traceback.format_exc())
        if ph == "finished":
            return None
        if ph == "unit_over":
            try:
                return self.review(K)
            except Exception:
                log("review failed", traceback.format_exc())
                return {"type": "ready"}
        try:
            return self.decide(K, st, tr)
        except Exception:
            log("decide failed", traceback.format_exc())
            return None
