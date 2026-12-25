#!/usr/bin/env python3
"""Start-up and throughput benchmark: per-trial sim containers (what Harbor's compose does for the `sim` service) vs
shared environment services (efe-simd + proxy), on the same host, with scripted drivers (no model).

  bench.py trial   --path pertrial|shared --task DIR [--seed S] [--driver hold|oracle] [--state DIR] [--gpu I]
  bench.py batch   --path pertrial|shared --task DIR [--task DIR ...] --k K --concurrency C [...]
Writes one JSON line per trial to --out: timings (env start, start wait, driver, finalize, teardown), the verdict
fields of final.json, the level (shared) and the start-state hashes.

Per-trial emulation (no Harbor, same container settings): podman build of the task's sim image (cached after the first
build, as on a runner), podman run with the compose sim service's env, mounts, caps, shm, GPU and a fresh trusted cache
volume (Harbor gives every trial project its own), readiness = first answer of GET /spec, the collect hook via podman
exec, then podman rm. The shared path runs the copy `shared_sim.py attach` rewrites: a proxy container per trial."""
from __future__ import annotations
import argparse, concurrent.futures as cf, json, os, re, shutil, socket, subprocess, sys, tempfile, threading, time, tomllib
from pathlib import Path

import requests
import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(HERE), str(REPO / "scripts"), str(REPO / "embodied_first_exam" / "standard")]
ENGINE = os.environ.get("EFE_ENGINE", "podman")
VERDICT = ("success", "reason", "infra_error", "live_success", "steps", "calls", "control_steps", "finalized", "live_sha",
           "state_sha", "instance_sha", "instance_exact", "instance_mismatch", "n_actions", "resumes", "gave_up")
PORT_LOCK = threading.Lock()


def free_port() -> int:
    with PORT_LOCK, socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


def sh(argv, **kw):
    return subprocess.run(argv, capture_output=True, text=True, **kw)


def interp(v) -> str:
    import shared_sim
    return shared_sim._interp(v)


def collect(name: str, out: dict) -> None:
    """The trial's collect hook in container `name`, once; never raises (the caller removes the container next)."""
    t0 = time.time()
    try:
        out["finalize_rc"] = sh([ENGINE, "exec", name, "sh", "/srv/finalize.sh"], timeout=3700).returncode
    except (OSError, subprocess.SubprocessError) as exc:
        out["finalize_rc"] = None; out["finalize_error"] = repr(exc)[-300:]
    out["finalize_s"] = round(time.time() - t0, 3)


HOST_SHA: dict = {}
NO_STEP_LIMIT = False


def materialize(task: Path, seed: int | None, root: Path) -> Path:
    """A runner copy of the task with seed S's per-seed files in place (task_seed.py materialize, reduced to what the
    sim side needs: the privileged twin's tests/seeds/<S>/ files over environment/sim/)."""
    dst = root / task.name
    shutil.copytree(task, dst, symlinks=True)
    toml = tomllib.loads((task / "task.toml").read_text())
    if seed is not None and seed != toml.get("metadata", {}).get("instance_seed", 0):
        twin = task.parent / re.sub(r"-(standard|realtime)$", "-privileged", task.name)
        sd = twin / "tests" / "seeds" / str(seed)
        if not sd.is_dir():
            raise SystemExit(f"no seed {seed} files at {sd}")
        for f in sd.iterdir():
            if f.is_file() and (dst / "environment" / "sim" / f.name).exists():
                shutil.copy2(f, dst / "environment" / "sim" / f.name)
    if NO_STEP_LIMIT:
        # bench only, both paths alike: the episode is not cut at the task's step_lim (RCB_STEP_LIMIT), so a recorded
        # oracle longer than it can reach its end (the adapter's runaway guard still applies)
        c = dst / "environment" / "docker-compose.yaml"
        c.write_text(re.sub(r"(?m)^\s*RCB_STEP_LIMIT:.*\n", "", c.read_text()))
    key = f"{task.name}:{seed if seed is not None else toml.get('metadata', {}).get('instance_seed', 0)}"
    inst = dst / "environment" / "sim" / "instance.json"
    if key in HOST_SHA and inst.exists():
        # a test fixture for hosts whose GPU rebuilds the frozen layout to another hash than the recorded one (here:
        # Blackwell, outside the task's gpu_types): the same layout, the hash this host's fresh process builds
        d = json.loads(inst.read_text()); d["state_sha"] = HOST_SHA[key]; inst.write_text(json.dumps(d))
    return dst


