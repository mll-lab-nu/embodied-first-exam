"""The broker of the shared simulators. One per host, run by the trusted user that runs Harbor.

- Starts one service container per spec instance (podman/docker; `local` runs sessiond as a host process, for tests)
  and talks to its sessiond over <state>/inst/<iid>/sessiond.sock.
- Hands every trial a lease: a per-trial control socket <state>/trials/<tid>/ctl.sock that only the trial's `sim`
  proxy mounts (the trial dir is its capability: no tokens, nothing on TCP).
- Places each trial's session by level: an instance with an idle worker holding the trial's scene (seed) > an idle
  reusable worker (config) > a prewarmed/free worker slot (worker) > a new instance (image).

Broker API (<state>/broker.sock):  POST /v1/leases {trial_id, spec, pool} | DELETE /v1/leases/<trial_id> | GET /v1/state | POST /v1/specs/{name}/prewarm {n}
                                   | POST /v1/specs/{name}/drain
Per-trial API (<trial>/ctl.sock):   POST /start | POST /finalize {timeout_s} | POST /heartbeat | GET /status
Pool lease (one task copy that Harbor runs K times, `attach --pool`): POST /claim -> {claim: k}; then the per-trial API
under /c/<k>/..., the claim's dir <trial>/a/<k>/ (rcb.sock, data/).

Lifetimes: a trial's proxy heartbeats every few seconds; a live session without a heartbeat for --hb-ttl is
closed (its worker discarded, data/final.json = lease_expired, infra); a lease never started expires after --lease-idle
(2 h), any lease after --lease-max (24 h). An instance without sessions for --inst-idle (15 min) is stopped. Version
drain: an instance whose service digest is no longer the spec's takes no new trials of the new version, finishes its
own, and is stopped --drain-grace after its last session (POST /v1/specs/{name}/drain drains every instance now).
The trial dir is written by attach.py: session.json (spec, config_key, env, files), cfg/ (per-session
files), data/ (the session's /data: the proxy's /data too, so Harbor collects the artifacts from `sim:/data`)."""
from __future__ import annotations
import argparse, hashlib, http.client, json, os, shlex, shutil, socket, subprocess, sys, tempfile, threading, time

from .inside import uds

INSIDE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "inside")      # the code that runs in the containers

CT_TRIALS, CT_INST, CT_CODE = "/simshare/trials", "/simshare/inst", "/simshare/code"


def kept_copy(state: str, src: str) -> str:
    """A copy of a directory of code under <state>/code, one per content: what containers mount. They stay open for hours, and the checkout the code
    came from may be updated, moved or deleted meanwhile."""
    files = sorted(os.path.relpath(os.path.join(d, f), src) for d, _, names in os.walk(src) for f in names if "__pycache__" not in d and not f.endswith(".pyc"))
    h = hashlib.sha256()
    for f in files:
        with open(os.path.join(src, f), "rb") as x:
            h.update(f"{f}\0".encode() + hashlib.sha256(x.read()).digest())
    out = os.path.join(os.path.abspath(state), "code", h.hexdigest()[:16])
    if not os.path.isdir(out):
        tmp = f"{out}.{os.getpid()}-{threading.get_ident()}"
        for f in files:
            os.makedirs(os.path.dirname(os.path.join(tmp, f)), exist_ok=True)
            shutil.copy2(os.path.join(src, f), os.path.join(tmp, f))
        try:
            os.rename(tmp, out)
        except OSError:                          # somebody else made it meanwhile
            shutil.rmtree(tmp, ignore_errors=True)
    return out


def image_entrypoint(engine: str, image: str) -> list[str]:
    p = subprocess.run([engine, "image", "inspect", "--format", "{{json .Config.Entrypoint}}", image], capture_output=True, text=True)
    out = json.loads(p.stdout) if p.returncode == 0 and p.stdout.strip() else None
    return [out] if isinstance(out, str) else out or []


def cache_mounts(spec: dict) -> list[str]:
    """The service's named cache volumes. A cache_dirs entry is a directory of the image that the simulator writes compiled
    code to; its volume starts as a copy of the image's directory (the engine fills an empty named volume) and is
    kept per service version, so a new instance starts as fast as a used one."""
    rt, name = spec.get("runtime", {}), f"simshare-cache-{spec['name']}"
    out = ["-v", f"{name}:{rt['cache_volume']}"] if rt.get("cache_volume") else []
    for d in rt.get("cache_dirs", []):
        out += ["-v", f"{name}-{spec.get('version', '0')}-{d.strip('/').rsplit('/', 1)[-1].strip('.')}:{d}"]
    return out


