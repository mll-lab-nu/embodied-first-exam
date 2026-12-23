"""efe-simd: the host broker of shared environment services. One per host, run by the trusted user that runs Harbor.

- Starts one service container per spec instance (podman/docker; `local` runs sessiond as a host process, for tests)
  and talks to its sessiond over <state>/inst/<iid>/sessiond.sock.
- Hands every trial a lease: a per-trial control socket <state>/trials/<tid>/ctl.sock that only the trial's `sim`
  proxy mounts (the trial dir is its capability: no tokens, nothing on TCP).
- Places each trial's session by level: an instance with an idle worker holding the trial's scene (seed) > an idle
  reusable worker (config) > a prewarmed/free worker slot (worker) > a new instance (image).

Broker API (<state>/broker.sock):  POST /v1/leases {trial_id, spec} | GET /v1/state | POST /v1/specs/{name}/prewarm {n}
Per-trial API (<trial>/ctl.sock):   POST /start | POST /finalize {timeout_s} | GET /status
The trial dir is written by `shared_sim.py attach`: session.json (spec, config_key, env, files), cfg/ (per-session
files), data/ (the session's /data: the proxy's /data too, so Harbor collects the artifacts from `sim:/data`)."""
from __future__ import annotations
import argparse, json, os, shlex, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import uds  # noqa: E402

CT_TRIALS, CT_INST, CT_CODE = "/efe-trials", "/efe-inst", "/opt/efe-shared-sim"


class Instance:
    def __init__(self, iid: str, spec: dict, d: str):
        self.iid, self.spec, self.dir = iid, spec, d
        self.sock = os.path.join(d, "sessiond.sock")
        self.ready = threading.Event()
        self.started_at = time.time(); self.ready_s = None
        self.proc = None; self.container = None; self.error = None

    def state(self) -> dict:
        try:
            return uds.call(self.sock, "GET", "/v1/state", timeout=10)[1]
        except OSError:
            return {"workers": [], "max_workers": 0}


