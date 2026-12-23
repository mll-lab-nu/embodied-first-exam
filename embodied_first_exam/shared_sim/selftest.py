#!/usr/bin/env python3
"""CPU self-test of shared environment services over the toy adapter (embodied_first_exam/standard/toy_server.py):
efe-simd (engine `local`: sessiond as a host process), sessiond, workers, the per-trial proxy, the start handshake,
reset levels, finalize, crash resume and never_started. No containers, no GPU. Needs numpy + requests.

Each scripted episode also runs on the per-trial path (run.sh, as the sim container runs it) and the verdict fields
must be identical.

    python3 embodied_first_exam/shared_sim/selftest.py [--ns auto|off]   # off: no namespaces (fallback env rewriting)"""
from __future__ import annotations
import argparse, json, os, signal, socket, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
STD = os.path.join(os.path.dirname(HERE), "standard")
sys.path[:0] = [HERE, STD]
import numpy as np  # noqa: E402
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
        subprocess.run([sys.executable, os.path.join(STD, "rcb_limited.py"), "end", data, "--timeout", "60"], env=e, capture_output=True)
        return json.load(open(os.path.join(data, "final.json")))
    finally:
        os.killpg(p.pid, signal.SIGKILL)


class Trial:
    def __init__(self, st: str, tid: str, ck: str, env: dict, ns: str):
        self.st, self.tid = st, tid
        self.dir = os.path.join(st, "trials", tid)
        for d in ("cfg", "data", "ctl"):
            os.makedirs(os.path.join(self.dir, d), exist_ok=True)
        json.dump({"spec": "toy", "config_key": ck, "env": env, "files": {}, "fallback_port": free_port() if ns == "off" else None,
                   "open_timeout_s": 60}, open(os.path.join(self.dir, "session.json"), "w"))
        code, r = uds.call(os.path.join(st, "broker.sock"), "POST", "/v1/leases", {"trial_id": tid, "spec": "toy"})
        assert code == 201, r
        self.port = free_port()
        self.proxy = subprocess.Popen([sys.executable, os.path.join(HERE, "proxy.py")],
                                      env={**os.environ, "EFE_TRIAL_DIR": self.dir, "EFE_PROXY_DATA": os.path.join(self.dir, "data"),
                                           "EFE_PROXY_PORT": str(self.port)}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.url = f"http://127.0.0.1:{self.port}"
        t0 = time.time()
        while time.time() - t0 < 10:
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.2).close(); break
            except OSError:
                time.sleep(0.05)

    def finalize(self) -> dict:
        subprocess.run([sys.executable, os.path.join(HERE, "proxy.py"), "finalize", "120"],
                       env={**os.environ, "EFE_TRIAL_DIR": self.dir, "EFE_PROXY_DATA": os.path.join(self.dir, "data")}, capture_output=True)
        self.proxy.kill()
        fin = json.load(open(os.path.join(self.dir, "data", "final.json")))
        try:
            es = json.load(open(os.path.join(self.dir, "data", "env_session.json")))
        except OSError:
            es = {}
        return fin, es


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ns", choices=["auto", "off"], default="auto")
    a = ap.parse_args()
    root = tempfile.mkdtemp(prefix="efe_shared_sim_selftest_")
    pybin = os.path.join(root, "bin"); os.makedirs(pybin)
    open(os.path.join(pybin, "python"), "w").write(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n'); os.chmod(os.path.join(pybin, "python"), 0o755)
    os.environ["PATH"] = pybin + os.pathsep + os.environ["PATH"]
    results = {}
    for reuse in ("config", "none"):
        st = os.path.join(root, f"state-{reuse}"); os.makedirs(os.path.join(st, "specs"))
        nsdata = os.path.join(root, "nsdata"); os.makedirs(nsdata, exist_ok=True)
        spec = {"name": "toy", "image": {}, "runtime": {
            "entry": f"sh {STD}/run.sh", "server": f"{STD}/toy_server.py", "data_dir": nsdata, "workdir": root, "restart_max": 6,
            "collect": 'python "${RCB_SRV}/rcb_limited.py" end "$RCB_DATA" --timeout 60; true',
            "env": {"RCB_SERVER": f"{STD}/toy_server.py", "RCB_SRV": STD, "RCB_STEP_LIMIT": "400"}},
            "reuse": {"level": reuse, "purge_roots": [STD + "/"], "prewarm_imports": ["numpy"]},
            "capacity": {"max_workers": 3, "idle_workers": 1}}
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
                same = {k: fin.get(k) for k in VERDICT} == {k: ref.get(k) for k in VERDICT}
                check(same, f"{tid} ({env['RCB_TOY_MODE']}): verdict == per-trial  {[(k, fin.get(k)) for k in ('success', 'reason', 'live_sha')]}")
                if not same:
                    print("     shared  ", {k: fin.get(k) for k in VERDICT}); print("     pertrial", {k: ref.get(k) for k in VERDICT})
                results[f"{reuse}/{tid}"] = {"level": es.get("level"), "timings": es.get("timings"), "returned": es.get("returned_to_pool")}
            want = ["worker", "seed", "config", "seed"] if reuse == "config" else ["worker"] * 4
            check(levels[1:] == want[1:] and levels[0] in ("worker", "cold"), f"levels {levels} (want {want})")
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
            st_ = uds.call(os.path.join(st, "broker.sock"), "GET", "/v1/state")[1]
            ws = [w for i in st_.get("toy", []) for w in i["workers"]]
            print(f"  workers at the end: {[(w['wid'], w['state'], w['sessions']) for w in ws]}")
        finally:
            simd.send_signal(signal.SIGTERM)
            try:
                simd.wait(10)
            except subprocess.TimeoutExpired:
                simd.kill()
    print(json.dumps(results, indent=1))
    print("PASS" if not FAILS else f"FAILED: {FAILS}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