def resource_caps(spec: dict, workers: int, cpus: float = 0, host_cpus: int | None = None) -> list[str]:
    """The instance container's caps: the per-session caps of the spec times the sessions it can hold (--cpus lowers the
    CPU cap; an engine refuses more CPUs than the host has)."""
    m = spec.get("resources") or {}
    out = []
    if m.get("memory_gb"):
        out += ["--memory", f"{int(m['memory_gb'] * workers * 1024) + int((spec.get('capacity') or {}).get('keep_mb') or 0)}m"]   # + the kept starts
    if m.get("pids"):
        out += ["--pids-limit", str(int(m["pids"] * workers))]
    c = [x for x in (cpus, m.get("cpus", 0) * workers) if x]
    if c:
        out += ["--cpus", str(min(*c, host_cpus or os.cpu_count() or 1))]
    return out


def process_of(t: dict) -> str:
    """Where the session's simulator process came from, always in env_session.json: `new`, or `imports` / `start` (a fork of an open process),
    or what a plugin kept."""
    return "kept" if (t.get("sim") or {}).get("kept") else (t.get("forked") or {}).get("from") or "new"


class Instance:
    def __init__(self, iid: str, spec: dict, d: str):
        self.iid, self.spec, self.dir = iid, spec, d
        self.sock = os.path.join(d, "sessiond.sock")
        self.ready = threading.Event()
        self.started_at = time.time(); self.ready_s = None
        self.proc = None; self.container = None; self.error = None
        self.digest = spec.get("service_digest")
        self.draining = False; self.stopped = False
        self.last_active = time.time(); self.pending = 0

    def state(self) -> dict:
        try:
            return uds.call(self.sock, "GET", "/v1/state", timeout=10)[1]
        except OSError:
            return {"workers": [], "max_workers": 0}

    def gone(self) -> bool:
        """Its container ended. Nobody listens on its socket any more: that is refused at once, also on a host where the engine is slow to
        answer; one that is only busy takes the connection or keeps it waiting."""
        if not self.ready.is_set() or self.error or self.stopped:
            return False
        for n in range(3):
            time.sleep(0.3 * bool(n))
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(5)
                try:
                    with uds.short(self.sock) as p:
                        s.connect(p)
                    return False
                except (ConnectionRefusedError, FileNotFoundError):
                    pass
                except OSError:
                    return False
        return True


def _publish(path: str, content: bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))
    try:
        try:
            os.fchmod(fd, 0o644)
            with os.fdopen(fd, "wb", closefd=False) as f:
                f.write(content)
        finally:
            os.close(fd)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _publish_session(t: dict, record: dict) -> None:
    try:
        _publish(os.path.join(t["dir"], "data", "env_session.json"), json.dumps(record, indent=1).encode())
    except OSError:
        pass  # A storage failure must not prevent teardown.