class Broker:
    def __init__(self, a):
        self.a = a
        self.state_dir = os.path.abspath(a.state)
        self.instances: dict[str, list[Instance]] = {}
        self.trials: dict[str, dict] = {}
        self.lock = threading.RLock()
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
            self.instances.setdefault(name, []).append(inst)
        threading.Thread(target=self._boot, args=(inst,), daemon=True).start()
        return inst

    def _boot(self, inst: Instance) -> None:
        rt = inst.spec.get("runtime", {})
        mw = str(self.a.max_workers or inst.spec.get("capacity", {}).get("max_workers", 4))
        try:
            if self.a.engine == "local":
                code = HERE
                log = open(os.path.join(inst.dir, "sessiond.log"), "ab")
                inst.proc = subprocess.Popen([sys.executable, os.path.join(code, "sessiond.py"), "--inst", inst.dir,
                                              "--spec", os.path.join(inst.dir, "spec.json"), "--max-workers", mw, "--ns", self.a.ns],
                                             stdout=log, stderr=log)
            else:
                name = f"efe-svc-{inst.iid}"
                argv = [self.a.engine, "run", "-d", "--name", name, "--cap-add", "SYS_ADMIN",
                        "--security-opt", "label=disable", "--network", "none",
                        "-v", f"{inst.dir}:{CT_INST}", "-v", f"{os.path.join(self.state_dir, 'trials')}:{CT_TRIALS}",
                        "-v", f"{HERE}:{CT_CODE}:ro", "-w", "/tmp"]
                if rt.get("shm_gb"):
                    argv += ["--shm-size", f"{rt['shm_gb']}g"]
                if rt.get("cache_volume"):
                    argv += ["-v", f"efe-svc-cache-{inst.spec['name']}:{rt['cache_volume']}"]
                if self.a.gpu is not None and rt.get("gpu"):
                    argv += ["--device", f"nvidia.com/gpu={self.a.gpu}"]
                if self.a.cpus:
                    argv += ["--cpus", str(self.a.cpus)]
                argv += [inst.spec["image"]["ref"], rt.get("python", "python"), f"{CT_CODE}/sessiond.py",
                         "--inst", CT_INST, "--spec", f"{CT_INST}/spec.json", "--max-workers", mw, "--ns", self.a.ns]
                out = subprocess.run(argv, capture_output=True, text=True)
                if out.returncode != 0:
                    raise RuntimeError(out.stderr.strip()[-500:])
                inst.container = name
            t_end = time.time() + 600
            while time.time() < t_end:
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

    def ct_path(self, host_path: str) -> str:
        if self.a.engine == "local":
            return host_path
        rel = os.path.relpath(host_path, os.path.join(self.state_dir, "trials"))
        return f"{CT_TRIALS}/{rel}"

    def choose(self, name: str, ck: str) -> tuple[Instance, str | None]:
        """Score the spec's instances: idle worker with ck (seed) > idle reusable (config) > free capacity (worker);
        none fits: a new instance (image), up to --max-instances."""
        best, best_score = None, None
        with self.lock:
            insts = list(self.instances.get(name, []))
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
        if len(insts) >= self.a.max_instances:
            return min(insts, key=lambda i: len(i.state().get("workers", []))), None
        return self.start_instance(name), "image"

    # ---- leases and trials
    def lease(self, b: dict) -> tuple[int, dict]:
        tid = b["trial_id"]
        tdir = os.path.join(self.state_dir, "trials", tid)
        sess = json.load(open(os.path.join(tdir, "session.json")))
        t = {"tid": tid, "dir": tdir, "session": sess, "state": "leased", "t_lease": time.time(), "lock": threading.Lock()}
        with self.lock:
            self.trials[tid] = t
            have = bool(self.instances.get(sess["spec"]))
        if not have:                              # boot an instance now so /start does not pay for it (preload)
            self.start_instance(sess["spec"])
        t["srv"] = uds.serve(os.path.join(tdir, "ctl.sock"), lambda m, p, body: self.trial_route(t, m, p, body), mode=0o666)
        return 201, {"lease_id": tid, "ctl": os.path.join(tdir, "ctl.sock")}

    def start(self, t: dict) -> tuple[int, dict]:
        with t["lock"]:
            if t.get("start_result"):
                return 200, t["start_result"]
            s = t["session"]; t0 = time.time()
            inst, new = self.choose(s["spec"], s["config_key"])
            inst.ready.wait(3600)
            if inst.error:
                r = {"started": False, "infra_error": 1, "reason": "build_failed", "error": inst.error}
                t["start_result"] = r; return 500, r
            t_inst = time.time()
            body = {"sid": t["tid"], "config_key": s["config_key"], "trial_dir": self.ct_path(t["dir"]),
                    "data": self.ct_path(os.path.join(t["dir"], "data")), "ctl_dir": self.ct_path(os.path.join(t["dir"], "ctl")),
                    "files": {dst: self.ct_path(os.path.join(t["dir"], "cfg", rel)) for dst, rel in s.get("files", {}).items()},
                    "env": s.get("env", {}), "open_timeout_s": float(s.get("open_timeout_s", 1800)),
                    "fallback_port": s.get("fallback_port")}
            code, r = uds.call(inst.sock, "POST", "/v1/sessions", body, timeout=3700)
            if code >= 300:
                res = {"started": False, "infra_error": 1, "reason": r.get("error", "open_failed")}
                t["start_result"] = res; return 500, res
            level = "image" if new else r["level"]
            timings = dict(r.get("timings", {}), instance_wait_s=round(t_inst - t0, 3), start_wait_s=round(time.time() - t0, 3))
            t.update(state="live", inst=inst, level=level, timings=timings)
            t["start_result"] = {"started": True, "level": level, "timings": timings}
            return 200, t["start_result"]

    def finalize(self, t: dict, b: dict) -> tuple[int, dict]:
        inst = t.get("inst")
        out = {"level": t.get("level"), "timings": t.get("timings")}
        if inst is None:
            return 409, {"error": "not_started"}
        code, r = uds.call(inst.sock, "POST", f"/v1/sessions/{t['tid']}/finalize", {"timeout_s": b.get("timeout_s", 3600)},
                           timeout=float(b.get("timeout_s", 3600)) + 60)
        out["finalize"] = r
        code2, r2 = uds.call(inst.sock, "DELETE", f"/v1/sessions/{t['tid']}", {}, timeout=120)
        out["returned_to_pool"] = r2.get("returned_to_pool")
        env_session = {"format": "efe-env-session/1", "env_path": "shared", "spec": t["session"]["spec"],
                       "service_digest": t["session"].get("service_digest"), "config_key": t["session"]["config_key"],
                       "instance": inst.iid, "session_id": t["tid"], "level": t.get("level"), "seed": t["session"].get("seed"),
                       "timings": dict(t.get("timings") or {}, finalize_s=(r or {}).get("finalize_s")),
                       "returned_to_pool": out["returned_to_pool"], "reuse_level": inst.spec.get("reuse", {}).get("level")}
        try:
            json.dump(env_session, open(os.path.join(t["dir"], "data", "env_session.json"), "w"), indent=1)
        except OSError:
            pass
        t["state"] = "closed"
        try:
            t["srv"].shutdown(); t["srv"].server_close()
        except Exception:  # noqa: BLE001
            pass
        return (200 if code == 200 else 500), out

    def trial_route(self, t: dict, m: str, p: str, b: dict):
        if m == "POST" and p == "/start":
            return self.start(t)
        if m == "POST" and p == "/finalize":
            return self.finalize(t, b)
        if m == "GET" and p == "/status":
            return 200, {"state": t["state"], "level": t.get("level"), "timings": t.get("timings")}
        return 404, {"error": "not found"}

    def route(self, m: str, p: str, b: dict):
        if m == "POST" and p == "/v1/leases":
            return self.lease(b)
        if m == "GET" and p == "/v1/state":
            with self.lock:
                return 200, {name: [{"iid": i.iid, "ready_s": i.ready_s, "error": i.error, **i.state()} for i in insts]
                             for name, insts in self.instances.items()}
        if m == "POST" and p.startswith("/v1/specs/") and p.endswith("/prewarm"):
            name = p.split("/")[3]
            with self.lock:
                insts = list(self.instances.get(name, []))
            if not insts:
                insts = [self.start_instance(name)]
            for inst in insts:
                inst.ready.wait(3600)
                if not inst.error:
                    uds.call(inst.sock, "POST", "/v1/workers", {"n": int(b.get("n", 1))}, timeout=60)
            return 200, {"instances": [i.iid for i in insts]}
        return 404, {"error": "not found"}

    def stop_all(self) -> None:
        for insts in self.instances.values():
            for i in insts:
                if i.proc:
                    i.proc.kill()
                if i.container:
                    subprocess.run([self.a.engine, "rm", "-f", "-t", "2", i.container], capture_output=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", required=True)
    ap.add_argument("--engine", default="podman", help="podman | docker | local")
    ap.add_argument("--ns", choices=["auto", "off"], default="auto")
    ap.add_argument("--gpu", default=None, help="GPU index for GPU specs (CDI nvidia.com/gpu=<i>)")
    ap.add_argument("--cpus", type=float, default=0)
    ap.add_argument("--max-workers", type=int, default=0)
    ap.add_argument("--max-instances", type=int, default=1)
    a = ap.parse_args()
    os.makedirs(os.path.join(a.state, "trials"), exist_ok=True)
    b = Broker(a)
    uds.serve(os.path.join(a.state, "broker.sock"), b.route, mode=0o660)
    print(f"[efe-simd] ready on {a.state}/broker.sock (engine {a.engine})", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        b.stop_all()


if __name__ == "__main__":
    import signal
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    main()
