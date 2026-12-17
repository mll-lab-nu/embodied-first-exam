"""Native frozen-core formal program evaluation, the world in lockstep (issue #631).

Production invocation requires a root-owned, private trusted source tree and runs
submitted code as nobody in a separate process, inside a no-network verifier.
--unsafe-local is a functional-only development mode, never a production verdict.

The clock (issue #631: a fixed program got a different verdict on every run, because the world ran on the wall clock
while the program, the trusted planner and a duel's built-in seat computed): the formal match runs the core's realtime
service with the lockstep rule of the standard twins (their environment/sim/core/lockstep.py). The world advances one
control step at a time and only while every seat that plays lets it: the program's seat up to its next view (EVERY
control steps after its last answer took effect) and an accepted act up to its effect step (the step of the view it
answers, or that step + D with a declared reaction delay D); a built-in seat by its own open `wait` or act. Between
answers, and while an act is prepared, the world stands still: computing an answer costs no game time, and a program
whose answers depend only on its views plays the same match every time on a fixed seed. The world never runs faster
than the twin's clock either (at most one control step per dt x S of wall time, no catch-up after a pause), so a
program that also computes in threads of its own between answers keeps the twin's wall time per step (its answers, and
so its match, may then depend on the host's speed). Each answer is still limited to 5 s of wall time and the whole
match to the adapter's MATCH_WALL_S.

The execution scatter of the sports that have one is drawn with a private salt the verifier holds
(tools/fullsim/scatter_salt.txt in the trusted tree only; RO_SCATTER_SALT for the service and its workers, never in
the program's environment), so a program cannot re-derive it from the public seed (issue #631).
"""

from __future__ import annotations

import argparse
import errno
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from core.diaglog import jsonable
from core.realtime import RealtimeService
from core.sport import FINISHED, UNIT_OVER, Refused
from tools.fullsim.adapter import load
from tools.fullsim.isolation import FALLBACK, UID_DROP, Fallback, uid_mapped
from tools.fullsim.program import Program, end_uid_processes, sanitize
from tools.fullsim.session import FROZEN, ROOT, match_config, plain, plugin, plugin_path


class NoRenderSport:
    """The sport without its render workers (no cameras here); its other workers (a planner, e.g. badminton's stroke
    plans) run as in the twin's service."""

    def __init__(self, sport):
        self.sport = sport
        self.workers = tuple(w for w in getattr(sport, "workers", ()) if w != "render")

    def __getattr__(self, name):
        return getattr(self.sport, name)


LOCKSTEP_RULE = ("the formal match runs in lockstep on the twin's clock: the world advances only between your "
                 "program's answers, up to the next view (EVERY control steps after your last answer took effect) "
                 "and, for an accepted act, up to the step at which it takes effect (the step of the view it "
                 "answers, or that step + D with a declared reaction delay D), and never faster than one control "
                 "step per pace_s of wall time; while your program computes an answer and while an act is prepared "
                 "it stands still. A built-in seat is held to the same rule. After every unit the world freezes for "
                 "the reviews as before")
SALT_FILE = ROOT / "tools" / "fullsim" / "scatter_salt.txt"   # the trusted tree only (never the agent's or /opt/dev)


def private_salt() -> str:
    """The execution scatter's private salt (hex), or "" where this tree has none (development)."""
    try:
        salt = SALT_FILE.read_text().strip().lower()
    except FileNotFoundError:
        return ""
    if not salt or any(c not in "0123456789abcdef" for c in salt):
        raise ValueError("tools/fullsim/scatter_salt.txt: a hex salt required")
    return salt


