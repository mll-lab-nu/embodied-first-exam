"""sessiond: PID 1 of a shared environment service container (one per service spec instance). Keeps a pool of workers
(worker.py), places sessions on them by reset level, and runs each session's collect hook in its worker.

Control API: HTTP over the Unix socket <inst>/sessiond.sock (a host dir mounted only into this container and read by
the broker). Never TCP.

  GET    /v1/state                          workers (state, loaded config_key, sessions served), capacity
  POST   /v1/workers        {n}             prewarm n workers (boot: imports, plugin runtime boot)
  POST   /v1/sessions       {sid, config_key, trial_dir, data, ctl_dir, files, env, open_timeout_s}
                                            place + open; blocks until the adapter serves (live); answers the level:
                                            seed (idle worker with this config loaded) > config (idle reusable worker,
                                            another config) > worker (prewarmed worker) > cold (a worker spawned now)
  POST   /v1/sessions/{sid}/finalize {timeout_s}   the spec's collect command in the session's worker
  DELETE /v1/sessions/{sid} {discard}       close: the worker returns to the pool (clean end, reuse spec) or exits

A reuse worker that crashes mid-session is replaced by a fresh-mode worker that resumes the episode from the session's
data dir (journal), up to restart_max, as compose's restart did. Abnormal ends never return a worker to the pool."""
from __future__ import annotations
import argparse, itertools, json, os, shutil, socket, stat, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import open_sims  # noqa: E402
import uds  # noqa: E402

LOCK = threading.RLock()


