"""sessiond: PID 1 of a shared environment service container (one per service spec instance). Keeps a pool of workers
(worker.py), places sessions on them by reset level, and runs each session's collect hook in its worker.

Control API: HTTP over the Unix socket <inst>/sessiond.sock (a host dir mounted only into this container and read by
the broker, efe-simd). Never TCP.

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
import argparse, itertools, json, os, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import uds  # noqa: E402

LOCK = threading.RLock()


class W:
    def __init__(self, wid: str, mode: str, proc: subprocess.Popen):
        self.wid, self.mode, self.proc = wid, mode, proc
        self.state = "booting"           # booting | idle | busy | dead
        self.config_key: str | None = None
        self.sid: str | None = None
        self.sessions = 0
        self.last_used = time.time()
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
        # an idle worker past this is stopped (D8: 15 min), except the idle_target prewarmed workers without a scene
        self.idle_ttl = float(a.idle_ttl if a.idle_ttl is not None else cap.get("idle_ttl_s", 900))
        self.restart_max = int(self.spec.get("runtime", {}).get("restart_max", 6))
        self.workers: dict[str, W] = {}
        self.sessions: dict[str, dict] = {}
        self.ids = itertools.count(1)
        self.logdir = os.path.join(a.inst, "logs"); os.makedirs(self.logdir, exist_ok=True)

    # ---- workers
    def spawn(self, mode: str | None = None, boot: bool = True) -> W:
        mode = mode or ("reuse" if self.reuse in ("seed", "config") else "fresh")
        wid = f"w{next(self.ids)}"
        argv = [sys.executable, os.path.join(HERE, "worker.py"), "--wid", wid, "--mode", mode, "--spec", self.a.spec,
                "--logdir", self.logdir, "--ns", self.a.ns]
        plugin = self.spec.get("reuse", {}).get("plugin")
        if plugin and mode == "reuse":
            argv += ["--plugin", plugin]
        p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=HERE)
        w = W(wid, mode, p)
        with LOCK:
            self.workers[wid] = w
        threading.Thread(target=self._events, args=(w,), daemon=True).start()
        if boot:
            w.send(op="boot")
        return w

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
        with w.cond:
            w.events.append({"ev": "exit", "rc": w.proc.returncode}); w.cond.notify_all()
        sid = w.sid
        if sid and sid in self.sessions and self.sessions[sid].get("state") in ("opening", "live") and w.proc.returncode != 0:
            threading.Thread(target=self._resume, args=(sid,), daemon=True).start()

    def kill(self, w: W) -> None:
        try:
            w.send(op="quit")
        except OSError:
            pass
        try:
            w.proc.wait(5)
        except subprocess.TimeoutExpired:
            w.proc.kill()
        with LOCK:
            w.state = "dead"; self.workers.pop(w.wid, None)

    def ensure_idle(self) -> None:
        """Keep idle_target booted workers without a scene (prewarm), within max_workers."""
        with LOCK:
            spare = [w for w in self.workers.values() if w.state in ("booting", "idle") and w.config_key is None]
            n = min(self.idle_target - len(spare), self.max_workers - len(self.workers))
        for _ in range(max(0, n)):
            self.spawn()

    def reclaim(self) -> None:
        """Idle reclaim, every few seconds: idle workers unused for idle_ttl are stopped; idle_target scene-free
        prewarmed workers stay (the oldest scene-holding ones go first)."""
        while True:
            time.sleep(min(5.0, max(0.5, self.idle_ttl / 4)))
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
                    "max_workers": self.max_workers, "reuse": self.reuse,
                    "sessions": {k: {x: v.get(x) for x in ("state", "level", "wid")} for k, v in self.sessions.items()}}

    # ---- placement
    def place(self, ck: str) -> tuple[W, str]:
        with LOCK:
            idle = [w for w in self.workers.values() if w.state == "idle"]
            hit = [w for w in idle if w.config_key == ck]
            if hit:
                w = max(hit, key=lambda x: x.last_used); w.state = "busy"; return w, "seed"
            if self.reuse == "config":
                other = [w for w in idle if w.config_key is not None]
                if other:
                    w = min(other, key=lambda x: x.last_used); w.state = "busy"; return w, "config"
            fresh = [w for w in idle if w.config_key is None]
            if fresh:
                w = fresh[0]; w.state = "busy"; return w, "worker"
            booting = [w for w in self.workers.values() if w.state == "booting" and w.config_key is None]
            victims = sorted((w for w in idle if w.config_key is not None), key=lambda x: x.last_used)
        if booting:                          # a prewarm in flight: wait for it rather than spawning another
            w = booting[0]
            self._wait_booted(w)
            with LOCK:
                if w.state == "idle" and w.config_key is None:
                    w.state = "busy"; return w, "worker"
        if len(self.workers) >= self.max_workers:
            if not victims:
                raise RuntimeError("no_capacity")
            self.kill(victims[0])            # evict the least recently used scene
        w = self.spawn()
        with LOCK:
            w.state = "booting-reserved"     # nobody else takes it while it boots
        self._wait_booted(w, reserved=True)
        with LOCK:
            if w.state != "idle":
                raise RuntimeError("worker_boot_failed")
            w.state = "busy"
        return w, "cold"

    def _wait_booted(self, w: W, reserved: bool = False, timeout: float = 3600) -> None:
        """Wait (without consuming events: several placements may wait on one prewarm) until w has booted or died."""
        end = time.time() + timeout
        while time.time() < end and w.proc.poll() is None:
            ev = any(e.get("ev") == "booted" for e in w.events)
            if ev:
                with LOCK:
                    if reserved and w.state == "booting-reserved":
                        w.state = "idle"
                return
            time.sleep(0.05)

    def open(self, b: dict) -> tuple[int, dict]:
        sid = b["sid"]
        if sid in self.sessions:
            s = self.sessions[sid]
            return 200, {k: s.get(k) for k in ("sid", "state", "level", "wid", "timings")}
        t0 = time.time()
        try:
            w, level = self.place(b["config_key"])
        except RuntimeError as exc:
            return 503, {"error": str(exc)}
        t_place = time.time()
        s = dict(b, state="opening", level=level, wid=w.wid, restarts=0, timings={"place_s": round(t_place - t0, 3)})
        os.makedirs(b["ctl_dir"], exist_ok=True)
        try:
            os.remove(os.path.join(b["ctl_dir"], "ended"))
        except OSError:
            pass
        self.sessions[sid] = s
        w.sid = sid
        self._send_open(w, s)
        ev = w.wait(lambda e: e.get("ev") in ("live", "crashed", "exit") and e.get("sid", sid) == sid, float(b.get("open_timeout_s", 1800)))
        if ev is None or ev["ev"] != "live":
            # a crash while opening: the resume path (fresh worker) may still bring it up
            ev2 = self._wait_resumed(sid, float(b.get("open_timeout_s", 1800)))
            if not ev2:
                s["state"] = "failed"
                return 500, {"error": "open_failed", "event": ev}
        s["state"] = "live"
        s["timings"]["open_s"] = round(time.time() - t_place, 3)
        s["timings"]["start_s"] = round(time.time() - t0, 3)
        w.config_key = b["config_key"]
        return 201, {k: s.get(k) for k in ("sid", "state", "level", "wid", "timings")}

    def _send_open(self, w: W, s: dict) -> None:
        w.send(op="open", sid=s["sid"], trial_dir=s["trial_dir"], data=s["data"], ctl_dir=s["ctl_dir"],
               files=s.get("files", {}), env=s.get("env", {}), fallback_port=s.get("fallback_port"))

    def _resume(self, sid: str) -> None:
        s = self.sessions[sid]
        if s["restarts"] >= self.restart_max:
            s["state"] = "gave_up"; return
        s["restarts"] += 1
        w = self.spawn(mode="fresh", boot=False)
        with LOCK:
            w.state = "busy"
        w.sid = sid; s["wid"] = w.wid
        self._send_open(w, s)
        ev = w.wait(lambda e: e.get("ev") in ("live", "exit"), float(s.get("open_timeout_s", 1800)))
        s["resumed"] = bool(ev and ev["ev"] == "live")

    def _wait_resumed(self, sid: str, timeout: float) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            s = self.sessions[sid]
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
        s = self.sessions.pop(sid, None)
        if not s:
            return 404, {"error": "unknown session"}
        w = self.workers.get(s["wid"])
        back = False
        if w is not None:
            discard = (bool(b.get("discard")) or not s.get("clean") or s["restarts"] > 0 or w.mode != "reuse"
                       or (self.max_sessions is not None and w.sessions + 1 >= self.max_sessions))
            w.send(op="close", discard=discard)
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
        threading.Thread(target=self.ensure_idle, daemon=True).start()
        return 200, {"returned_to_pool": back, "timings": s.get("timings"), "level": s.get("level")}

    # ---- API
    def route(self, m: str, p: str, b: dict):
        parts = p.strip("/").split("/")
        if m == "GET" and p == "/v1/state":
            return 200, self.state()
        if m == "POST" and p == "/v1/workers":
            for _ in range(int(b.get("n", 1))):
                with LOCK:
                    if len(self.workers) >= self.max_workers:
                        break
                self.spawn()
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
    ap.add_argument("--spec", required=True, help="runtime spec JSON (shared_sim.py spec-json)")
    ap.add_argument("--max-workers", type=int, default=0)
    ap.add_argument("--ns", choices=["auto", "off"], default="auto")
    ap.add_argument("--idle-ttl", type=float, default=None, help="seconds (default: spec capacity.idle_ttl_s, else 900)")
    a = ap.parse_args()
    d = Sessiond(a)
    import signal

    def _term(*_):
        for w in list(d.workers.values()):
            try:
                w.proc.kill()
            except OSError:
                pass
        os._exit(0)
    signal.signal(signal.SIGTERM, _term)
    threading.Thread(target=d.reclaim, daemon=True).start()
    uds.serve(os.path.join(a.inst, "sessiond.sock"), d.route, mode=0o666)
    d.ensure_idle()
    print(f"[sessiond] ready: spec {d.spec.get('name')} reuse={d.reuse} max_workers={d.max_workers}", flush=True)
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