class FullSimService(RealtimeService):
    """Original act/ready/referee/replay on the lockstep clock (core/lockstep.py of the standard twins: the world
    advances only while every seat that plays lets it); explicit full-state observation adapter (the sport's truth
    hook)."""

    truth = None  # set per instance: the adapter's truth(match)

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.waits = {s: [] for s in self.cfg.seats}      # seat -> target steps of its open waits / advances
        self.inflight = {s: 0 for s in self.cfg.seats}    # seat -> act calls not yet returned (or reserved)
        self.reserved = {s: 0 for s in self.cfg.seats}    # seat -> acts counted in flight before their call starts
        self.last_step = 0.0                              # wall time of the last control step (the pace)

    def spec_core(self):
        out = super().spec_core()
        t = dict(out.get("timing") or {})
        # period_s None: an act takes effect at the step of the view it answers (+ D), whatever the program's wall
        # time (core/local.py's rule); pace_s: the wall time the world takes per control step at the fastest
        t.update(clock="lockstep", period_s=None, slowdown=None, pace_s=self.period, policy="lockstep",
                 rule=LOCKSTEP_RULE)
        out["timing"] = t
        out["decision_rule"] = ("program play: your own program answers each view; one act per seat and entity in "
                                "flight; the world waits for you between views")
        return out

    def reserve(self, seat, n):
        """The acts of one answer count as in flight before their calls start (several run in threads): no step
        is taken until every one of them is queued for its effect step or answered."""
        with self.cond:
            self.inflight[seat] += n
            self.reserved[seat] += n

    def act(self, seat, body):
        with self.cond:
            if self.reserved[seat] > 0:
                self.reserved[seat] -= 1
            else:
                self.inflight[seat] += 1
        try:
            return super().act(seat, body)
        finally:
            with self.cond:
                self.inflight[seat] -= 1
                self.cond.notify_all()

    def observe(self, seat, body=None):
        """The realtime observation without its wall-clock fields (obs_id, obs_age_wall_s, render_wall_s): in lockstep
        they carry no information, and a built-in player that reads them (an act's arrival step estimated from the
        frame's age) would make the match depend on the host's speed. Without an obs_id a built-in player plays as in
        process (core/local.py)."""
        code, out = super().observe(seat, body)
        if isinstance(out, dict) and isinstance(out.get("observation"), dict):
            out["observation"] = {k: v for k, v in out["observation"].items() if k != "obs_id" and "wall" not in k}
        return code, out

    def wait(self, seat, body):
        """A built-in seat's `wait {dt}`: the world may advance up to dt game seconds for it (core/lockstep.py)."""
        try:
            d = float(body.get("dt", 0))
        except (TypeError, ValueError, OverflowError):
            d = math.nan
        if not math.isfinite(d) or not 0 < d <= 1:
            return 400, {"error": "dt must be 0..1 game seconds"}
        since = self.team_since(body)
        with self.cond:
            target = self.m.k + int(math.ceil(d / self.m.dt))   # as core/realtime.py and core/lockstep.py
        self.advance(seat, target)
        with self.cond:
            return 200, {"now": self.state(seat, since=since)}

    def advance(self, seat, target, timeout=None):
        """Let the world run up to step `target` for this seat (an open wait), until it is there, the unit ends or
        the match is over (or `timeout` wall seconds pass)."""
        end = None if timeout is None else time.monotonic() + max(0.0, timeout)
        with self.cond:
            unit = self.m.unit()
            self.waits[seat].append(target)
            self.cond.notify_all()
            try:
                while self.phase == "running" and self.m.unit() == unit and self.m.k < target:
                    if end is not None and time.monotonic() >= end:
                        break
                    self.cond.wait(.5)
            finally:
                self.waits[seat].remove(target)

    def may_step(self) -> bool:
        """With the lock held: every seat that plays lets the world take the next step, and no act is being
        prepared (core/lockstep.py)."""
        k = self.m.k
        playing = [s for s in self.cfg.seats if not self.seats[s].retired]
        for s in playing:
            if self.inflight[s] > sum(1 for (ss, _e) in self.pending if ss == s):
                return False                    # an act of this seat is still being prepared (or answered)
        for s in playing:
            need = max(self.waits[s], default=k)
            for (ss, _e), item in self.pending.items():
                if ss == s:
                    need = max(need, max(k, int(item.get("earliest", 0))) + 1)
            if need <= k:
                return False
        return True

    def loop(self):
        """core/realtime.py's loop with the lockstep rule in place of the wall-clock schedule (core/lockstep.py)."""
        try:
            while True:
                with self.cond:
                    if self.phase == "over":
                        return
                    now = time.monotonic()
                    if self.phase in ("prepare", "review"):
                        if self.resume_at is not None and now >= self.resume_at:
                            if self.m.phase().state == UNIT_OVER:
                                self.ep.write("resume", k=self.m.k)
                                self.m.resume()
                            now, epoch = time.monotonic(), time.time()
                            for st in self.seats.values():
                                st.meter.begin_segment(epoch)
                                st.ready = False
                            self.phase, self.anchor, self.segment_start = "running", (now, self.m.k), now
                            self.resume_at = self.ready_deadline = None
                            self.ep.write("run", k=self.m.k, started_epoch=epoch)
                            self.bc.event("run")
                            self.cond.notify_all()
                        elif self.ready_deadline and now > self.ready_deadline:
                            self.timeout()
                            continue
                        else:
                            self.cond.wait(.01)
                            continue
                    if not self.may_step():
                        self.cond.wait(.05)
                        continue
                    wait = self.last_step + self.period - time.monotonic()
                    if wait > 0:                        # never faster than the twin's clock (no catch-up)
                        self.cond.wait(min(wait, .02))
                        continue
                    self.last_step = time.monotonic()
                    # the acts of one boundary in a fixed order (seat, entity), not in the order their threads queued
                    # them: the record (commands_sha) is then the same on every run too
                    self.pending = dict(sorted(self.pending.items(), key=lambda kv: (str(kv[0][0]), str(kv[0][1]))))
                    try:                                # Embodied First Exam: the control step itself
                        self.apply_pending()
                        events = self.m.step()
                    except Exception as exc:  # noqa: BLE001
                        exc.rcb_where = "world_step"    # its own `where` in final.json errors (tests/grade.py)
                        raise
                    if events:
                        self.diag("event", k=self.m.k, events=jsonable(events))
                    self.bc.frame(force=self.m.phase().state != "playing")
                    self.run_steps += 1
                    self.lates.append(0.0)              # no wall schedule: never late
                    ph = self.m.phase()
                    if ph.state != "playing":
                        for s, _e in self.pending:
                            self.seats[s].count("dropped")
                        self.drop_all("unit_over")
                        self.ep.write("unit_over", k=self.m.k, unit=self.m.unit(), reason=ph.reason)
                        self.bc.event("unit_over", unit=self.m.unit(), reason=ph.reason, scores=self.m.scores())
                        if ph.state == FINISHED:
                            self.end("match_over")
                        else:
                            self.phase = "review"
                            self.run_wall += time.monotonic() - self.segment_start
                            self.segment_start = None
                            self.ready_deadline = time.monotonic() + float(os.environ.get("READY_TIMEOUT_S", "60"))
                            if not self.due():
                                self.barrier()
                    self.cond.notify_all()
                    if self.m.k % 50 == 0 or self.phase != "running":
                        self.write_final()
        except Exception as exc:  # noqa: BLE001
            self.failure(getattr(exc, "rcb_where", "world"), exc)

    def extra_final(self):
        out = super().extra_final()
        out.update(clock="lockstep", timing_policy="lockstep")
        out["sim_lag"] = {"late_max_s": 0.0, "late_p99_s": 0.0, "run_steps": self.run_steps,
                          "run_sim_s": self.run_steps * self.m.dt, "run_wall_s": self.run_wall, "period_s": self.period}
        return out

    def observation(self, seat, query=None, since=None):
        obs = super().observation(seat, query, since)
        obs["truth"] = plain(self.truth(self.m))
        return obs

    def camera_job(self, seat, query=None):
        return None, {}

    def draw(self, seat, job):
        return None