def return_dirs(trial: str) -> None:
    """Return writable directory trees to the host after the worker exits. Unlinking files
    only needs access to their parent. Never traverse a simulator's symlinks or its input layer."""
    def failed(exc):
        raise exc

    uid = os.stat(trial).st_uid
    for name in ("data", "ctl", "v"):
        tree = os.path.join(trial, name)
        if not os.path.isdir(tree):
            continue
        for _, _, files, fd in os.fwalk(tree, onerror=failed, follow_symlinks=False):
            st = os.fstat(fd)
            if st.st_uid != uid:
                os.fchown(fd, uid, -1)
            if st.st_mode & 0o700 != 0o700:
                os.fchmod(fd, (st.st_mode & 0o777) | 0o700)
            if name == "v":
                continue
            # Collect hooks may atomically publish root-owned mkstemp files with mode 0600.
            for record in {"final.json", "env_session.json"}.intersection(files):
                info = os.stat(record, dir_fd=fd, follow_symlinks=False)
                if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                    out = os.open(record, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                    try:
                        os.fchmod(out, 0o644)
                    finally:
                        os.close(out)


class W:
    def __init__(self, wid: str, mode: str, proc: subprocess.Popen):
        self.wid, self.mode, self.proc = wid, mode, proc
        self.state = "booting"           # booting | reserved (booting for one session) | idle | busy | dead
        self.port: int | None = None     # --ns off: the port of its open session
        self.config_key: str | None = None
        self.sid: str | None = None
        self.sessions = 0
        self.last_used = self.started = time.time()
        self.events: list[dict] = []
        self.cond = threading.Condition()
        self.ns = None

    def send(self, **cmd) -> None:
        self.proc.stdin.write((json.dumps(cmd) + "\n").encode()); self.proc.stdin.flush()

    def wait(self, pred, timeout: float) -> dict | None:
        end = time.time() + timeout
        with self.cond:
            while True:
                for i, e in enumerate(self.events):
                    if pred(e):
                        return self.events.pop(i)
                left = end - time.time()
                if left <= 0:
                    return None
                self.cond.wait(min(left, 1.0))


class Sessiond:
    def __init__(self, a):
        self.a = a
        self.spec = json.load(open(a.spec))
        self.reuse = self.spec.get("reuse", {}).get("level", "none")
        # a worker serves at most this many sessions, then is replaced (bounds what a reused runtime accumulates)
        self.max_sessions = int(self.spec.get("reuse", {}).get("max_sessions", 0)) or None
        cap = self.spec.get("capacity", {})
        self.max_workers = int(a.max_workers or cap.get("max_workers") or 4)
        self.idle_target = int(cap.get("idle_workers", 1))
        self.full_wait = float(cap.get("full_wait_s", 60))      # how long a session queues for a place before it fails (infra)
        # an idle worker past this is stopped (15 min), except the idle_target prewarmed workers without a scene
        self.idle_ttl = float(a.idle_ttl if a.idle_ttl is not None else cap.get("idle_ttl_s", 900))
        self.restart_max = int(self.spec.get("runtime", {}).get("restart_max", 6))
        self.workers: dict[str, W] = {}
        self.spawned: list[subprocess.Popen] = []        # every worker process not yet waited for
        self.sessions: dict[str, dict] = {}
        self.ids = itertools.count(1)
        self.slots = 0                   # workers about to be spawned (they count against max_workers)
        self.logdir = os.path.join(a.inst, "logs"); os.makedirs(self.logdir, exist_ok=True)
        work = getattr(a, "work", None) or a.inst
        self.scratch = os.path.join(work, "w"); os.makedirs(self.scratch, exist_ok=True)
        self.open_sims = open_sims.OpenSims(self, work, self.spec)

    # ---- workers
    def spawn(self, mode: str | None = None, boot: bool = True, state: str = "booting", keep: bool = False) -> W:
        """keep: it holds a kept start (open_sims.py) and is no place for a session."""
        mode = mode or ("reuse" if self.reuse in ("seed", "config") else "fresh")
        wid = f"w{next(self.ids)}"
        argv = [sys.executable, os.path.join(HERE, "worker.py"), "--wid", wid, "--mode", mode, "--spec", self.a.spec,
                "--logdir", self.logdir, "--ns", self.a.ns, "--scratch", self.scratch]
        plugin = self.spec.get("reuse", {}).get("plugin")
        if plugin and mode == "reuse":
            argv += ["--plugin", plugin]
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=HERE)
        self.spawned = [x for x in self.spawned if x.returncode is None] + [p]
        w = W(wid, mode, p); w.state = state
        with LOCK:
            if not keep:
                self.workers[wid] = w
        threading.Thread(target=self._events, args=(w,), daemon=True).start()
        if boot:
            try:
                w.send(op="boot")
            except OSError:
                pass                     # it died already: _wait_booted sees that
        return w

    def _free(self) -> int:
        """Worker slots left (LOCK held)."""
        return self.max_workers - len(self.workers) - self.slots

    def _spawn_slot(self, **k) -> W:
        """spawn() for a slot reserved under LOCK (self.slots)."""
        try:
            return self.spawn(**k)
        finally:
            with LOCK:
                self.slots -= 1

    def _spawn_free(self, n: int) -> None:
        """Spawn up to n workers, never more than the free slots (one slot reserved at a time)."""
        for _ in range(n):
            with LOCK:
                if self._free() <= 0:
                    return
                self.slots += 1
            self._spawn_slot()

    def _events(self, w: W) -> None:
        for line in w.proc.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("ev") == "hello":
                w.ns = ev.get("ns")
            if ev.get("ev") == "booted":
                with LOCK:
                    if w.state == "booting":
                        w.state = "idle"
            with w.cond:
                w.events.append(ev); w.cond.notify_all()
        w.proc.wait()
        with LOCK:
            w.state = "dead"
            self.workers.pop(w.wid, None)
        shutil.rmtree(os.path.join(self.scratch, w.wid), ignore_errors=True)      # its private root's writable layer
        with w.cond:
            w.events.append({"ev": "exit", "rc": w.proc.returncode}); w.cond.notify_all()
        s = self.sessions.get(w.sid)
        if s and s["wid"] == w.wid and w.proc.returncode != 0:
            threading.Thread(target=self._resume, args=(s,), daemon=True).start()

    def kill(self, w: W) -> None:
        try:
            w.send(op="quit")
        except OSError:
            pass
        try:
            w.proc.wait(2)
        except subprocess.TimeoutExpired:
            w.proc.kill()
            w.proc.wait()
        with LOCK:
            w.state = "dead"; self.workers.pop(w.wid, None)

    def ensure_idle(self) -> None:
        """Keep idle_target booted workers without a scene (prewarm), within max_workers."""
        with LOCK:
            spare = [w for w in self.workers.values() if w.state in ("booting", "idle") and w.config_key is None]
            n = self.idle_target - len(spare)
        self._spawn_free(n)

    def reap(self) -> None:
        """As PID 1, collect what killed sessions leave (their shells, their simulator): each would stay as a zombie and count
        against the container's process limit. Never a process that a Popen of ours waits for."""
        me = os.getpid()
        with LOCK:
            ours = {w.proc.pid for w in self.workers.values()} | {o.proc.pid for o in self.open_sims.all()}
        for d in os.listdir("/proc"):
            if d.isdigit() and int(d) not in ours:
                try:
                    with open(f"/proc/{d}/stat") as f:
                        state, parent = f.read().rsplit(")", 1)[1].split()[:2]
                    if state == "Z" and int(parent) == me and not any(p.pid == int(d) for p in self.spawned):
                        os.waitpid(int(d), os.WNOHANG)
                except (OSError, ValueError, IndexError):
                    pass

    def reclaim(self) -> None:
        """Idle reclaim, every few seconds: idle workers unused for idle_ttl are stopped; idle_target scene-free
        prewarmed workers stay (the oldest scene-holding ones go first)."""
        while True:
            time.sleep(min(5.0, max(0.5, self.idle_ttl / 4)))
            self.reap()
            now = time.time()
            with LOCK:
                idle = sorted((w for w in self.workers.values() if w.state == "idle"), key=lambda w: w.last_used)
                empty = [w for w in idle if w.config_key is None]
                keep = set(id(w) for w in empty[-self.idle_target:]) if self.idle_target > 0 else set()
                old = [w for w in idle if id(w) not in keep and now - w.last_used > self.idle_ttl]
                for w in old:
                    w.state = "dead"                # not placed any more
            for w in old:
                print(f"[sessiond] {w.wid}: idle {now - w.last_used:.0f}s, stopped", flush=True)
                self.kill(w)
            if old:
                self.ensure_idle()

    def state(self) -> dict:
        with LOCK:
            return {"workers": [{"wid": w.wid, "state": w.state, "mode": w.mode, "config_key": w.config_key, "sid": w.sid,
                                 "sessions": w.sessions, "ns": w.ns} for w in self.workers.values()],
                    "max_workers": self.max_workers, "reuse": self.reuse, "open": self.open_sims.state(),
                    "sessions": {k: {x: v.get(x) for x in ("state", "level", "wid")} for k, v in self.sessions.items()}}

    # ---- placement
    def place(self, ck: str) -> tuple[W, str]:
        """A worker for this session, marked busy in the same step that picks it (LOCK): nobody else can take or stop it."""
        waited: set[str] = set()
        end = time.time() + self.full_wait
        while True:
            full = False
            with LOCK:
                idle = [w for w in self.workers.values() if w.state == "idle"]
                hit = [w for w in idle if w.config_key == ck]
                scene = sorted((w for w in idle if w.config_key is not None), key=lambda x: x.last_used)
                fresh = [w for w in idle if w.config_key is None]
                if hit:
                    w = max(hit, key=lambda x: x.last_used); w.state = "busy"; return w, "seed"
                if self.reuse == "config" and scene:
                    scene[0].state = "busy"; return scene[0], "config"
                if fresh:
                    fresh[0].state = "busy"; return fresh[0], "worker"
                booting = [w for w in self.workers.values() if w.state == "booting" and w.wid not in waited]
                if not booting:
                    victim = None
                    if self._free() <= 0:
                        full = not scene
                        if scene:
                            victim = scene[0]; victim.state = "dead"      # evict the least recently used scene
                    if not full:
                        self.slots += 1
                        break
            if full:                             # every place is taken, maybe by a worker about to boot or to end: queue
                if time.time() >= end:
                    raise RuntimeError("no_capacity")
                time.sleep(0.05)
                continue
            waited.add(booting[0].wid)           # a prewarm in flight: wait for it rather than spawning another
            self._wait_booted(booting[0])
        if victim is not None:
            self.kill(victim)
        w = self._spawn_slot(state="reserved")
        if not self._wait_booted(w):
            self.kill(w)
            raise RuntimeError("worker_boot_failed")
        with LOCK:
            w.state = "busy"
        return w, "cold"

    def _wait_booted(self, w: W, timeout: float = 3600) -> bool:
        """Wait (without consuming events: several placements may wait on one prewarm) until w has booted or died."""
        end = time.time() + timeout
        while time.time() < end and w.proc.poll() is None:
            if any(e.get("ev") == "booted" for e in list(w.events)):
                return True
            time.sleep(0.05)
        return False

    def open(self, b: dict) -> tuple[int, dict]:
        sid = b["sid"]
        if sid in self.sessions:
            s = self.sessions[sid]
            return 200, {k: s.get(k) for k in ("sid", "state", "level", "wid", "timings")}
        t0 = time.time()
        ways = self.open_sims.ways(b)
        t_ways = time.time()
        try:
            w, level = self.place(b["config_key"])
        except RuntimeError as exc:
            self.open_sims.done(ways); self.open_sims.lives(ways, False)
            return 503, {"error": str(exc)}
        t_place = time.time(); timeout = float(b.get("open_timeout_s", 1800))
        s = dict(b, state="opening", level=level, wid=w.wid, restarts=0, timings={"place_s": round(t_place - t_ways, 3)},
                 open=ways["ways"], server=ways["server"], record=ways["record"], ways=ways)
        if ways["why"] != "off":
            s["timings"]["kept_start_s"] = round(t_ways - t0, 3)
        os.makedirs(b["ctl_dir"], exist_ok=True)
        try:
            os.remove(os.path.join(b["ctl_dir"], "ended"))
        except OSError:
            pass
        with LOCK:
            self.sessions[sid] = s; w.sid = sid
        ev = None
        if self._send_open(w, s):
            ev = w.wait(lambda e: e.get("ev") in ("live", "crashed", "exit") and e.get("sid", sid) == sid, timeout)
            # a crash while opening: the resume path (fresh worker) may still bring it up
            again = bool(ev) and (w.mode == "reuse" or ev["ev"] == "exit" and ev.get("rc") != 0)       # its process may have died of what is not the task's; a server that ended has not
            up = bool(ev) and (ev["ev"] == "live" or again and self._wait_resumed(s, timeout))
            s["forked"] = {"from": (ev or {}).get("forked"), "why_not": (ev or {}).get("why_not") or ways["why"]}
            s["sim"] = self._sim(s, w, ev or {})
        else:
            up = False
        with LOCK:
            up = up and self.sessions.get(sid) is s
            if up:
                s["state"] = "live"
            else:                                # the caller gets no session: nothing may stay behind for it
                s["state"] = "failed"
                if self.sessions.get(sid) is s:
                    del self.sessions[sid]
            held = [x for x in self.workers.values() if x.sid == sid]
        self.open_sims.lives(ways, up and s["restarts"] == 0)
        if not up:
            self.open_sims.done(ways)
            for x in held:
                self.kill(x)
            return_dirs(s["trial_dir"])
            threading.Thread(target=self.ensure_idle, daemon=True).start()
            return 500, {"error": "open_failed", "why": (ev or {}).get("why") or (f"no answer within {timeout:.0f} s" if not ev else str(ev)[:300]), "event": ev}
        s["timings"]["open_s"] = round(time.time() - t_place, 3)
        s["timings"]["start_s"] = round(time.time() - t0, 3)
        w.config_key = b["config_key"]
        return 201, {k: s.get(k) for k in ("sid", "state", "level", "wid", "timings", "sim", *(["forked"] if ways["why"] != "off" else []))}

    def _sim(self, s: dict, w: W, ev: dict) -> dict:
        """The simulator process this session got, for env_session.json. `kept`: a plugin's worker that had one already (its level() may say
        that it started anew)."""
        if s["restarts"]:                        # the worker it was sent to is gone: this is the one that serves
            live = s.get("live") or {}
            return {"kept": False, "worker": s["wid"], "pid": live.get("pid"), "sessions_before": 0, "started": s.get("restarted"), "why_new": ev.get("why_not") or "the process ended"}
        out = {"kept": False, "worker": w.wid, "pid": ev.get("pid"), "sessions_before": w.sessions, "started": round(w.started, 1)}
        if w.mode == "reuse":
            out["kept"] = w.sessions > 0 and not (ev.get("why_not") and not ev.get("forked"))
            out.update({k: v for k, v in (("why_new", None if out["kept"] else ev.get("why_not")), ("record", ev.get("record"))) if v})
        return out

    def _send_open(self, w: W, s: dict) -> bool:
        if self.a.ns == "off":                   # all workers share one network namespace
            with LOCK:
                used = {x.port for x in self.workers.values() if x is not w}
                w.port = None
                while w.port is None or w.port in used:
                    with socket.socket() as so:
                        so.bind(("127.0.0.1", 0)); w.port = so.getsockname()[1]
        try:
            w.send(op="open", sid=s["sid"], trial_dir=s["trial_dir"], data=s["data"], ctl_dir=s["ctl_dir"],
                   files=s.get("files", {}), env=s.get("env", {}), port=w.port, resuming=s.get("state") == "live",
                   **{k: s[k] for k in ("layers", "dirs", "read_only", "command", "cwd", "restart_max", "shm_mb", "collect", "open", "server", "record", "hold", "reuse") if s.get(k) is not None})
            return True
        except OSError:
            return False

    def _resume(self, s: dict) -> None:
        """The session's worker died: a fresh one resumes the episode, unless the session is closed or being collected
        (checked again when the new worker is there: close() may have run meanwhile). Its slot may exceed max_workers."""
        sid = s["sid"]
        on = lambda: self.sessions.get(sid) is s and s["state"] in ("opening", "live")  # noqa: E731
        with LOCK:
            if not on():
                return
            if s["restarts"] >= self.restart_max:
                s["state"] = "gave_up"; return
            s["restarts"] += 1
        w = self.spawn(mode="fresh", boot=False, state="busy")
        with LOCK:
            ok = on()
            if ok:
                w.sid = sid; s["wid"] = w.wid
        if not ok:
            self.kill(w); return
        ev = self._send_open(w, s) and w.wait(lambda e: e.get("ev") in ("live", "crashed", "exit"), float(s.get("open_timeout_s", 1800)))
        s.update(live=ev or {}, restarted=round(w.started, 1))
        s["resumed"] = bool(ev and ev["ev"] == "live")

    def _wait_resumed(self, s: dict, timeout: float) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if s.get("resumed"):
                return True
            if s["state"] == "gave_up" or (s.get("resumed") is False):
                return False
            time.sleep(0.2)
        return False

    def finalize(self, sid: str, b: dict) -> tuple[int, dict]:
        s = self.sessions.get(sid)
        if not s:
            return 404, {"error": "unknown session"}
        with LOCK:
            w = self.workers.get(s["wid"])
            if w is None:
                return 410, {"error": "session_lost"}
            s["state"] = "finalizing"
        t0 = time.time()
        w.send(op="finalize", timeout=float(b.get("timeout_s", 3600)))
        ev = w.wait(lambda e: e.get("ev") in ("finalized", "exit"), float(b.get("timeout_s", 3600)) + 30)
        s["state"] = "finalized"
        s["timings"]["finalize_s"] = round(time.time() - t0, 3)
        if not ev or ev["ev"] != "finalized":
            return 500, {"error": "finalize_failed", "event": ev}
        s["clean"] = bool(ev.get("clean"))
        return 200, {"rc": ev.get("rc"), "clean": s["clean"], "finalize_s": s["timings"]["finalize_s"]}

    def close(self, sid: str, b: dict) -> tuple[int, dict]:
        with LOCK:
            s = self.sessions.get(sid)
            if not s:
                return 404, {"error": "unknown session"}
            if s.get("state") == "closing":
                return 409, {"error": "closing"}
            s["state"] = "closing"
            w = self.workers.get(s["wid"])
        back = False
        if w is not None and b.get("discard"):
            # Abandoned sessions have no verdict to wait for. Quit kills the adapter's group.
            self.kill(w)
        elif w is not None:
            discard = (not s.get("clean") or s["restarts"] > 0 or w.mode != "reuse"
                       or (self.max_sessions is not None and w.sessions + 1 >= self.max_sessions))
            try:
                w.send(op="close", discard=discard)
            except OSError:
                pass                     # it just died: the wait sees its exit
            ev = w.wait(lambda e: e.get("ev") in ("closed", "exit"), 60)
            back = bool(ev and ev.get("reusable"))
            with LOCK:
                if back:
                    w.state = "idle"; w.sid = None; w.sessions += 1; w.last_used = time.time()
                else:
                    w.config_key = None
            if not back:
                try:
                    w.proc.wait(10)
                except subprocess.TimeoutExpired:
                    w.proc.kill()
                    w.proc.wait()
        ways = s.pop("ways", None)
        if ways is not None:
            self.open_sims.done(ways)
        try:
            return_dirs(s["trial_dir"])
        except OSError:
            # A retry may finish cleanup, but must never kill a worker now serving a sibling.
            with LOCK:
                s.update(state="cleanup", wid=None)
            raise
        with LOCK:
            self.sessions.pop(sid, None)
        threading.Thread(target=self.ensure_idle, daemon=True).start()
        return 200, {"returned_to_pool": back, "timings": s.get("timings"), "level": s.get("level")}

    # ---- API
    def route(self, m: str, p: str, b: dict):
        parts = p.strip("/").split("/")
        if m == "GET" and p == "/v1/state":
            return 200, self.state()
        if m == "POST" and p == "/v1/workers":
            self._spawn_free(int(b.get("n", 1)))
            return 200, self.state()
        if m == "POST" and p == "/v1/sessions":
            return self.open(b)
        if len(parts) == 4 and parts[:2] == ["v1", "sessions"] and parts[3] == "finalize" and m == "POST":
            return self.finalize(parts[2], b)
        if len(parts) == 3 and parts[:2] == ["v1", "sessions"] and m == "DELETE":
            return self.close(parts[2], b)
        return 404, {"error": "not found"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--inst", required=True, help="instance dir (holds sessiond.sock, logs/)")
    ap.add_argument("--work", help="disposable volume for overlay roots, caches and kept starts")
    ap.add_argument("--spec", required=True, help="runtime spec JSON (attach.py writes it)")
    ap.add_argument("--max-workers", type=int, default=0)
    ap.add_argument("--ns", choices=["auto", "off"], default="auto")
    ap.add_argument("--idle-ttl", type=float, default=None, help="seconds (default: spec capacity.idle_ttl_s, else 900)")
    a = ap.parse_args()
    d = Sessiond(a)
    import signal

    def _term(*_):
        for w in [*d.workers.values(), *d.open_sims.all()]:
            try:
                w.proc.kill()
            except OSError:
                pass
        os._exit(0)
    signal.signal(signal.SIGTERM, _term)
    threading.Thread(target=d.reclaim, daemon=True).start()
    uds.serve(os.path.join(a.inst, "sessiond.sock"), d.route)
    d.ensure_idle()
    print(f"[sessiond] ready: spec {d.spec.get('name')} reuse={d.reuse} max_workers={d.max_workers}", flush=True)
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
