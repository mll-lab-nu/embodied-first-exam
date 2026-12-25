#!/usr/bin/env python3
"""CPU self-test of shared environment services over the toy adapter (embodied_first_exam/standard/toy_server.py):
efe-simd (engine `local`: sessiond as a host process), sessiond, workers, the per-trial proxy, the start handshake,
reset levels, finalize, crash resume, never_started and an agent ended during the start; then lifetimes with short timers: a pool lease (two attempts of
one task copy), heartbeat loss, lease idle expiry, worker idle reclaim, instance idle stop, version drain. No containers,
no GPU. Needs numpy + requests.

Each scripted episode also runs on the per-trial path (run.sh, as the sim container runs it) and the verdict fields
must be identical.

    python3 embodied_first_exam/shared_sim/selftest.py [--ns auto|off]   # off: no namespaces (env rewriting, a port per worker)"""
from __future__ import annotations
import argparse, json, os, signal, socket, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
STD = os.path.join(os.path.dirname(HERE), "standard")
sys.path[:0] = [HERE, STD]
import numpy as np  # noqa: E402
import requests  # noqa: E402
import rcb_client  # noqa: E402
import uds  # noqa: E402

VERDICT = ("success", "reason", "infra_error", "live_success", "steps", "control_steps", "finalized", "live_sha", "n_actions")
FAILS: list[str] = []


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


def check(cond: bool, what: str) -> None:
    print(("  ok   " if cond else "  FAIL ") + what, flush=True)
    if not cond:
        FAILS.append(what)


# the collect command of both paths: `end`, then a dumped episode becomes the verdict (what a real finalize.sh does)
COLLECT = """import json, os, subprocess, sys
srv, d = os.environ["RCB_SRV"], os.environ["RCB_DATA"]
subprocess.run([sys.executable, os.path.join(srv, "rcb_limited.py"), "end", d, "--timeout", "60"])
fin, ep = os.path.join(d, "final.json"), os.path.join(d, "episode.json")
if os.path.exists(ep):
    out = {**json.load(open(fin)), **json.load(open(ep)), "finalized": True, "graded_by": "live"}
    json.dump(dict(out, live_success=bool(out["success"])), open(fin, "w"))
"""
# the toy adapter, up only after TOY_START_DELAY_S (a simulator that loads for long)
SLOW = """import os, runpy, sys, time
time.sleep(float(os.environ["TOY_START_DELAY_S"]))
sys.argv[0] = os.environ["TOY_SERVER"]; runpy.run_path(sys.argv[0], run_name="__main__")
"""


def drive(url: str, xs) -> None:
    r = rcb_client.Robot(base=url, timeout=60)
    r.spec()
    for x in xs:
        r.submit("joint_position", np.full((5, 3), x), dt=0.05, video="none")
    r.finish()