def commands_of(cmd, limit):
    """A program's answer to one view: None, one command (a dict) or a list of at most `limit` commands; `ready` only
    alone."""
    if cmd is None:
        return []
    cmds = cmd if isinstance(cmd, list) else [cmd]
    if len(cmds) > limit:
        raise ValueError(f"at most {limit} command(s) per view")
    if any(not isinstance(c, dict) for c in cmds):
        raise TypeError("a command must be an object (or a list of objects, or null)")
    if len(cmds) > 1 and any(c.get("type") == "ready" for c in cmds):
        raise ValueError("ready comes alone")
    return cmds


def brief(reply):
    """A reply as decisions.jsonl keeps it: without the full world state (`now`, with the truth) the service attaches,
    only its step (a whole soccer match would otherwise write ~150 MB)."""
    if isinstance(reply, dict) and isinstance(reply.get("now"), dict):
        return {**{k: v for k, v in reply.items() if k != "now"}, "now_step": reply["now"].get("step")}
    return reply


def submit(service, cmds):
    """The commands of one view, as a player would send them over HTTP: `ready` alone; several actions (one per
    entity, MAX_COMMANDS) concurrently, so that all of them can take effect at the same control-step boundary (the
    service keeps one act in flight per seat and entity). Returns (code, reply) per command, in the list's order."""

    def one(cmd):
        if cmd.get("type") == "ready":
            return service.ready("A", {"why": "program review", "plan": "continue same policy"})
        try:
            return service.act("A", cmd)
        except Refused as exc:
            return exc.code, {"error": str(exc)}

    if len(cmds) <= 1:
        return [one(c) for c in cmds]
    results = [None] * len(cmds)

    def run(i):
        try:
            results[i] = one(cmds[i])
        except Exception as exc:  # noqa: BLE001 -- re-raised below, in the caller's thread
            results[i] = exc

    threads = [threading.Thread(target=run, args=(i,), daemon=True) for i in range(len(cmds))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for r in results:
        if isinstance(r, Exception):
            raise r
    return results


def agent_sim_error(final: dict) -> bool:
    """#282 review (docs/protocol/running.md "Infrastructure failures", as in the standard-realtime twins): simulator
    errors of the control step itself (every errors[] entry where "world_step") after the program's first applied
    command are the program's result (a 0), never infrastructure; any other error of the trusted record stays infra."""
    # (#282 review round 4) the "replay" entry the service adds when its fresh-process replay of the journal fails (it
    # re-runs a failing command, not the failing step) and a "continuous_score" one follow from the program's error and
    # do not make it infrastructure (the rule for the live twins: a world_step error after the first command)
    errs = [e for e in (final.get("errors") or [])
            if not (isinstance(e, dict) and e.get("where") in ("replay", "continuous_score"))]
    applied = int(((final.get("seats") or {}).get("A") or {}).get("applied") or 0)
    return bool(errs) and applied > 0 and all(isinstance(e, dict) and e.get("where") == "world_step" for e in errs)


class _ProgramSimError(Exception):
    """agent_sim_error(final): graded before the replay check (the replay cannot agree with a match that ended in it)."""


def evaluate(policy, out, *, sport, level, seed, slowdown=None, wall_limit=None, unsafe_local=False, dev_root=None):
    ad = load(sport)
    slowdown = ad.SLOWDOWN if slowdown is None else slowdown
    wall_limit = ad.MATCH_WALL_S if wall_limit is None else wall_limit
    if level not in ad.LEVELS or isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 100000:
        raise ValueError(f"opponent level {tuple(ad.LEVELS)} and a public seed below 100000 required")
    if not unsafe_local and os.geteuid() != 0:
        raise PermissionError("formal evaluation requires verifier root; use --unsafe-local only for local smoke")
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    out.chmod(0o700)
    dev_root = Path(dev_root or ROOT).resolve()
    if not unsafe_local:
        if ROOT.stat().st_uid != 0 or ROOT.stat().st_mode & 0o077:
            raise PermissionError("trusted source root must be root-owned with mode 0700")
        if dev_root == ROOT:
            raise PermissionError("the unprivileged program must use the separate public development tree")
    os.environ.update(
        PLAYER_MODE_A="unmetered",
        RCB_ACT_RULE="program",
        RCB_BROADCAST="0",
        RCB_RENDER_VIDEO="0",
        READY_TIMEOUT_S=str(ad.READY_TIMEOUT_S),
        START_TIMEOUT_S="30",
        RO_REPLAY_TIMEOUT_S=str(ad.REPLAY_TIMEOUT_S),
        MUJOCO_GL="disable",
    )
    salt = "" if unsafe_local else private_salt()
    if salt:
        os.environ["RO_SCATTER_SALT"] = salt   # the service, its workers and its replay; the program's env is its own
    else:
        os.environ.pop("RO_SCATTER_SALT", None)
    started = time.monotonic()
    program = service = None
    reason = error = None
    leftover = False
    trusted_failure = None
    scratch_ready = False
    stage = "program"   # sanitize: the submission's own files
    refusals = calls = 0
    isolation = "unsafe-local" if unsafe_local else None
    fallback = None
    public = Path(tempfile.mkdtemp(prefix="tt-policy-"))
    public.chmod(0o755)
    try:
        sanitize(Path(policy).absolute(), public / "policy")
        scratch = public / "scratch"
        scratch.mkdir(mode=0o700)
        scratch_ready = True
        if not unsafe_local:
            # issue #619: uid 65534 may not exist (rootless, one uid mapped). Decided here, by the verifier, from its
            # own uid_map and its own chown, before the program starts; mapped: exactly the uid drop as before
            isolation = UID_DROP if uid_mapped(65534) else FALLBACK
            if isolation == UID_DROP:
                try:
                    os.chown(scratch, 65534, 65534)
                except OSError as exc:
                    if exc.errno != errno.EINVAL:
                        raise
                    isolation = FALLBACK
            if isolation == FALLBACK:   # no Landlock ABI >= 4 / seccomp notification: SandboxUnavailable (infra)
                fallback = Fallback(landlock=dict(
                    read_exec=[sys.base_prefix, sys.prefix, sys.base_exec_prefix, sys.exec_prefix,
                               os.path.dirname(os.path.realpath(sys.executable)), dev_root],
                    read=[public / "policy"], write=[scratch], protect=[ROOT, out, "/tests", "/logs"],
                    shared=["/dev/shm"]),   # nobody had it (multiprocessing semaphores); no verifier file
                    nproc=256)              # worker.py NPROC: the program's own tasks, as for nobody
        stage = "trusted"   # #282 review round 4: what fails from here to the program's load is infra
        cfg = match_config(ad, level, seed, slowdown)
        service = FullSimService(
            NoRenderSport(plugin(ad.SPORT).SPORT),
            str(plugin_path(ad.SPORT)),
            cfg,
            out / "match",
            clock_s=wall_limit,
        )
        service.truth = ad.truth
        service.write_final()
        loop = threading.Thread(target=service.loop, daemon=True)
        loop.start()
        _, spec = service.spec("A")
        spec.update(cfg=cfg.to_json(), frozen_commit=FROZEN)
        stage = "program"
        program = Program(
            public / "policy/program.py",
            out,
            {"spec": plain(spec), "setting": "fullsim-program/1", "max_commands": ad.MAX_COMMANDS},
            worker_root=dev_root,
            identity=None if unsafe_local or fallback is not None else 65534,
            workdir=scratch,
            cpu_s=int(wall_limit) + 30,  # RLIMIT_CPU: the match cutoff (+ load)
            sandbox=fallback,
        )
        service.ready("A", {"why": "submitted program loaded", "plan": "closed-loop policy"})
        next_at = 0
        decisions = (out / "decisions.jsonl").open("w")
        while service.phase != "over":
            if time.monotonic() - started >= wall_limit:
                reason = "policy_wall_timeout"
                break
            if service.phase == "running" and service.m.k < next_at:
                # lockstep: the world runs up to the next view for the program's seat, then waits for it
                service.advance("A", next_at, timeout=wall_limit - (time.monotonic() - started))
                continue
            stage = "trusted"
            code, observed = service.observe("A", {})
            if code != 200:
                if service.phase == "over":
                    break
                trusted_failure = f"trusted observe failed: {code}"   # the service's own failure: infra, not the program's
                raise RuntimeError(trusted_failure)
            st = observed["now"]
            truth = st.pop("truth")
            unit = service.m.unit()
            view = {
                "state": {
                    **st,
                    "service_phase": st["phase"],
                    "phase": {"review": "unit_over", "running": "playing", "over": "finished"}.get(
                        st["phase"], st["phase"]
                    ),
                },
                "truth": truth,
                "scores": service.m.scores(),
                "observation": observed["observation"],
            }
            deadline = time.monotonic() + 5
            stage = "program"
            program.send(view, timeout=5)
            calls += 1
            message = None
            while message is None and service.phase != "over":
                message = program.poll()
                if time.monotonic() > deadline:
                    raise TimeoutError("program call exceeded 5s")
                time.sleep(0.001)
            if service.phase == "over":
                break
            if not isinstance(message, dict) or set(message) != {"command"}:
                raise ValueError("one command response per observation required")
            cmds = commands_of(message["command"], ad.MAX_COMMANDS)
            if unit != service.m.unit():
                decisions.write(json.dumps({"seen": st["step"], "dropped": "unit_over"}) + "\n")
                continue
            acts = sum(1 for c in cmds if c.get("type") != "ready")
            if acts:
                service.reserve("A", acts)      # no step until every act of this answer is queued or answered
            for cmd, (code, reply) in zip(cmds, submit(service, cmds)):
                refusals += int(code != 200)
                decisions.write(
                    json.dumps(plain({"seen": st["step"], "command": cmd, "code": code, "reply": brief(reply)})) + "\n"
                )
            next_at = service.m.k + ad.EVERY
        decisions.close()
    except Exception as exc:  # noqa: BLE001 -- untrusted program failures become an explicit zero, not a forged win
        reason, error = "policy_error", f"{type(exc).__name__}: {exc}"
        if trusted_failure is None and (stage == "trusted" or (program is None and isinstance(exc, OSError)
                                                                and stage == "program" and scratch_ready)):
            # the service or its observation, or the program's process could not be started (the trusted
            # interpreter and its tree: a submission cannot make Popen fail), not the program
            trusted_failure = f"{type(exc).__name__}: {exc}"
    finally:
        if program is not None:
            try:
                program.close()
            except Exception:  # noqa: BLE001 -- the sweep below ends whatever is left
                pass
        if fallback is not None:   # every process with the fallback's mark (below this one), not kill(-1) as root
            leftover = not fallback.end_processes(rounds=50, min_s=30.0, keep=(program.p.pid,) if program else ())
            fallback.close()
        elif not unsafe_local:
            leftover = not end_uid_processes(65534)  # a survivor: the program's 0 (it evaded the sweep), never a crash
        if service is not None and service.phase != "over":
            service.collect()
        if service is not None:
            # Wait under the service's lock: its finalize thread sets `finalized` and rewrites final.json (the replay's
            # verdict) in one critical section, so reading the flag without the lock could read the old final.json.
            deadline = time.monotonic() + ad.REPLAY_TIMEOUT_S + 50
            with service.cond:
                while not service.finalized and time.monotonic() < deadline:
                    service.cond.wait(timeout=1.0)
        try:
            shutil.rmtree(public, ignore_errors=True)
        except Exception:  # noqa: BLE001 -- e.g. RecursionError
            pass
    result = {
        "success": 0,
        "valid": 0,
        "deterministic": 0,
        "infra_error": 0,
        "policy_error": int(error is not None),
        "calls": calls,
        "refused": refusals,
        "level": level,
        "seed": seed,
        "slowdown": slowdown,
        "replays": 0,
        "isolation_checked": int(not unsafe_local),
        "isolation_fallback": int(isolation == FALLBACK),   # issue #619: the program ran without uid 65534
        "processes_left": int(leftover),
    }
    diagnostics = {
        "sport": ad.SPORT,  # reward.json holds numbers only (Harbor parses every value)
        "reason": reason,
        "error": error,
        "frozen_commit": FROZEN,
        "timing": "core.realtime.RealtimeService on the lockstep clock (issue #631); full-state/no-render adapter",
        "scatter_salt": bool(salt),
        "wall_s": time.monotonic() - started,
        "unsafe_local": unsafe_local,
        "isolation": fallback.describe() if fallback is not None else isolation,   # uid-drop / landlock-fallback
    }
    try:
        if service is not None:
            final = json.loads((out / "match/final.json").read_text())
            if not final.get("graded_ready"):
                raise ValueError("the service's final.json is not graded yet (replay unfinished)")
            if agent_sim_error(final):
                raise _ProgramSimError
            # One replay (#282 review, decision 4): the original service's own fresh-process replay of the journal,
            # which wrote replay_check.json and the verdict in final.json; both must agree with the live match.
            rep = json.loads((out / "match/replay_check.json").read_text())
            equal = bool(
                final["deterministic"]
                and rep.get("state_sha") == final["state_sha"]
                and rep.get("scores") == final["scores"]
                and rep.get("k") == final["steps"]
                and rep.get("winner") == final["match_winner"]
                and rep.get("commands_sha") == final["commands_sha"]
            )
            valid = bool(
                final["valid_trial"] and final["reason"] == "match_over" and equal and not error and not reason
            )
            result.update(
                success=int(valid and final["match_winner"] == "A"),
                valid=int(valid),
                deterministic=int(equal),
                # the trusted record's own errors are infra unless they are the program's (agent_sim_error); a
                # replay that disagrees with the live match is the simulator's (the program cannot reach it): infra
                infra_error=int((bool(final["errors"]) and not agent_sim_error(final)) or not equal
                                or trusted_failure is not None),
                replays=1,
                points_for=final["scores"]["A"],
                points_against=final["scores"]["opponent"],
                steps=final["steps"],
                late_max_s=final["sim_lag"]["late_max_s"],
            )
            diagnostics.update(
                final_reason=final["reason"],
                source_sha=final["source_sha"],
                continuous=final.get("continuous"),
            )
    except _ProgramSimError:   # a simulator error of the control step after the program's first command: its 0
        result.update(success=0, valid=1, infra_error=int(trusted_failure is not None), replays=1)
        diagnostics.update(final_reason=final.get("reason"), agent_sim_error=1)
    except Exception as exc:  # noqa: BLE001 -- a verification failure is an infra error, never a crash
        result.update(success=0, valid=0, infra_error=1)
        diagnostics["verification_error"] = f"{type(exc).__name__}: {exc}"
    if trusted_failure is not None:   # the trusted side failed (also before the service came up): infra
        result.update(success=0, valid=0, infra_error=1)
        diagnostics["trusted_failure"] = trusted_failure
    if leftover:   # the program's processes outlived the sweep (RLIMIT_NPROC, kill(-1) rounds): its 0, not a retry
        result.update(success=0, valid=0)
        diagnostics["verification_error"] = ("processes of the program survived the fallback's sweep"
                                             if fallback is not None else "processes of the program's user survived kill(-1)")
    (out / "reward.txt").write_text(str(result["success"]) + "\n")
    (out / "reward.json").write_text(json.dumps(result, indent=2))
    (out / "diagnostics.json").write_text(json.dumps(diagnostics, indent=2))
    return result


def main():
    p = argparse.ArgumentParser(__doc__)
    p.add_argument("--sport", required=True, help="the adapter: tools/fullsim/sports/<sport>.py")
    p.add_argument("--policy", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--level", type=int, required=True)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--dev-root", type=Path)
    p.add_argument("--wall-limit", type=float, help="default: the adapter's MATCH_WALL_S")
    p.add_argument("--slowdown", type=float, help="default: the adapter's SLOWDOWN (the twin's)")
    p.add_argument("--unsafe-local", action="store_true")
    args = p.parse_args()
    result = evaluate(
        args.policy,
        args.out,
        sport=args.sport,
        level=args.level,
        seed=args.seed,
        dev_root=args.dev_root,
        wall_limit=args.wall_limit,
        slowdown=args.slowdown,
        unsafe_local=args.unsafe_local,
    )
    print(json.dumps(result))


if __name__ == "__main__":
    main()