def wait_http(url: str, timeout: float) -> float:
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            r = requests.get(url + "/spec", timeout=(2, 600))
            if r.status_code in (200, 409):    # 409: the service answers, but gave up (e.g. instance_mismatch)
                return time.time() - t0
        except requests.RequestException:
            pass
        time.sleep(0.1)
    raise TimeoutError(url)


def drive(url: str, driver: str, task: Path, seconds: float, src: Path | None = None) -> dict:
    t0 = time.time()
    if driver == "oracle":
        sol = task / "solution"
        script = next(iter(sorted(sol.glob("oracle_*.py"))))
        p = sh([sys.executable, str(script)], env={**os.environ, "SIM_URL": url,
                                                   "PYTHONPATH": str(REPO / "embodied_first_exam" / "standard")}, timeout=7200)
        ok = p.returncode == 0
        tail = (p.stdout + p.stderr)[-300:]
    elif driver == "replay":                    # RoboDojo: the privileged twin's recorded positive trajectory, then finish
        import numpy as np, rcb_client
        ok, tail = True, ""
        try:
            src_ = Path(src or task)
            twin = src_.parent / src_.name.replace("-standard", "-privileged")
            acts = np.load(twin / "solution" / "oracle_trajectory.npz")["actions"].astype(np.float64)
            r = rcb_client.Robot(base=url, timeout=1800)
            hz = float(r.spec()["control_hz"])
            r.get_obs()
            for i in range(0, len(acts), 200):
                res = r.submit("joint_position", acts[i:i + 200], dt=1.0 / hz, video="none")
            tail = f"rows={len(acts)} control_steps={res.meta.get('control_steps')}"
            r.finish()
        except rcb_client.EpisodeOver as e:
            tail = f"episode over: {e}"[:200]
    elif driver == "wiggle":                    # RoboDojo: 2 s of joint moves around the instance's start action, then finish
        import numpy as np, rcb_client
        ok, tail = True, ""
        try:
            r = rcb_client.Robot(base=url, timeout=600)
            sp = r.spec(); hz = float(sp["control_hz"])
            a0 = np.array(json.loads((task / "environment" / "sim" / "instance.json").read_text())["start_action"], dtype=np.float64)
            n = int(2 * hz); A = np.tile(a0, (n, 1))
            A[:, 0] += 0.25 * np.sin(np.linspace(0, np.pi, n)); A[:, 7] -= 0.25 * np.sin(np.linspace(0, np.pi, n))
            r.get_obs()
            res = r.submit("joint_position", A, dt=1.0 / hz, video="none")
            tail = f"control_steps={res.meta.get('control_steps')}"
            r.finish()
        except rcb_client.EpisodeOver as e:
            tail = f"episode over: {e}"[:200]
    else:
        import rcb_client
        ok, tail = True, ""
        try:
            r = rcb_client.Robot(base=url, timeout=600)
            r.spec()
            r.get_obs()
            r.hold(seconds)
            r.finish()
        except rcb_client.EpisodeOver as e:      # the task's own failure ended the episode (a valid trial)
            tail = f"episode over: {e}"[:200]
    return {"driver_s": round(time.time() - t0, 3), "driver_ok": ok, "driver_tail": tail}


def read_final(d: Path) -> dict:
    try:
        fin = json.loads((d / "final.json").read_text())
    except (OSError, ValueError):
        return {"final": None}
    return {"final": {k: fin.get(k) for k in VERDICT if k in fin}}


def complete(r: dict) -> bool:
    """A trial that counts for the throughput: it ran and has a finalized verdict (a task failure counts, infra does not)."""
    fin = r.get("final") or {}
    return not r.get("error") and bool(fin.get("finalized")) and not fin.get("infra_error")


