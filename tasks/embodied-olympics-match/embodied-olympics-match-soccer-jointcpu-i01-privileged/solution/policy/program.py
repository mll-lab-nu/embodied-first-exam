"""Select team tactics with private rollouts and send short, feedback-corrected joint trajectories."""

import copy
import time

import mujoco
import numpy as np
from tools.fullsim.session import Session
from tactics import Policy


def clone_world(w):
    # Share immutable model/weights. Each branch needs its own solver, motor and referee state.
    shared = [w.m, w.rob, w.pol.model, w.pol.torch, w._kin, w._settled, w.kick_geom]
    memo = {id(x): x for x in shared}
    memo[id(w.d)] = copy.copy(w.d)
    memo[id(w.hist)] = copy.copy(w.hist)
    if w.review_hist is not None:
        memo[id(w.review_hist)] = list(w.review_hist)
    for x in (w.events, w.goals, w.stops):
        memo[id(x)] = list(x)
    return copy.deepcopy(w, memo)


def clone_controller(p):
    memo = {id(x): x for x in (p.layers, p.mean, p.den)}
    return copy.deepcopy(p, memo)


def local_view(w):
    truth = w.truth_full("A")
    truth.update(k=w.k, qpos=w.d.qpos, qvel=w.d.qvel)
    return {
        "truth": truth,
        "state": {
            "phase": "playing",
            "referee": w.referee("A"),
            "robots": {i: {"held_s": max(0, w.held.get("A" + i, 0) - w.k) * 0.02} for i in ("1", "2")},
        },
    }


PERIOD = 12
LEAD = 2


def play_step(w, p, view=None):
    rows = {}
    actions = p.act(local_view(w) if view is None else view)
    for a in actions if w.k % PERIOD >= LEAD else ():
        name = a["entity"]
        row = [round(x, 5) for x in a["q"]]
        rows[name] = row
        w._set_prog("A" + name, {"type": "joints", "q": row})
    w.advance()
    return rows