class Broker:
    def __init__(self, a):
        self.a = a
        self.state_dir = os.path.abspath(a.state)
        self.instances: dict[str, list[Instance]] = {}
        self.trials: dict[str, dict] = {}
        self.lock = threading.RLock()
        self._stopping = threading.Event()
        self._removing: set[Instance] = set()
        self.n = 0

    # ---- instances
    def _spec(self, name: str) -> dict:
        return json.load(open(os.path.join(self.state_dir, "specs", f"{name}.json")))

    def start_instance(self, name: str) -> Instance:
        spec = self._spec(name)
        with self.lock:
            self.n += 1
            iid = f"{name}-{self.n}"
        d = os.path.join(self.state_dir, "inst", iid); os.makedirs(d, exist_ok=True)
        json.dump(spec, open(os.path.join(d, "spec.json"), "w"))
        inst = Instance(iid, spec, d)
        with self.lock:
            if self._stopping.is_set():
                raise RuntimeError("broker is shutting down")
            threading.Thread(target=self._boot, args=(inst,), daemon=True).start()
            self.instances.setdefault(name, []).append(inst)
        return inst

    def _boot(self, inst: Instance) -> None:
        try:
            rt = inst.spec.get("runtime", {})
            mw = str(self.a.max_workers or inst.spec.get("capacity", {}).get("max_workers", 4))
            if self.a.engine == "local":
                code = INSIDE
                log = open(os.path.join(inst.dir, "sessiond.log"), "ab")
                inst.proc = subprocess.Popen([sys.executable, os.path.join(code, "sessiond.py"), "--inst", inst.dir,
                                              "--spec", os.path.join(inst.dir, "spec.json"), "--max-workers", mw, "--ns", self.a.ns,
                                              *self._idle_arg()],
                                             stdout=log, stderr=log)
            else:
                name = f"simshare-{inst.iid}-{hashlib.sha256(self.state_dir.encode()).hexdigest()[:6]}"      # several brokers on one host
                subprocess.run([self.a.engine, "rm", "-f", "-t", "2", name], capture_output=True)       # left by a broker of this state that was killed
                argv = [self.a.engine, "run", "-d", "--name", name, "--cap-add", "SYS_ADMIN",
                        "--security-opt", "label=disable", "--network", "none",
                        "-v", f"{inst.dir}:{CT_INST}", "-v", f"{os.path.join(self.state_dir, 'trials')}:{CT_TRIALS}",
                        "-v", f"{kept_copy(self.state_dir, INSIDE)}:{CT_CODE}:ro", "-w", "/tmp"]
                if rt.get("private"):          # workers mount a root of their own (namespaces.private_root)
                    argv += ["--cap-add", "NET_ADMIN", "--cap-add", "SYS_CHROOT"]
                for h, c in rt.get("mounts", []):      # data sets, read-only
                    argv += ["-v", f"{h}:{c}:ro"]
                if rt.get("plugin"):           # its directory, read-only
                    argv += ["-v", f"{kept_copy(self.state_dir, os.path.dirname(rt['plugin']))}:/simshare/plugin:ro"]
                docker = os.path.basename(self.a.engine).startswith("docker")
                if docker and rt.get("private"):      # its AppArmor profile forbids mounts, whatever the capabilities
                    argv += ["--security-opt", "apparmor=unconfined"]
                if rt.get("shm_gb"):
                    argv += ["--shm-size", f"{rt['shm_gb']}g"]
                argv += cache_mounts(inst.spec)
                if self.a.gpu is not None and rt.get("gpu"):
                    argv += ["--gpus", f"device={self.a.gpu}"] if docker else ["--device", f"nvidia.com/gpu={self.a.gpu}"]
                argv += resource_caps(inst.spec, int(mw), self.a.cpus)
                py = rt.get("python", "python")
                through = image_entrypoint(self.a.engine, inst.spec["image"]["ref"]) if rt.get("image_entry") else []       # as the task's own container starts
                argv += ["--entrypoint", *(through[:1] or ["sh"]), inst.spec["image"]["ref"], *(through[1:] + ["sh"] if through else []),
                         "-c", 'exec "$(command -v "$0" || command -v python3 || command -v python)" "$@"',
                         py, f"{CT_CODE}/sessiond.py",
                         "--inst", CT_INST, "--spec", f"{CT_INST}/spec.json", "--max-workers", mw, "--ns", self.a.ns,
                         *self._idle_arg()]
                out = subprocess.run(argv, capture_output=True, text=True)
                if out.returncode != 0:
                    raise RuntimeError(out.stderr.strip()[-500:])
                inst.container = name
            t_end = time.time() + 600
            while time.time() < t_end:
                if self._stopping.is_set():
                    raise RuntimeError("broker is shutting down")
                if os.path.exists(inst.sock):
                    try:
                        uds.call(inst.sock, "GET", "/v1/state", timeout=5); break
                    except OSError:
                        pass
                time.sleep(0.1)
            else:
                raise RuntimeError("sessiond did not come up")
            inst.ready_s = round(time.time() - inst.started_at, 3)
        except Exception as exc:  # noqa: BLE001
            inst.error = repr(exc)
        inst.ready.set()

    def _idle_arg(self) -> list[str]:
        return ["--idle-ttl", str(self.a.worker_idle)] if self.a.worker_idle is not None else []

    def ct_path(self, host_path: str) -> str:
        if self.a.engine == "local":
            return host_path
        rel = os.path.relpath(host_path, os.path.join(self.state_dir, "trials"))
        return f"{CT_TRIALS}/{rel}"

    def _mark_drain(self, name: str) -> str | None:
        """The spec's current digest; instances of another digest are draining."""
        try:
            cur = self._spec(name).get("service_digest")
        except (OSError, ValueError):
            cur = None
        with self.lock:
            for i in self.instances.get(name, []):
                if cur and i.digest and i.digest != cur and not i.draining:
                    i.draining = True
                    print(f"[simshare] {i.iid}: draining (service digest {str(i.digest)[:19]} -> {cur[:19]})", flush=True)
        return cur

    def choose(self, name: str, ck: str, digest: str | None = None) -> tuple[Instance | None, str | None]:
        """Score the spec's instances of the trial's service digest: idle worker with ck (seed) > idle reusable (config)
        > free capacity (worker); none fits: a new instance (image), up to --max-instances, only of the current digest.
        A trial attached under a retired digest runs on a draining instance of it, else nowhere (None, "retired")."""
        cur = self._mark_drain(name)
        best, best_score = None, None
        with self.lock:
            insts = [i for i in self.instances.get(name, []) if not i.stopped and (digest is None or i.digest is None or i.digest == digest)]
            if digest and cur and digest != cur:
                if not insts:
                    return None, "retired"
            else:
                insts = [i for i in insts if not i.draining]
        for i in [i for i in insts if i.gone()]:
            self.lose(i); insts.remove(i)
        if not insts and digest and cur and digest != cur:
            return None, "retired"
        for inst in insts:
            if not inst.ready.is_set() or inst.error:
                if not inst.error:
                    score = 3.5                  # starting: join it rather than start another
                    if best_score is None or score < best_score:
                        best, best_score = inst, score
                continue
            st = inst.state(); ws = st.get("workers", [])
            busy = sum(1 for w in ws if w["state"] == "busy")
            if any(w["state"] == "idle" and w["config_key"] == ck for w in ws):
                score = 0
            elif st.get("reuse") == "config" and any(w["state"] == "idle" and w["config_key"] for w in ws):
                score = 1
            elif any(w["state"] in ("idle", "booting") and not w["config_key"] for w in ws):
                score = 2
            elif len(ws) < st.get("max_workers", 0) or any(w["state"] == "idle" for w in ws):
                score = 3
            else:
                continue
            score += busy * 0.01                 # spread ties over the least busy instance
            if best_score is None or score < best_score:
                best, best_score = inst, score
        if best is not None:
            return best, None
        if digest and cur and digest != cur:
            return min(insts, key=lambda i: len(i.state().get("workers", []))), None
        if len(insts) >= self.a.max_instances:
            return min(insts, key=lambda i: len(i.state().get("workers", []))), None
        return self.start_instance(name), "image"

    # ---- leases and trials
    def _trial(self, tid: str, tdir: str, sess: dict, cfg_dir: str) -> dict:
        now = time.time()
        return {"tid": tid, "dir": tdir, "cfg_dir": cfg_dir, "session": sess, "state": "leased", "t_lease": now,
                "last_hb": now, "lock": threading.Lock()}

    def lease(self, b: dict) -> tuple[int, dict]:
        tid = b["trial_id"]
        tdir = os.path.join(self.state_dir, "trials", tid)
        sess = json.load(open(os.path.join(tdir, "session.json")))
        if self.a.engine != "local" and self.a.gpu is None and self._spec(sess["spec"]).get("runtime", {}).get("gpu"):
            return 409, {"error": "this service needs a GPU: start the broker with --gpu"}
        t = self._trial(tid, tdir, sess, os.path.join(tdir, "cfg"))
        t["pool"] = bool(b.get("pool") or sess.get("pool")); t["claims"] = {}
        with self.lock:
            old = self.trials.get(tid)
            self.trials[tid] = t
            live = [i for i in self.instances.get(sess["spec"], []) if not i.stopped and not i.draining]
            if not live:                               # boot an instance now so /start does not pay for it (preload)
                self._mark_drain(sess["spec"])
                self.start_instance(sess["spec"])
        if old and old.get("srv"):
            self._shutdown(old)
        t["srv"] = uds.serve(os.path.join(tdir, "ctl.sock"), lambda m, p, body: self.trial_route(t, m, p, body), mode=0o666)
        return 201, {"lease_id": tid, "ctl": os.path.join(tdir, "ctl.sock"), "pool": t["pool"]}

    def drop(self, tid: str) -> tuple[int, dict]:
        """The runner is done with a trial (client.py: reset, switch, close). A session still open is ended without a verdict."""
        with self.lock:
            t = self.trials.pop(tid, None)
            live = t is not None and t["state"] == "live"
            if t is not None and t["state"] != "expired":
                t["state"] = "closed"
        if t is None:
            return 404, {"error": "unknown lease"}
        if live:
            self._close_session(t, discard=True)
        self._shutdown(t)
        return 200, {}

    def claim(self, pool: dict) -> tuple[int, dict]:
        with self.lock:
            if pool["state"] == "expired":
                return 410, {"error": "lease_expired", "why": pool.get("expired")}
            k = str(len(pool["claims"]) + 1)
            d = os.path.join(pool["dir"], "a", k)
            os.makedirs(os.path.join(d, "data"), exist_ok=True); os.makedirs(os.path.join(d, "ctl"), exist_ok=True)
            sub = self._trial(f"{pool['tid']}.a{k}", d, pool["session"], pool["cfg_dir"])
            sub["parent"] = pool
            pool["claims"][k] = sub; pool["last_hb"] = time.time()
        return 200, {"claim": int(k), "dir": f"a/{k}"}

    def start(self, t: dict) -> tuple[int, dict]:
        with t["lock"]:
            if t.get("start_result"):
                return 200, t["start_result"]
            s = t["session"]; t0 = time.time()
            if t["state"] in ("expired", "closed"):
                return 410, {"started": False, "infra_error": 1, "reason": f"lease_{t['state']}", "why": t.get("expired")}
            try:
                with self.lock:
                    inst, new = self.choose(s["spec"], s["config_key"], s.get("service_digest"))
                    if inst is not None:
                        inst.pending += 1; inst.last_active = time.time()
            except Exception as exc:  # noqa: BLE001
                return self._start_error(t, exc)
            if inst is None:
                r = {"started": False, "infra_error": 1, "reason": "service_version_retired"}
                t["start_result"] = r; return 500, r
            try:
                return self._open(t, s, inst, new, t0)
            except Exception as exc:  # noqa: BLE001     # the instance died or does not answer
                self._close_session(dict(t, inst=inst), discard=True)
                return self._start_error(t, exc)
            finally:
                with self.lock:
                    inst.pending -= 1; inst.last_active = time.time()

    @staticmethod
    def _start_error(t: dict, exc: Exception) -> tuple[int, dict]:
        t["start_result"] = {"started": False, "infra_error": 1, "reason": "start_error", "error": repr(exc)}
        return 500, t["start_result"]

    def _own(self, t: dict, s: dict) -> dict:
        """What a session of a private spec brings along: its files as a layer, its empty volumes, its command."""
        out = {k: s[k] for k in ("command", "cwd", "restart_max", "shm_mb", "collect", "reuse", "start_key") if s.get(k) is not None}
        if s.get("layers"):
            out["layers"] = [self.ct_path(os.path.join(t["cfg_dir"], x)) for x in s["layers"]]
        if s.get("scratch") or s.get("binds"):
            dirs = dict(s.get("binds", {}))
            for d in s.get("scratch", []):
                h = os.path.join(t["dir"], "v", d.strip("/").replace("/", "_")); os.makedirs(h, exist_ok=True)
                dirs[d] = self.ct_path(h)
            out.update(dirs=dirs, read_only=sorted(s.get("binds", {})), tmpfs=s.get("tmpfs") or [])
        return out

    def _open(self, t: dict, s: dict, inst: Instance, new, t0: float) -> tuple[int, dict]:
            inst.ready.wait(3600)
            if inst.error:
                r = {"started": False, "infra_error": 1, "reason": "build_failed", "error": inst.error}
                t["start_result"] = r; return 500, r
            t_inst = time.time()
            body = {"sid": t["tid"], "config_key": s["config_key"], "trial_dir": self.ct_path(t["dir"]),
                    "data": self.ct_path(os.path.join(t["dir"], "data")), "ctl_dir": self.ct_path(os.path.join(t["dir"], "ctl")),
                    "files": {dst: self.ct_path(os.path.join(t["cfg_dir"], rel)) for dst, rel in s.get("files", {}).items()},
                    "env": s.get("env", {}), "open_timeout_s": float(s.get("open_timeout_s", 1800)), **self._own(t, s)}
            code, r = uds.call(inst.sock, "POST", "/v1/sessions", body, timeout=3700)
            if code >= 300:
                res = {"started": False, "infra_error": 1, "reason": r.get("error", "open_failed"), **({"why": r["why"]} if r.get("why") else {})}
                t["start_result"] = res; return 500, res
            level = "image" if new else r["level"]
            timings = dict(r.get("timings", {}), instance_wait_s=round(t_inst - t0, 3), start_wait_s=round(time.time() - t0, 3))
            t.update(inst=inst, level=level, timings=timings, last_hb=time.time(), forked=r.get("forked"), sim=r.get("sim"))
            with self.lock:
                gone = t["state"] in ("expired", "closed")
                if not gone:
                    t["state"] = "live"
            if gone:                               # expired or finalized while opening: close what was opened
                self._close_session(t, discard=True)
                return 410, {"started": False, "infra_error": 1, "reason": f"lease_{t['state']}"}
            t["start_result"] = {"started": True, "level": level, "timings": timings, **{k: r[k] for k in ("forked", "sim") if r.get(k)}}
            return 200, t["start_result"]

    def finalize(self, t: dict, b: dict) -> tuple[int, dict]:
        """The trial's collect hook. A start in progress is waited for (half the hook's time) and then collected as any
        session; one that is still not open by then is cancelled and reported as ours, never as an agent that did not start."""
        budget = float(b.get("timeout_s", 3600)); end = time.time() + budget
        if not t["lock"].acquire(timeout=budget / 2):
            with self.lock:
                pending, gone = t["state"] == "leased", t["state"] == "expired"
                if pending:
                    t["state"] = "closed"          # _open closes the session it gets
            if gone:                               # expired meanwhile: known without the start
                return 410, {"error": "lease_expired", "why": t.get("expired")}
            if pending:
                if not t.get("parent"):
                    self._shutdown(t)
                return 503, {"error": "start_failed", "reason": "start_pending", "infra_error": 1}
            if not t["lock"].acquire(timeout=max(1.0, end - time.time())):     # opened just now, or another finalize runs
                return 503, {"error": "finalize_busy", "infra_error": 1}
        try:
            if "final_result" not in t:
                t["final_result"] = self._finalize(t, dict(b, timeout_s=max(1.0, end - time.time())))
            return t["final_result"]
        finally:
            t["lock"].release()

    def _finalize(self, t: dict, b: dict) -> tuple[int, dict]:
        inst = t.get("inst")
        out = {"level": t.get("level"), "timings": t.get("timings")}
        if t["state"] == "expired":
            return 410, {"error": "lease_expired", "why": t.get("expired")}
        if inst is None:
            if not t.get("parent"):
                self._shutdown(t)
            t["state"] = "closed"
            sr = t.get("start_result")
            if sr and not sr.get("started"):         # a start was tried and failed on our side: infra, not the agent
                return 503, {"error": "start_failed", "reason": sr.get("reason"), "infra_error": 1}
            return 409, {"error": "not_started"}
        inst.last_active = time.time()
        try:
            code, r = uds.call(inst.sock, "POST", f"/v1/sessions/{t['tid']}/finalize", {"timeout_s": b.get("timeout_s", 3600)},
                               timeout=float(b.get("timeout_s", 3600)) + 60)
            out["finalize"] = r
            code2, r2 = uds.call(inst.sock, "DELETE", f"/v1/sessions/{t['tid']}", {}, timeout=120)
        except (OSError, http.client.HTTPException):
            if inst.gone():
                self.lose(inst)
            if t["state"] != "expired":
                raise
            return 410, {"error": "lease_expired", "why": t.get("expired")}
        out["returned_to_pool"] = r2.get("returned_to_pool")
        env_session = {"format": "simshare-session/1", "env_path": "shared", "task": t["session"].get("task"), "spec": t["session"]["spec"],
                       "service_digest": t["session"].get("service_digest"), "config_key": t["session"]["config_key"],
                       "instance": inst.iid, "session_id": t["tid"], "level": t.get("level"), "seed": t["session"].get("seed"),
                       "timings": dict(t.get("timings") or {}, finalize_s=(r or {}).get("finalize_s")),
                       "returned_to_pool": out["returned_to_pool"], "reuse_level": inst.spec.get("reuse", {}).get("level"),
                       "process": process_of(t), **({"forked": t["forked"]} if t.get("forked") else {}), **({"sim": t["sim"]} if t.get("sim") else {})}
        _publish_session(t, env_session)
        t["state"] = "closed"; inst.last_active = time.time()
        if not t.get("parent"):
            self._shutdown(t)
        return (200 if code == 200 else 500), out

    def _shutdown(self, t: dict) -> None:
        srv = t.pop("srv", None)
        if srv is not None:
            threading.Thread(target=lambda: (srv.shutdown(), srv.server_close()), daemon=True).start()

    def _close_session(self, t: dict, discard: bool) -> None:
        inst = t.get("inst")
        if inst is not None:
            try:
                uds.call(inst.sock, "DELETE", f"/v1/sessions/{t['tid']}", {"discard": discard}, timeout=120)
            except Exception:  # noqa: BLE001
                pass
            inst.last_active = time.time()

    def expire(self, t: dict, why: str) -> None:
        """The trial is gone (no heartbeat) or past its lease: close its session (worker discarded), record why."""
        with self.lock:
            if t["state"] in ("closed", "expired"):
                return
            # Observers may read the record as soon as expiry or slot return is visible.
            if not t.get("pool"):
                _publish_session(t, {
                    "format": "simshare-session/1", "env_path": "shared", "task": t["session"].get("task"),
                    "spec": t["session"]["spec"], "session_id": t["tid"], "level": t.get("level"), "expired": why,
                    **({"process": process_of(t), "instance": t["inst"].iid} if t.get("inst") else {}),
                })
            was_live = t["state"] == "live"
            t["expired"] = why
            t["state"] = "expired"
        print(f"[simshare] {t['tid']}: lease expired ({why})", flush=True)
        if was_live:
            self._close_session(t, discard=True)
        if not t.get("pool"):
            data = os.path.join(t["dir"], "data")
            try:
                fj = os.path.join(data, "final.json")
                prev = None
                try:
                    prev = json.load(open(fj))
                except (OSError, ValueError):
                    pass
                if prev is not None and not prev.get("finalized"):      # the adapter's running record, never collected
                    os.replace(fj, os.path.join(data, "final.unfinalized.json")); prev = None
                if os.path.isdir(data) and prev is None:
                    json.dump({"success": False, "reason": f"lease_expired: {why}", "infra_error": 1, "finalized": True},
                              open(os.path.join(data, "final.json"), "w"))
            except OSError:
                pass
        if not t.get("parent"):
            self._shutdown(t)

    def reap(self) -> None:
        """Lease expiry, instance idle reclaim and version drain; every --reap-s."""
        a = self.a
        while not self._stopping.wait(a.reap_s):
            now = time.time()
            with self.lock:
                tops = list(self.trials.values())
            for t in tops:
                for x in ([t] if not t.get("pool") else list(t["claims"].values())):
                    if x["state"] == "live" and now - x["last_hb"] > a.hb_ttl:
                        self.expire(x, "heartbeat_lost")
                    elif x["state"] == "leased" and now - x["last_hb"] > a.lease_idle:
                        self.expire(x, "lease_idle")
                    elif x["state"] in ("leased", "live") and now - x["t_lease"] > a.lease_max:
                        self.expire(x, "lease_max")
                if t.get("pool") and t["state"] == "leased":
                    busy = any(c["state"] in ("leased", "live") for c in t["claims"].values())
                    if not busy and now - t["last_hb"] > a.lease_idle:
                        self.expire(t, "lease_idle")
                    elif now - t["t_lease"] > a.lease_max:
                        for c in t["claims"].values():
                            self.expire(c, "lease_max")
                        self.expire(t, "lease_max")
                if t["state"] in ("closed", "expired") and now - t["last_hb"] > 3600:
                    with self.lock:
                        if self.trials.get(t["tid"]) is t:
                            self.trials.pop(t["tid"])
            with self.lock:
                names = list(self.instances)
                insts = [i for v in self.instances.values() for i in v if not i.stopped and i.ready.is_set()]
                active = set()
                for t in self.trials.values():
                    for x in ([t] if not t.get("pool") else t["claims"].values()):
                        if x["state"] == "live" and x.get("inst") is not None:
                            active.add(id(x["inst"]))
            for name in names:
                self._mark_drain(name)
            for i in insts:
                if i.gone():
                    self.lose(i); continue
                if i.pending or id(i) in active:
                    continue
                idle = now - i.last_active
                if (i.draining and idle > a.drain_grace) or idle > float((i.spec.get("capacity") or {}).get("inst_idle_s") or a.inst_idle) or i.error:
                    self.stop_instance(i, "drained" if i.draining else ("error" if i.error else "idle"))

    def stop_instance(self, i: Instance, why: str) -> None:
        with self.lock:
            if i.stopped or i.pending or self._stopping.is_set():
                return
            i.stopped = True
            self._removing.add(i)
            lst = self.instances.get(i.spec["name"], [])
            if i in lst:
                lst.remove(i)
        print(f"[simshare] {i.iid}: stopped ({why})", flush=True)
        self._remove(i)

    def lose(self, i: Instance) -> None:
        """Its container ended by itself or was killed. Its sessions are over: their trials are ours to run again, and each proxy hears it with its next
        heartbeat. The next session gets a new container."""
        with self.lock:
            if i.stopped or self._stopping.is_set():
                return
            i.stopped = True
            self._removing.add(i)
            lst = self.instances.get(i.spec["name"], [])
            if i in lst:
                lst.remove(i)
            hit = [x for t in self.trials.values() for x in (t["claims"].values() if t.get("pool") else [t]) if x["state"] == "live" and x.get("inst") is i]
        print(f"[simshare] {i.iid}: its container is gone, with {len(hit)} session(s)", flush=True)
        for x in hit:
            self.expire(x, "simulator_lost")
        threading.Thread(target=self._remove, args=(i,), daemon=True).start()

    def _remove(self, i: Instance) -> None:
        if i.proc:
            i.proc.terminate()
            try:
                i.proc.wait(10)
            except subprocess.TimeoutExpired:
                i.proc.kill()
        if i.container:
            subprocess.run([self.a.engine, "rm", "-f", "-t", "5", i.container], capture_output=True)
        with self.lock:
            self._removing.discard(i)

    def trial_route(self, t: dict, m: str, p: str, b: dict):
        if t.get("pool"):
            parts = p.strip("/").split("/")
            if m == "POST" and p == "/claim":
                return self.claim(t)
            if len(parts) >= 3 and parts[0] == "c":
                sub = t["claims"].get(parts[1])
                if sub is None:
                    return 404, {"error": "unknown claim"}
                t["last_hb"] = time.time()
                return self._route_one(sub, m, "/" + "/".join(parts[2:]), b)
            if p == "/heartbeat":
                t["last_hb"] = time.time()
                return (410, {"state": t["state"]}) if t["state"] == "expired" else (200, {"state": t["state"]})
            if m == "GET" and p == "/status":
                return 200, {"state": t["state"], "claims": {k: c["state"] for k, c in t["claims"].items()}}
            return 404, {"error": "not found"}
        return self._route_one(t, m, p, b)

    def _route_one(self, t: dict, m: str, p: str, b: dict):
        if m == "POST" and p == "/start":
            code, r = self.start(t)
            if not r.get("started"):
                print(f"[simshare] {t['tid']}: no session: {r.get('reason')} {r.get('why') or r.get('error', '')}".rstrip()[:600], flush=True)
            return code, r
        if m == "POST" and p == "/finalize":
            return self.finalize(t, b)
        if m == "POST" and p == "/heartbeat":
            t["last_hb"] = time.time()
            return (410, {"state": t["state"], "why": t.get("expired")}) if t["state"] == "expired" else (200, {"state": t["state"]})
        if m == "GET" and p == "/status":
            return 200, {"state": t["state"], "level": t.get("level"), "timings": t.get("timings"), "expired": t.get("expired")}
        return 404, {"error": "not found"}

    def route(self, m: str, p: str, b: dict):
        if m == "POST" and p == "/v1/leases":
            return self.lease(b)
        if m == "DELETE" and p.startswith("/v1/leases/"):
            return self.drop(p.rsplit("/", 1)[-1])
        if m == "GET" and p == "/v1/state":
            with self.lock:
                insts_ = {name: list(v) for name, v in self.instances.items()}
                trials = {k: {"state": t["state"], "expired": t.get("expired"),
                              **({"claims": {c: x["state"] for c, x in t["claims"].items()}} if t.get("pool") else {})}
                          for k, t in self.trials.items()}
            return 200, {"instances": {name: [{"iid": i.iid, "ready_s": i.ready_s, "error": i.error, "draining": i.draining,
                                                "digest": i.digest, **i.state()} for i in insts] for name, insts in insts_.items()},
                         "trials": trials}
        if m == "POST" and p.startswith("/v1/specs/") and p.endswith("/drain"):
            name = p.split("/")[3]
            with self.lock:
                for i in self.instances.get(name, []):
                    i.draining = True
                n = len(self.instances.get(name, []))
            return 200, {"draining": n}
        if m == "POST" and p.startswith("/v1/specs/") and p.endswith("/prewarm"):
            name = p.split("/")[3]
            with self.lock:
                insts = [i for i in self.instances.get(name, []) if not i.draining and not i.stopped]
            if not insts:
                insts = [self.start_instance(name)]

            def warm(insts=insts, n=int(b.get("n", 1))):
                for inst in insts:
                    inst.ready.wait(3600)
                    if not inst.error:
                        inst.last_active = time.time()
                        uds.call(inst.sock, "POST", "/v1/workers", {"n": n}, timeout=60)
            if b.get("wait", True):
                warm()
            else:
                threading.Thread(target=warm, daemon=True).start()
            return 200, {"instances": [i.iid for i in insts]}
        return 404, {"error": "not found"}

    def stop_all(self) -> None:
        with self.lock:
            self._stopping.set()
            # A daemon may have detached an instance but not finished removing it before exit.
            insts = [i for group in self.instances.values() for i in group]
            insts.extend(self._removing)
        for i in insts:
            if not i.proc and not i.container:
                i.ready.wait()  # a concurrent launch must publish its handle or fail
            if i.proc:
                i.proc.kill()
            if i.container:
                subprocess.run([self.a.engine, "rm", "-f", "-t", "2", i.container], capture_output=True)