# ---------------------------------------------------------------- per-trial path
def build_pertrial(copy: Path) -> tuple[str, float]:
    tag = f"localhost/efe-pt:{copy.name.lower()[:100]}"
    import spec as S
    df = copy / "environment" / "sim" / "Dockerfile"
    base = S.cache_from(copy)
    if base:                                 # the prebuilt base image stands for the cache_from hit (see spec.collapse_recipe)
        df.write_text(S.collapse_recipe(df.read_text(), base))
    t0 = time.time()
    p = sh([ENGINE, "build", "-q", "-t", tag, str(copy / "environment" / "sim")])
    if p.returncode != 0:
        raise RuntimeError(p.stderr[-800:])
    return tag, time.time() - t0


def run_pertrial(task: Path, seed, driver: str, gpu, hold_s: float, root: Path, tid: str) -> dict:
    out = {"path": "pertrial", "task": task.name, "seed": seed, "tid": tid}
    copy = materialize(task, seed, root / tid)
    tag, out["build_s"] = build_pertrial(copy)
    compose = yaml.safe_load((copy / "environment" / "docker-compose.yaml").read_text())
    sim = compose["services"]["sim"]
    data = root / tid / "data"; data.mkdir(parents=True)
    port = free_port(); name = f"efe-pt-{tid}"
    argv = [ENGINE, "run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:8000", "--security-opt", "label=disable",
            "-v", f"{data}:/data", "-w", sim.get("working_dir", "/tmp")]
    for k, flag in (("cpus", "--cpus"), ("mem_limit", "--memory"), ("pids_limit", "--pids-limit"), ("shm_size", "--shm-size")):
        if k in sim:
            argv += [flag, str(sim[k])]
    for v in sim.get("volumes", []) or []:
        src, dst = v.split(":")[:2]
        if src.startswith("./"):
            argv += ["-v", f"{copy / 'environment' / src[2:]}:{dst}:ro"]
        elif dst == "/cache":
            argv += ["-v", f"efe-pt-cache-{tid}:{dst}"]          # a fresh trusted cache volume per trial project
    for k, v in (sim.get("environment") or {}).items():
        argv += ["-e", f"{k}={interp(v)}"]
    if (sim.get("deploy") or {}).get("resources", {}).get("reservations", {}).get("devices") and gpu is not None:
        argv += ["--device", f"nvidia.com/gpu={gpu}"]
    cmd = sim.get("command")
    argv += [tag] + (cmd.split() if isinstance(cmd, str) else list(cmd))
    t0 = time.time()
    p = sh(argv)
    if p.returncode != 0:
        raise RuntimeError(p.stderr[-800:])
    out["run_s"] = round(time.time() - t0, 3)
    try:
        out["ready_s"] = round(wait_http(f"http://127.0.0.1:{port}", 3600) + out["run_s"], 3)
        out["env_start_s"] = out["ready_s"]                       # container start -> first answer
        out.update(drive(f"http://127.0.0.1:{port}", driver, copy, hold_s, src=task))
    finally:
        collect(name, out)                    # also after a failed driver, as Harbor's collect hook
        t2 = time.time()
        sh([ENGINE, "rm", "-f", "-t", "2", name]); sh([ENGINE, "volume", "rm", "-f", f"efe-pt-cache-{tid}"])
        out["teardown_s"] = round(time.time() - t2, 3)
    out.update(read_final(data))
    out["total_s"] = round(time.time() - t0 + out["build_s"], 3)
    return out


# ---------------------------------------------------------------- shared path
def run_shared(task: Path, seed, driver: str, state: Path, hold_s: float, root: Path, tid: str, spec: str | None,
               proxy_image: str) -> dict:
    import shared_sim
    out = {"path": "shared", "task": task.name, "seed": seed, "tid": tid}
    t0 = time.time()
    copy = materialize(task, seed, root / tid)
    at = shared_sim.attach(copy, state, tid, spec, proxy_image)
    out["attach_s"] = round(time.time() - t0, 3)
    compose = yaml.safe_load((copy / "environment" / "docker-compose.yaml").read_text())
    sim = compose["services"]["sim"]
    port = free_port(); name = f"efe-px-{tid}"
    argv = [ENGINE, "run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:8000", "--security-opt", "label=disable",
            "--cpus", str(sim["cpus"]), "--memory", sim["mem_limit"], "-w", "/tmp"]
    for v in sim["volumes"]:
        argv += ["-v", v]
    argv += [sim["image"]] + sim["command"]
    t1 = time.time()
    p = sh(argv)
    if p.returncode != 0:
        raise RuntimeError(p.stderr[-800:])
    out["run_s"] = round(time.time() - t1, 3)
    tdir = Path(at["trial_dir"])
    try:
        out["ready_s"] = round(wait_http(f"http://127.0.0.1:{port}", 3600) + out["run_s"], 3)   # first request: opens the session
        ps = json.loads((tdir / "proxy_start.json").read_text())
        out["env_start_s"] = out["ready_s"]
        out["level"] = ps.get("level"); out["session_timings"] = ps.get("timings")
        out.update(drive(f"http://127.0.0.1:{port}", driver, copy, hold_s, src=task))
    finally:
        collect(name, out)
        t3 = time.time()
        sh([ENGINE, "rm", "-f", "-t", "2", name])
        out["teardown_s"] = round(time.time() - t3, 3)
    out.update(read_final(tdir / "data"))
    try:
        out["env_session"] = json.loads((tdir / "data" / "env_session.json").read_text())
    except (OSError, ValueError):
        pass
    out["total_s"] = round(time.time() - t0, 3)
    return out