class MatchPolicy:
    def __init__(self, cfg):
        self.w = Session("soccer", level=cfg["level"], seed=cfg["seed"]).match.w
        self.p = Policy()
        self.search = None
        self.reviewed = -1
        self.expected = {}
        self.checkpoint = None
        self.packet = []
        self.rng = np.random.default_rng(cfg["seed"])
        self.best = None

    def start_search(self):
        self.search = None
        self.best = None
        self.attempt = 0
        self.started = time.monotonic()

    def choose(self, budget, max_attempts):
        """Search from the observed restart in short slices so the review stays responsive."""
        end = time.monotonic() + budget
        while time.monotonic() < end:
            if self.search is None:
                candidate = clone_controller(self.p)
                if self.attempt:
                    candidate.speed = self.rng.uniform(0.88, 1.85)
                    candidate.cover = self.rng.uniform(0.85, 3.3)
                    candidate.approach = self.rng.uniform(0.23, 0.60)
                    candidate.aim = self.rng.uniform(-0.8, 0.85)
                    candidate.leadtime = self.rng.uniform(0.08, 0.52)
                self.attempt += 1
                w = clone_world(self.w)
                w.resume()
                self.search = (w, clone_controller(candidate), candidate)
            w, p, original = self.search
            play_step(w, p)
            age = w.k - self.w.k
            diff = w.score["A"] - w.score["B"] - (self.w.score["A"] - self.w.score["B"])
            if w.stopped or w.done or age >= (650 if self.attempt <= 8 else 1500):
                value = diff * 100 + w.ball_xy()[0] - age * 0.0005
                if self.best is None or value > self.best[0]:
                    self.best = (value, original)
                self.search = None
                if diff > 0 or self.attempt >= max_attempts or time.monotonic() - self.started > 85:
                    self.p = self.best[1]
                    return True
        return False

    def sync(self, view):
        tr = view["truth"]
        w = self.w
        k = tr["k"]
        while w.k < k:
            if w.stopped:
                w.resume()
            if w.done:
                break
            w.advance()
        if w.k != k or not np.array_equal(w.d.qpos, tr["qpos"]):
            if not self.recover_packet(view):
                self.repair(view)

    def recover_packet(self, view):
        # Infer delivery timing from the observed pose if the previous packet arrived late.
        if self.checkpoint is None:
            return False
        start, controller = self.checkpoint
        end = view["truth"]["k"]
        gap = end - start.k
        if not 0 <= gap <= 12:
            return False
        candidates = [(0, 0), (1, 1), (0, 1), (1, 0), (2, 2), (1, 2), (2, 1), (3, 3)]
        for delay in candidates:
            w = clone_world(start)
            p = clone_controller(controller)
            for j in range(gap):
                if w.stopped or w.done:
                    break
                p.act(local_view(w))
                for cmd in self.packet:
                    name = "A" + cmd["entity"]
                    if j == delay[int(name[-1]) - 1] and not w.on_bench(name) and w.fallen[name] is None:
                        w._set_prog(name, cmd)
                w.advance()
            if (
                w.k == end
                and np.array_equal(w.d.qpos, view["truth"]["qpos"])
                and np.array_equal(w.d.qvel, view["truth"]["qvel"])
            ):
                self.w, self.p = w, p
                return True
        return False

    def repair(self, view):
        tr = view["truth"]
        w = self.w
        w.k = tr["k"]
        w.d.qpos[:] = tr["qpos"]
        w.d.qvel[:] = tr["qvel"]
        mujoco.mj_forward(w.m, w.d)
        ref = view["state"]["referee"]
        w.score.update(A=ref["score"]["us"], B=ref["score"]["them"])
        w.period = ref["period"]
        w.period_k = round(ref["clock_s"] / 0.02)
        w.state = ref["state"]
        w.done = False
        w.stopped = None
        for r, st in tr["robots"].items():
            n = ("A" if r.startswith("us") else "B") + r[-1]
            if not st["fallen"]:
                w.fallen[n] = None
            elif w.fallen[n] is None:
                w.fallen[n] = w.k
            pen = ref["penalties"].get(r)
            if pen is None:
                w.penalty[n] = None
            else:
                remaining = pen["remaining_s"]
                w.penalty[n] = dict(
                    until=w.k + round((remaining or 0) / 0.02), why=pen["why"], pso=remaining is None
                )
            if n[0] == "A":
                s = view["state"]["robots"][n[-1]]
                w.jrow[n] = np.array(s["row"])
                w.held[n] = w.k + round(s["held_s"] / 0.02)
            w.jplan[n] = None

    def act(self, view):
        tr = view["truth"]
        k = tr["k"]
        review = view["state"]["phase"] == "unit_over"
        if not review and k in self.expected and np.array_equal(tr["qpos"], self.expected[k]):
            return None
        self.expected.clear()
        self.sync(view)
        if review:
            if self.reviewed != k:
                self.p.act(view)
                self.start_search()
                self.reviewed = k
            if not self.choose(0.8, 18):
                return None
            self.w.resume()
            return {"type": "ready"}
        if self.w.stopped:
            self.w.resume()
        # The beginning of each interval leaves two ticks for the packet to arrive.
        # The old interval has expired, so early or on-time delivery gives the same rows.
        offset = k % PERIOD
        stop = k + PERIOD - offset
        self.checkpoint = (clone_world(self.w), clone_controller(self.p))
        available = [
            i
            for i in ("1", "2")
            if not tr["robots"]["us" + i]["bench"] and not tr["robots"]["us" + i]["fallen"]
        ]
        rows = {}
        begins = {}
        for iteration in range(stop - k):
            tick = self.w.k
            step = play_step(self.w, self.p, view if iteration == 0 else None)
            for i, row in step.items():
                if i in available:
                    begins.setdefault(i, tick)
                    rows.setdefault(i, []).append(row)
            if self.w.stopped or self.w.done:
                break
            if self.w.k < stop:
                self.expected[self.w.k] = self.w.d.qpos.copy()
        self.packet = [
            dict(type="traj", entity=i, k0=begins[i], q=series) for i, series in rows.items() if series
        ]
        return self.packet


def make_policy(config):
    return MatchPolicy(config["spec"]["cfg"])