def main(argv: list[str] | None = None) -> None:
    import signal
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    ap = argparse.ArgumentParser(prog="simshare broker")
    ap.add_argument("--state", required=True)
    ap.add_argument("--engine", default="podman", help="podman | docker | local")
    ap.add_argument("--ns", choices=["auto", "off"], default="auto")
    ap.add_argument("--gpu", default=None, help="GPU index for GPU specs (CDI nvidia.com/gpu=<i>)")
    ap.add_argument("--cpus", type=float, default=0)
    ap.add_argument("--max-workers", type=int, default=0)
    ap.add_argument("--max-instances", type=int, default=1)
    ap.add_argument("--hb-ttl", type=float, default=90.0, help="a live session without a proxy heartbeat this long is closed")
    ap.add_argument("--lease-idle", type=float, default=7200.0, help="a lease never started expires after this (2 h)")
    ap.add_argument("--lease-max", type=float, default=86400.0, help="any lease expires after this (24 h)")
    ap.add_argument("--inst-idle", type=float, default=900.0, help="an instance without sessions this long is stopped")
    ap.add_argument("--drain-grace", type=float, default=60.0, help="a draining instance is stopped this long after its last session")
    ap.add_argument("--reap-s", type=float, default=5.0)
    ap.add_argument("--worker-idle", type=float, default=None, help="sessiond idle worker TTL (default: the spec's, else 900)")
    a = ap.parse_args(argv)
    os.makedirs(os.path.join(a.state, "trials"), exist_ok=True)
    b = Broker(a)
    uds.serve(os.path.join(a.state, "broker.sock"), b.route, mode=0o660)
    threading.Thread(target=b.reap, daemon=True).start()
    print(f"[simshare] ready on {a.state}/broker.sock (engine {a.engine})", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        b.stop_all()