def one(a, task: Path, seed, tid: str) -> dict:
    root = Path(a.work)
    try:
        if a.path == "pertrial":
            r = run_pertrial(task, seed, a.driver, a.gpu, a.hold_s, root, tid)
        else:
            r = run_shared(task, seed, a.driver, Path(a.state), a.hold_s, root, tid, a.spec, a.proxy_image)
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        r = {"path": a.path, "task": task.name, "seed": seed, "tid": tid, "error": repr(exc)[-600:]}
    r["tag"] = a.tag
    with open(a.out, "a") as f:
        f.write(json.dumps(r) + "\n")
    print(json.dumps({k: r.get(k) for k in ("tid", "path", "task", "seed", "level", "env_start_s", "driver_s", "finalize_s",
                                            "total_s", "error")}), flush=True)
    return r


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["trial", "batch"])
    ap.add_argument("--path", choices=["pertrial", "shared"], required=True)
    ap.add_argument("--task", action="append", default=[])
    ap.add_argument("--seeds", default="", help="comma list, cycled over the trials (default: the task's instance seed)")
    ap.add_argument("--k", type=int, default=1)
    ap.add_argument("--concurrency", type=int, default=1)
    ap.add_argument("--driver", choices=["hold", "oracle", "wiggle", "replay"], default="hold")
    ap.add_argument("--hold-s", type=float, default=2.0)
    ap.add_argument("--state", default="")
    ap.add_argument("--spec", default=None)
    ap.add_argument("--gpu", default=None)
    ap.add_argument("--proxy-image", default="docker.io/library/python:3.12-slim")
    ap.add_argument("--work", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", default="")
    ap.add_argument("--no-step-limit", action="store_true", help="drop RCB_STEP_LIMIT from the copy (both paths)")
    ap.add_argument("--host-sha", default="", help="JSON {task:seed: state_sha} to re-record instance.json for this host")
    a = ap.parse_args()
    global NO_STEP_LIMIT
    NO_STEP_LIMIT = a.no_step_limit
    if a.host_sha and os.path.exists(a.host_sha):
        HOST_SHA.update(json.load(open(a.host_sha)))
    a.work = a.work or tempfile.mkdtemp(prefix="efe-bench-")
    tasks = [Path(t).resolve() for t in a.task]
    seeds = [int(s) for s in a.seeds.split(",") if s.strip()] or [None]
    jobs = []
    n = 0
    for rep in range(a.k):
        for t in tasks:
            jobs.append((t, seeds[n % len(seeds)], f"{a.tag or 'b'}-{n:03d}-{int(time.time()) % 100000}")); n += 1
    t0 = time.time()
    with cf.ThreadPoolExecutor(a.concurrency) as ex:
        res = list(ex.map(lambda j: one(a, *j), jobs))
    wall = time.time() - t0
    ok = [r for r in res if complete(r)]
    summ = {"summary": True, "path": a.path, "tag": a.tag, "n": len(res), "ok": len(ok), "concurrency": a.concurrency,
            "wall_s": round(wall, 1), "trials_per_hour": round(3600 * len(ok) / wall, 1) if wall else None}
    with open(a.out, "a") as f:
        f.write(json.dumps(summ) + "\n")
    print(json.dumps(summ), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