def pertrial(root: str, name: str, env: dict, xs) -> dict:
    """The per-trial path: run.sh + toy_server, driven, then the collect hook."""
    data = os.path.join(root, "pt-" + name); os.makedirs(data)
    port = free_port()
    e = {**os.environ, **env, "RCB_DATA": data, "RCB_TOY_PORT": str(port), "RCB_PORT": str(port), "RCB_SERVER": os.path.join(STD, "toy_server.py")}
    p = subprocess.Popen(["sh", os.path.join(STD, "run.sh")], env=e, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        rcb_client.Robot(base=f"http://127.0.0.1:{port}", timeout=60).wait_ready(60)
        drive(f"http://127.0.0.1:{port}", xs)
        subprocess.run([sys.executable, os.path.join(root, "collect.py")], env={**e, "RCB_SRV": STD}, capture_output=True)
        return json.load(open(os.path.join(data, "final.json")))
    finally:
        os.killpg(p.pid, signal.SIGKILL)


def lease(st: str, tid: str, ck: str, env: dict, ns: str, digest: str | None = None, pool: bool = False) -> str:
    d = os.path.join(st, "trials", tid)
    for x in (("cfg",) if pool else ("cfg", "data", "ctl")):
        os.makedirs(os.path.join(d, x), exist_ok=True)
    json.dump({"spec": "toy", "config_key": ck, "env": env, "files": {},
               "open_timeout_s": 60, "service_digest": digest, "pool": pool}, open(os.path.join(d, "session.json"), "w"))
    code, r = uds.call(os.path.join(st, "broker.sock"), "POST", "/v1/leases", {"trial_id": tid, "spec": "toy", "pool": pool})
    assert code == 201, r
    return d


class Proxy:
    """One trial's proxy (a host process here; the `sim` container in a run). Pool mode: its own claim file and /data."""
    def __init__(self, tdir: str, data: str, pool: bool = False, hb_s: float = 15):
        self.dir, self.data = tdir, data
        os.makedirs(data, exist_ok=True)
        self.env = {**os.environ, "EFE_TRIAL_DIR": tdir, "EFE_PROXY_DATA": data, "EFE_HB_S": str(hb_s),
                    "EFE_CLAIM_FILE": os.path.join(data, ".claim.json"), **({"EFE_POOL": "1"} if pool else {})}
        self.port = free_port()
        self.proc = subprocess.Popen([sys.executable, os.path.join(HERE, "proxy.py")], env={**self.env, "EFE_PROXY_PORT": str(self.port)},
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.url = f"http://127.0.0.1:{self.port}"
        t0 = time.time()
        while time.time() - t0 < 10:
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.2).close(); break
            except OSError:
                time.sleep(0.05)

    def finalize(self, timeout_s: float = 120) -> tuple[dict, dict]:
        subprocess.run([sys.executable, os.path.join(HERE, "proxy.py"), "finalize", str(timeout_s)], env=self.env, capture_output=True)
        self.proc.kill()
        fin = json.load(open(os.path.join(self.data, "final.json")))
        try:
            es = json.load(open(os.path.join(self.data, "env_session.json")))
        except OSError:
            es = {}
        return fin, es


class Trial(Proxy):
    def __init__(self, st: str, tid: str, ck: str, env: dict, ns: str, digest: str | None = None, hb_s: float = 15):
        self.st, self.tid = st, tid
        d = lease(st, tid, ck, env, ns, digest)
        super().__init__(d, os.path.join(d, "data"), hb_s=hb_s)


def toy_spec(root: str, nsdata: str, reuse: str, digest: str | None = None) -> dict:
    return {"name": "toy", "image": {}, "service_digest": digest, "runtime": {
        "entry": f"sh {STD}/run.sh", "server": f"{STD}/toy_server.py", "data_dir": nsdata, "workdir": root, "restart_max": 6,
        "collect": f"python {root}/collect.py",
        "env": {"RCB_SERVER": f"{STD}/toy_server.py", "RCB_SRV": STD, "RCB_STEP_LIMIT": "400"}},
        "reuse": {"level": reuse, "purge_roots": [STD + "/"], "prewarm_imports": ["numpy"]},
        "capacity": {"max_workers": 3, "idle_workers": 1}}


def until(pred, timeout: float, step: float = 0.2):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(step)
    return pred()


def procs(root: str) -> list[str]:
    """This user's processes that name `root`, without this one."""
    out = []
    for p in os.listdir("/proc"):
        if p.isdigit() and int(p) != os.getpid():
            try:
                text = [open(f"/proc/{p}/{f}", "rb").read() for f in ("cmdline", "environ")]
            except OSError:
                continue
            if text[0] and f"{root}/state".encode() in b"\0".join(text):
                out.append(p + " " + text[0].replace(b"\0", b" ").decode(errors="replace")[:120])
    return out


def end_during_start(st: str, ns: str, root: str) -> None:
    """The agent is ended while its first request still waits for the simulator: never "the agent did not start"."""
    import threading
    bs = os.path.join(st, "broker.sock")
    for tid, delay, hook_s in (("early-wait", 3, 120), ("early-cancel", 8, 4)):
        tr = Trial(st, tid, "A", {"RCB_TOY_MODE": "inprocess", "RCB_SERVER": os.path.join(root, "slow.py"), "TOY_SERVER": f"{STD}/toy_server.py",
                                  "TOY_START_DELAY_S": str(delay)}, ns)
        def ask(url=tr.url):
            try:
                requests.get(url + "/spec", timeout=60)
            except requests.RequestException:
                pass
        threading.Thread(target=ask, daemon=True).start()
        until(lambda: any(w["state"] == "busy" for i in uds.call(bs, "GET", "/v1/state")[1]["instances"]["toy"] for w in i["workers"]), 20)
        fin, _ = tr.finalize(hook_s)
        if tid == "early-wait":
            check(fin.get("finalized") is True and not fin.get("infra_error") and fin.get("reason") == "timeout",
                  f"ended during the start: the session opens and is collected ({fin.get('reason')})")
        else:
            check(fin.get("infra_error") == 1 and fin.get("reason") != "never_started",
                  f"ended during a start longer than the hook: infra, not the agent's failure ({fin.get('reason')})")
    idle = until(lambda: all(w["state"] != "busy" for i in uds.call(bs, "GET", "/v1/state")[1]["instances"]["toy"] for w in i["workers"]), 20)
    check(bool(idle), "ended during the start: no worker stays busy")


def lifetimes(root: str, ns: str) -> None:
    """Pool lease, heartbeat loss, lease idle, worker idle reclaim, instance idle stop and version drain (short timers)."""
    import threading
    st = os.path.join(root, "state-life"); os.makedirs(os.path.join(st, "specs"))
    nsdata = os.path.join(root, "nsdata"); os.makedirs(nsdata, exist_ok=True)
    spec_path = os.path.join(st, "specs", "toy.json")
    json.dump(toy_spec(root, nsdata, "config", "d1"), open(spec_path, "w"))
    log = open(os.path.join(st, "simd.log"), "ab")
    T = {"hb": 3.0, "lease_idle": 4.0, "inst_idle": 10.0, "drain": 2.0, "worker_idle": 2.0}
    simd = subprocess.Popen([sys.executable, os.path.join(HERE, "simd.py"), "--state", st, "--engine", "local", "--ns", ns,
                             "--hb-ttl", str(T["hb"]), "--lease-idle", str(T["lease_idle"]), "--inst-idle", str(T["inst_idle"]),
                             "--drain-grace", str(T["drain"]), "--worker-idle", str(T["worker_idle"]), "--reap-s", "0.5"],
                            stdout=log, stderr=log)
    bs = os.path.join(st, "broker.sock")
    state = lambda: uds.call(bs, "GET", "/v1/state")[1]  # noqa: E731
    try:
        until(lambda: os.path.exists(bs), 10)
        print(f"== lifetimes ns={ns} ({T})", flush=True)
        # pool: one task copy run twice at once; each proxy claims its own attempt and gets its own data back
        env = {"RCB_TOY_MODE": "inprocess"}
        pdir = lease(st, "job--toy-standard", "A", env, ns, "d1", pool=True)
        px = [Proxy(pdir, os.path.join(root, f"pool-data-{i}"), pool=True, hb_s=0.5) for i in (1, 2)]
        xss = [[0.1, 0.3, 0.5], [0.2, 0.4]]
        ths = [threading.Thread(target=drive, args=(p.url, xs)) for p, xs in zip(px, xss)]
        [t.start() for t in ths]; [t.join() for t in ths]
        outs = [p.finalize() for p in px]
        claims = sorted(json.load(open(os.path.join(p.data, ".claim.json")))["claim"] for p in px)
        check(claims == [1, 2], f"pool: two attempts, claims {claims}")
        for i, ((fin, es), xs) in enumerate(zip(outs, xss)):
            ref = pertrial(root, f"pool-{i}", env, xs)
            check(fin.get("finalized") is True and {k: fin.get(k) for k in VERDICT} == {k: ref.get(k) for k in VERDICT},
                  f"pool attempt {i + 1}: its /data has its own verdict == per-trial ({fin.get('live_sha')}, level {es.get('level')})")
        # heartbeat loss: the proxy dies mid-episode; the broker closes the session and discards the worker
        tr = Trial(st, "hb", "A", env, ns, "d1", hb_s=0.5)
        r = rcb_client.Robot(base=tr.url, timeout=60); r.spec()
        r.submit("joint_position", np.full((5, 3), 0.2), dt=0.05, video="none")
        tr.proc.kill()
        exp = until(lambda: state()["trials"].get("hb", {}).get("expired"), T["hb"] + 8)
        fin = json.load(open(os.path.join(tr.dir, "data", "final.json"))) if exp else {}
        check(exp == "heartbeat_lost" and fin.get("infra_error") == 1, f"heartbeat lost: lease expired ({exp}), final {fin.get('reason')}")
        ws = until(lambda: [w for i in state()["instances"].get("toy", []) for w in i["workers"] if w["state"] == "busy"] == [], 10)
        check(bool(ws), "heartbeat lost: no busy worker left (the session's worker was discarded)")
        # lease idle: leased, never started, no heartbeat
        lease(st, "idle", "A", env, ns, "d1")
        exp = until(lambda: state()["trials"].get("idle", {}).get("expired"), T["lease_idle"] + 8)
        check(exp == "lease_idle", f"lease never started: expired ({exp})")
        # worker idle reclaim: only the scene-free prewarmed worker stays
        ok = until(lambda: [(w["state"], w["config_key"]) for i in state()["instances"].get("toy", []) for w in i["workers"]] == [("idle", None)],
                   T["worker_idle"] + 10)
        check(bool(ok), f"worker idle reclaim: {[(w['wid'], w['state'], w['config_key']) for i in state()['instances'].get('toy', []) for w in i['workers']]}")
        # instance idle: no session for inst_idle -> stopped
        ok = until(lambda: state()["instances"].get("toy") == [], T["inst_idle"] + 10)
        check(bool(ok), "instance idle: stopped")
        # version drain: a live trial on digest d1; the spec moves to d2; a d2 trial gets a new instance; d1 drains
        old = Trial(st, "v1", "A", env, ns, "d1", hb_s=0.5)
        r = rcb_client.Robot(base=old.url, timeout=60); r.spec()
        r.submit("joint_position", np.full((5, 3), 0.2), dt=0.05, video="none")
        json.dump(toy_spec(root, nsdata, "config", "d2"), open(spec_path, "w"))
        new = Trial(st, "v2", "A", env, ns, "d2", hb_s=0.5)
        drive(new.url, [0.3])
        fin2, es2 = new.finalize()
        insts = state()["instances"]["toy"]
        check(len(insts) == 2 and {i["digest"]: i["draining"] for i in insts} == {"d1": True, "d2": False},
              f"drain: d2 trial on a new instance (level {es2.get('level')}), d1 draining {[(i['iid'], i['digest'], i['draining']) for i in insts]}")
        r.submit("joint_position", np.full((5, 3), 0.4), dt=0.05, video="none"); r.finish()
        fin1, es1 = old.finalize()
        check(fin1.get("finalized") and not fin1.get("infra_error"), f"drain: the d1 trial finished on its instance ({es1.get('instance')})")
        ok = until(lambda: [i["digest"] for i in state()["instances"]["toy"]] == ["d2"], T["drain"] + 8)
        check(bool(ok), f"drain: the d1 instance stopped after its last session {[i['digest'] for i in state()['instances']['toy']]}")
        # a trial attached under the retired digest: no instance of it -> infra (rerun), never another version
        late = Trial(st, "late", "A", env, ns, "d1", hb_s=0.5)
        try:
            rcb_client.Robot(base=late.url, timeout=20).spec()
        except Exception:  # noqa: BLE001
            pass
        ans = requests.get(late.url + "/spec", timeout=20)
        check(ans.status_code == 409 and ans.json().get("gave_up") is True and "retired" not in ans.text,
              f"retired digest: the agent gets the per-trial give-up answer, not the cause ({ans.status_code} {ans.text})")
        fin3, _ = late.finalize()
        st_late = json.load(open(os.path.join(late.dir, "proxy_start.json")))
        check(st_late.get("reason") == "service_version_retired" and fin3.get("infra_error") == 1,
              f"retired digest: start refused ({st_late.get('reason')}), final {fin3.get('reason')}")
    finally:
        simd.send_signal(signal.SIGTERM)
        try:
            simd.wait(10)
        except subprocess.TimeoutExpired:
            simd.kill()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ns", choices=["auto", "off"], default="auto")
    a = ap.parse_args()
    root = tempfile.mkdtemp(prefix="efe_shared_sim_selftest_")
    pybin = os.path.join(root, "bin"); os.makedirs(pybin)
    open(os.path.join(pybin, "python"), "w").write(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n'); os.chmod(os.path.join(pybin, "python"), 0o755)
    os.environ["PATH"] = pybin + os.pathsep + os.environ["PATH"]
    for name, text in (("collect.py", COLLECT), ("slow.py", SLOW)):
        open(os.path.join(root, name), "w").write(text)
    results = {}
    for reuse in ("config", "none"):
        st = os.path.join(root, f"state-{reuse}"); os.makedirs(os.path.join(st, "specs"))
        nsdata = os.path.join(root, "nsdata"); os.makedirs(nsdata, exist_ok=True)
        spec = toy_spec(root, nsdata, reuse)
        json.dump(spec, open(os.path.join(st, "specs", "toy.json"), "w"))
        log = open(os.path.join(st, "simd.log"), "ab")
        simd = subprocess.Popen([sys.executable, os.path.join(HERE, "simd.py"), "--state", st, "--engine", "local", "--ns", a.ns],
                                stdout=log, stderr=log)
        try:
            for _ in range(100):
                if os.path.exists(os.path.join(st, "broker.sock")):
                    break
                time.sleep(0.1)
            print(f"== reuse={reuse} ns={a.ns}", flush=True)
            plan = [("t1", "A", {"RCB_TOY_MODE": "inprocess"}, [0.1, 0.3, 0.5]),
                    ("t2", "A", {"RCB_TOY_MODE": "inprocess"}, [0.2, 0.4]),
                    ("t3", "B", {"RCB_TOY_MODE": "dump"}, [0.3, 0.6, 0.9]),
                    ("t4", "B", {"RCB_TOY_MODE": "inprocess"}, [0.5, 0.95, 0.95, 0.95])]
            levels = []
            for tid, ck, env, xs in plan:
                tr = Trial(st, tid, ck, env, a.ns)
                drive(tr.url, xs)
                fin, es = tr.finalize()
                levels.append(es.get("level"))
                ref = pertrial(root, f"{reuse}-{tid}", env, xs)
                same = fin.get("finalized") is True and {k: fin.get(k) for k in VERDICT} == {k: ref.get(k) for k in VERDICT}
                check(same, f"{tid} ({env['RCB_TOY_MODE']}): verdict == per-trial  {[(k, fin.get(k)) for k in ('success', 'reason', 'live_sha')]}")
                if not same:
                    print("     shared  ", {k: fin.get(k) for k in VERDICT}); print("     pertrial", {k: ref.get(k) for k in VERDICT})
                results[f"{reuse}/{tid}"] = {"level": es.get("level"), "timings": es.get("timings"), "returned": es.get("returned_to_pool")}
            want = ["worker", "seed", "config", "seed"] if reuse == "config" else ["worker"] * 4
            check(levels[1:] == want[1:] and levels[0] in ("worker", "cold"), f"levels {levels} (want {want})")
            # the proxy answers nothing itself: /start is an unknown path of the service, as on the per-trial path
            tr = Trial(st, "start", "A", {"RCB_TOY_MODE": "inprocess"}, a.ns)
            x, y = (requests.post(tr.url + p, data=b"{}", timeout=60) for p in ("/start", "/no-such-path"))
            drop = ("Date",)
            check(x.status_code == y.status_code == 404 and x.text == y.text
                  and {k: v for k, v in x.headers.items() if k not in drop} == {k: v for k, v in y.headers.items() if k not in drop},
                  f"POST /start is answered as any unknown path ({x.status_code} {x.text})")
            tr.finalize()
            # crash mid-session: the worker process dies; the session resumes in a fresh worker from its journal
            tr = Trial(st, "crash", "A", {"RCB_TOY_MODE": "inprocess"}, a.ns)
            r = rcb_client.Robot(base=tr.url, timeout=60); r.spec()
            r.submit("joint_position", np.full((5, 3), 0.2), dt=0.05, video="none")
            pid = int(open(os.path.join(tr.dir, "data", "server.pid")).read())
            os.kill(pid, signal.SIGKILL)
            time.sleep(1.0)
            ok = False
            for _ in range(100):
                try:
                    r.submit("joint_position", np.full((5, 3), 0.4), dt=0.05, video="none"); ok = True; break
                except Exception:  # noqa: BLE001
                    time.sleep(0.3)
            r.finish()
            fin, es = tr.finalize()
            check(ok and fin.get("resumes", 0) >= 1 and fin.get("finalized"), f"crash: resumed (resumes={fin.get('resumes')}), finalized, steps={fin.get('steps')}")
            check(es.get("returned_to_pool") is False, "crash: the worker is not returned to the pool")
            # never started: the agent ended without a request
            tr = Trial(st, "never", "A", {"RCB_TOY_MODE": "inprocess"}, a.ns)
            fin, es = tr.finalize()
            check(fin.get("reason") == "never_started" and fin.get("infra_error") == 0, "never_started: graded failure, not infra")
            if reuse == "none":
                end_during_start(st, a.ns, root)
            st_ = uds.call(os.path.join(st, "broker.sock"), "GET", "/v1/state")[1]
            ws = [w for i in st_["instances"].get("toy", []) for w in i["workers"]]
            print(f"  workers at the end: {[(w['wid'], w['state'], w['sessions']) for w in ws]}")
        finally:
            simd.send_signal(signal.SIGTERM)
            try:
                simd.wait(10)
            except subprocess.TimeoutExpired:
                simd.kill()
    lifetimes(root, a.ns)
    # every process of a session has the root in its command line or environment
    left = until(lambda: not procs(root), 15)
    check(bool(left), f"the brokers are stopped: no worker or adapter is left {procs(root)}")
    print(json.dumps(results, indent=1))
    print("PASS" if not FAILS else f"FAILED: {FAILS}")
    if not FAILS:
        import shutil
        shutil.rmtree(root, ignore_errors=True)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
