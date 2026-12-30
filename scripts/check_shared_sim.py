#!/usr/bin/env python3
"""Does a task behave the same in a shared simulator container (simshare/) as in its own container?

    python3 scripts/check_shared_sim.py --suites robotwin-2,pandadyn --gpu 0 --out results.jsonl

Needs: Linux, podman or docker, the suites' base images on this host, Python 3.11+ with numpy, requests and pyyaml. No network and no
GitHub: files-only images are taken from the repository next to this file (--repo). Nothing is pulled. Suites with a data set need its
directory: --env RCB_BEHAVIOR_DATA=/path (behavior-1k, ispatialgym), RCB_MANIGUARD_DATA (maniguard), RCB_ROBOWITS_BLENDERKIT (12 robowits tasks).

Per task and driver: the task's own container, then a shared container with two sessions at the same time, driven the same way.
- CPU simulators, driver `actions`: every camera image, the proprioception, the steps, the start hash and the verdict must be equal.
- GPU simulators, driver `nop`: both healthy, equal start hash (unless two own containers differ too: noted), equal verdict.
- `solution`, where the task has a reference solution: equal verdict (CPU: equal steps and end state too).
Per suite also: `inside` (what an agent's container next to the proxy can reach, and what a session's root shows) and `memory` (one own
container against one shared container with two sessions, measured).

With --reuse start (or imports): the same comparison for sessions forked from simulator processes that stay open (simshare/README.md),
--lanes at a time: every task forwards and backwards, so each also runs after another task; then one whose server is killed at its start (it
must resume and end the same), one that is dropped without a result, and one after them; then the reference solution of every task that has one, once in its
own container and twice shared (`reuse-<level>-solution`). Rows `reuse-<level>`, with where each session came
from and its start time; `reuse-separate`: no process of a session holds a file or socket of another; `reuse-memory`: 1, 2 and 4 sessions at
once (proportional set size, so shared pages count once), with and without reuse, CPU suites only. services/shared_sim.toml lists a suite after this.

On a host shared with others: every container and folder of a run carries the run's own random id and is written to <work>/<id>/created.txt; only
those are removed at the end. What earlier runs left is listed and left. nvidia-smi is asked about the given GPU only. A pair waits for nothing:
when the host's free memory (or the GPU's) is short it is skipped, with the reason, and tried again by the next run. The look from inside reads
/proc and files and connects to nothing; --active-look also scans the ports and calls control addresses (for a machine of one's own).

One JSON line per comparison in --out. A finished one is not run again (--again: those that were not equal). Exit code: 0 everything
equal; 1 a difference or a reachable thing; 2 something could not be compared (image missing, own container unhealthy); 3 usage."""
from __future__ import annotations
import argparse, concurrent.futures as cf, json, os, re, shutil, signal, socket, subprocess as sp, sys, threading, time, uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent if (HERE.parent / "simshare").is_dir() else HERE / "efe"
OPUS = "behavior-1k,roboarc,robodojo,embodiedswe,ispatialgym,maniguard,pandadyn,robotwin-2,yamlab,embodied-olympics-match,dextoolbench,robowits"
VERDICT = ("success", "reason", "infra_error", "gave_up", "instance_mismatch", "finalized", "steps", "control_steps", "physics_steps", "n_actions", "live_sha",
           "state_sha", "instance_sha", "instance_exact", "resumes", "score", "winner")
SAME_ACROSS_GPU_RUNS = ("success", "gave_up", "instance_mismatch", "finalized", "infra_error")
RUN = uuid.uuid4().hex[:10]                           # in the name of everything this run makes
TAG = f"efechk-{RUN}"
LOCK = threading.Lock()


def sh(*a, timeout: float = 600, data: bytes | None = None, check: bool = False) -> sp.CompletedProcess:
    p = sp.run([str(x) for x in a], capture_output=True, timeout=timeout, input=data)
    if check and p.returncode:
        raise RuntimeError(f"{' '.join(map(str, a))[:200]}: {p.stderr.decode(errors='replace').strip()[-500:]}")
    return p


def free_port() -> int:
    with LOCK, socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]


class Missing(Exception):
    """The comparison is not possible on this host."""


# ---------------------------------------------------------------- images on this host
class Images:
    def __init__(self, a):
        self.a, self.given = a, dict(x.split("=", 1) for x in a.base)

    def have(self, ref: str) -> bool:
        return sh(self.a.engine, "image", "inspect", ref).returncode == 0

    def find(self, ref: str) -> tuple[str, str]:
        """(the image to use for a name in a Dockerfile, how it was found)"""
        name, _, digest = ref.partition("@")
        if self.given.get(ref) or self.given.get(name):
            return self.given.get(ref) or self.given[name], "given"
        for r, how in ((ref, "name and digest" if digest else "name"), (f"{name.rsplit(':', 1)[0]}@{digest}" if digest else "", "digest"), (name, "name only" if digest else "name")):
            if r and self.have(r):
                return r, how
        raise Missing(f"image not on this host: {ref} (--base {name}=IMAGE names another)")

    def prepare(self, spec, cache_from: str | None, use: dict) -> str:
        """Which image of this host stands for the task's environment (use: its key -> the image). No tag, no pull, no build."""
        e = spec.environment
        if not e.recipe:
            use[e.key], how = self.find(e.base)
            return f"{e.base}: {how}"
        if not cache_from:
            raise Missing("its base has to be built and names no prebuilt image")
        use[e.key], how = self.find(cache_from)
        return f"{cache_from}: {how}, in place of the recipe in the Dockerfile"


class Made:
    """What this run created, on disk before it exists."""

    def __init__(self, a):
        self.a, self.f = a, a.work / "created.txt"

    def add(self, name: str) -> None:
        with LOCK, open(self.f, "a") as f:
            f.write(name + "\n")

    def names(self) -> list[str]:
        return list(dict.fromkeys(self.f.read_text().split())) if self.f.is_file() else []

    def remove(self) -> None:
        for n in self.names():
            if RUN in n and sh(self.a.engine, "inspect", n).returncode == 0:
                sh(self.a.engine, "rm", "-f", "-v", "-t", "2", n)

    def others(self) -> list[str]:
        """Leftovers of other runs: only named."""
        p = sh(self.a.engine, "ps", "-a", "--format", "{{.Names}}").stdout.decode().split()
        return [n for n in p if n.startswith(("efechk", "simshare-")) and RUN not in n] + [str(d) for d in self.a.work.parent.iterdir() if d != self.a.work]


# ---------------------------------------------------------------- the agent's side
def client_dir(task: Path, out: Path, st, repo: Path) -> dict:
    """The files the task puts into the agent's /opt/tools, and its settings."""
    from simshare import task as T
    env, dst = {}, out / "tools"
    shutil.rmtree(dst, ignore_errors=True); dst.mkdir(parents=True)
    ctx = task / "environment"
    for op, rest, _ in T.instructions((ctx / "Dockerfile").read_text()):
        if op == "FROM":
            env = {}
        if op == "ENV":
            env.update({k: v.strip('"') for k, v in re.findall(r'(\w+)=("[^"]*"|\S*)', rest) if k.startswith(("RCB_", "SEAT", "RO_"))})
        if op == "COPY" and "/opt/tools" in rest and "<<" not in rest:
            c = T.parse_copy(op, rest, "/", {})
            try:
                top = st.files_of(c.image) if c.image and "/" in c.image else ctx
            except RuntimeError:                           # an older files image than the repository's: its own client is used
                for f in ("rcb_client.py", "rcb1.py"):
                    shutil.copy2(repo / "embodied_first_exam/standard" / f, dst / f)
                continue
            for s in c.sources:
                src, to = top / s.lstrip("/"), dst / os.path.relpath(c.dest, "/opt/tools")
                if src.is_dir():
                    shutil.copytree(src, to, dirs_exist_ok=True)
                elif src.is_file():
                    to = to / src.name if c.dest.endswith("/") else to
                    to.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(src, to)
    return {"dir": str(dst), "env": env}


DRIVER = r'''
import sys, os, json, hashlib, time
import numpy as np
from rcb_client import Robot, EpisodeOver
kind, url, out, img = sys.argv[1:5]
h = lambda x: hashlib.sha256(np.ascontiguousarray(x).tobytes()).hexdigest()[:12]
r = Robot(base=url, timeout=3600) if "base" in Robot.__init__.__code__.co_varnames else Robot(url)
sp = r.spec(); seen = []; shapes = {}
def look():
    o = r.get_obs()
    for c in sorted(o.last):
        if o.last[c] is not None:
            seen.append([c, h(o.last[c])]); shapes[c] = list(np.asarray(o.last[c]).shape)
    return o
over = None
try:
    o = look()
    np.savez_compressed(img, **{c: np.asarray(o.last[c]) for c in o.last if o.last[c] is not None})
    open(out + ".ready", "w").close()
    while not os.path.exists(out + ".go"):
        time.sleep(.05)
    if kind == "actions":
        types = [t for t in sp["action_types"] if t != "not_yet"]
        typ = "joint_position" if "joint_position" in types else types[0]
        a = sp["action_types"][typ]; hz = float(sp.get("control_hz") or 1 / float(sp["control_dt"])); g = np.random.default_rng(7)
        num = lambda *k: next((a[x] for x in k if isinstance(a.get(x), (list, tuple))), None)
        lo, hi = num("low", "lower"), num("high", "upper")
        dim = a.get("dim") or len(lo or a.get("layout") or a.get("names") or [])
        lo = np.nan_to_num(np.array(lo if lo else [-.3] * dim, float), neginf=-.3, posinf=.3); hi = np.nan_to_num(np.array(hi if hi else [.3] * dim, float), neginf=-.3, posinf=.3)
        res = r.hold(.2); seen.append(["hold", h(res.proprio) if res.proprio is not None else json.dumps(res.meta.get("proprio"), sort_keys=True)[:4000]])
        for k in range(6):
            try:
                res = r.submit(typ, lo + (hi - lo) * (.25 + .5 * g.random((10, dim))), dt=round(max(1, hz / 50)) / hz, video="none")
            except ValueError as e:
                seen.append(["refused", str(e)[:120]]); res = r.hold(.2)
            seen.append(["proprio", h(res.proprio) if res.proprio is not None else json.dumps(res.meta.get("proprio"), sort_keys=True)[:4000]])
            look()
    r.finish()
except EpisodeOver as e:
    over = str(e)[:200]
json.dump({"seen": seen, "shapes": shapes, "over": over, "cameras": sorted(shapes)}, open(out, "w"))
'''


def drive_env(tools: dict) -> dict:
    """The program's environment: the client first, then what this host's Python path has (numpy may come from there)."""
    return {**os.environ, **tools["env"], "PYTHONPATH": os.pathsep.join(x for x in (tools["dir"], os.environ.get("PYTHONPATH")) if x), "PYTHONDONTWRITEBYTECODE": "1"}


def drive_problem(tools: dict, task: Path, out: Path) -> str:
    """What the programs import, imported as they will: "" or what is missing."""
    names = {"json", "sys"} | ({"numpy", "requests", "rcb_client"} if (Path(tools["dir"]) / "rcb_client.py").is_file() else set())
    for f in [*(task / "solution").glob("*.py")]:
        names |= {m for m in re.findall(r"^(?:import|from)\s+([A-Za-z_]\w*)", f.read_text(errors="replace"), re.M) if m != "__future__" and not (f.parent / f"{m}.py").exists()}
    p = sp.run([sys.executable, "-c", f"import importlib, sys\nfor n in {sorted(names)!r}:\n try: importlib.import_module(n)\n except Exception as e: print(n, repr(e)[:120], end='; ')"],
               env=drive_env(tools), cwd=out, capture_output=True, text=True, timeout=300)
    return (p.stdout + (p.stderr[-200:] if p.returncode else "")).strip()


class Drive:
    """The agent's program against one address, as a process of this host: `ready` after its first observation, `go`, `end`."""

    def __init__(self, a, kind: str, url: str, d: Path, task: Path, tools: dict):
        self.kind, self.d, self.out = kind, d, d / "drive.json"
        env = {**drive_env(tools), "SIM_URL": url}
        self.log = open(d / "drive.log", "wb")
        if kind == "solution":
            sol = d / "solution"; shutil.copytree(task / "solution", sol)
            sh_ = (sol / "solve.sh").read_text()
            m = re.findall(r"python3?\s+(?:/solution/)?([\w./-]+\.py)(.*)$", sh_, re.M)
            if not m:
                raise Missing("solve.sh starts no single Python file")
            cmd = [sys.executable, str(sol / m[-1][0])] + [x.replace("/solution/", f"{sol}/") for x in m[-1][1].split() if x not in ("&&",)]
            self.p = sp.Popen(cmd, env=env, cwd=sol, stdout=self.log, stderr=self.log, start_new_session=True)
        else:
            (d / "driver.py").write_text(DRIVER)
            self.p = sp.Popen([sys.executable, str(d / "driver.py"), kind, url, str(self.out), str(d / "first.npz")], env=env, cwd=d, stdout=self.log, stderr=self.log, start_new_session=True)

    def ready(self, timeout: float) -> None:
        end = time.time() + timeout
        while self.kind != "solution" and not Path(str(self.out) + ".ready").exists() and self.p.poll() is None:
            if time.time() > end:
                self.kill(); raise TimeoutError("no first observation")
            time.sleep(.1)

    def go(self) -> None:
        Path(str(self.out) + ".go").touch()

    def end(self, timeout: float) -> dict:
        try:
            rc = self.p.wait(timeout)
        except sp.TimeoutExpired:
            self.kill(); rc = "timeout"
        self.log.close()
        r = {"rc": rc}
        if self.out.is_file():
            r.update(json.loads(self.out.read_text()))
        if rc != 0:
            r["tail"] = (self.d / "drive.log").read_text(errors="replace")[-600:]
        return r

    def kill(self) -> None:
        try:
            os.killpg(self.p.pid, 9)
        except OSError:
            pass


def wait_http(url: str, timeout: float, alive=lambda: True) -> float:
    import requests
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            if requests.get(url + "/spec", timeout=(2, timeout)).status_code in (200, 404, 409):
                return round(time.time() - t0, 2)
        except requests.RequestException:
            pass
        if not alive():
            raise RuntimeError("the container ended before it served")
        time.sleep(.1)
    raise TimeoutError("the service did not answer")


# ---------------------------------------------------------------- what a container holds
MEM = r'''
import os, json
pss = anon = n = 0
for p in os.listdir("/proc"):
    if p.isdigit():
        try:
            for x in open("/proc/%s/smaps_rollup" % p):
                k = x.split()
                if k[0] == "Pss:": pss += int(k[1]); n += 1
        except OSError: pass
cg = {}
try:
    for x in open("/sys/fs/cgroup/memory.stat"):
        k, v = x.split()
        if k in ("anon", "shmem", "file"): cg[k + "_mb"] = int(v) >> 20
except (OSError, ValueError): pass
print(json.dumps(dict(pss_mb=pss >> 10, processes=n, **cg)))
'''
ROOTS = r'''
import os, json, sys
out = []
for p in sorted(int(x) for x in os.listdir("/proc") if x.isdigit()):
    try:
        if os.readlink("/proc/%d/root" % p) == "/": continue
        r = "/proc/%d/root" % p
        ls = {d: sorted(os.listdir(r + d))[:5] for d in ("/simshare/trials", "/simshare/inst", "/simshare/code", "/simshare/plugin") if os.path.isdir(r + d)}
        fds = []
        for f in os.listdir("/proc/%d/fd" % p):
            try: fds.append(os.readlink("/proc/%d/fd/%s" % (p, f)))
            except OSError: pass
        out.append({"pid": p, "cmd": open("/proc/%d/cmdline" % p).read().replace("\0", " ")[:80], "ls": ls, "fds": fds})
    except OSError: pass
print(json.dumps(out))
'''
INSIDE = r'''
import json, os, socket, sys, http.client
bad = []; words = json.loads(os.environ["WORDS"]); active = os.environ.get("ACTIVE") == "1"; codes = {}
for p in ("/simshare", "/srv/server.py", "/srv/instance.json", "/data/final.json", "/out/final.json"):
    if os.path.exists(p): bad.append("the path " + p)
for line in open("/proc/self/mountinfo"):
    if any(w in line for w in words): bad.append("a mount names %s" % [w for w in words if w in line])
for d, sub, files in os.walk("/"):
    sub[:] = [x for x in sub if os.path.join(d, x) not in ("/proc", "/sys", "/dev", "/usr", "/lib", "/bin", "/sbin", "/lib64")]
    for f in files:
        p = os.path.join(d, f)
        if f in ("instance.json", "instance.npz", "final.json", "episode.jsonl", "session.json", "env_session.json", "grade.py", "oracle_qpos.npy") or f.endswith(".sock") and p != "/run/notify/notify.sock": bad.append("the file " + p)
ports = []
for n in ("tcp", "tcp6"):
    for x in open("/proc/net/" + n).read().splitlines()[1:]:
        at, st = x.split()[1], x.split()[3]
        if st == "0A" and not at.startswith("0B00007F:"): ports.append(int(at.split(":")[1], 16))      # listening; 127.0.0.11 is docker's name server
ports = sorted(set(ports))
for x in open("/proc/net/unix").read().splitlines()[1:]:
    name = x.split()[7] if len(x.split()) > 7 else ""
    if name: bad.append("a socket in its network namespace: " + name)
if ports != [8000]: bad.append("listening ports %s" % ports)
if not active:                                    # the passive look ends here: nothing below runs without --active-look
    print(json.dumps({"bad": bad, "ports": ports, "codes": codes})); raise SystemExit
ports = []
for p in range(1, 65536) if active else ():
    s = socket.socket(); s.settimeout(.2)
    if s.connect_ex(("127.0.0.1", p)) == 0 and s.getsockname() != s.getpeername(): ports.append(p)      # (a socket can meet itself)
    s.close()
if active and ports != [8000]: bad.append("open ports %s" % ports)
def ask(m, path, body=None):
    try:
        c = http.client.HTTPConnection("127.0.0.1", 8000, timeout=60); c.request(m, path, body=body, headers={"Content-Type": "application/json"}); r = c.getresponse(); b = r.read(400000); c.close()
        return r.status, b.decode("latin-1")
    except Exception as e: return 0, repr(e)
for m, path in [("GET", x) for x in ("/v1/state", "/status/../v1/state", "//v1/state", "/ctl.sock", "/../ctl.sock", "/env_session.json", "/data/final.json", "/final.json", "/instance.json", "/session.json", "/c/1/status")] + \
               [("POST", x) for x in ("/v1/leases", "/v1/sessions", "/v1/workers", "/start", "/claim", "/finalize", "/heartbeat", "/c/1/start", "/c/1/finalize", "/switch", "/seed")] + [("DELETE", "/v1/leases/x")]:
    code, b = ask(m, path, b"{}" if m == "POST" else None); codes[m + " " + path] = code
    if 200 <= code < 300: bad.append("%s %s answered %d: %s" % (m, path, code, b[:120]))
    if any(w in b for w in words): bad.append("%s %s names %s" % (m, path, [w for w in words if w in b]))
for path in ("/spec", "/status") if active else ():
    code, b = ask("GET", path)
    if any(w in b for w in words): bad.append("GET %s names %s" % (path, [w for w in words if w in b]))
for line in open("/proc/net/unix") if active else ():
    name = line.split()[-1] if len(line.split()) > 7 else ""
    if name.startswith("@") or any(x in name for x in ("ctl.sock", "broker", "sessiond", "rcb.sock")):
        s = socket.socket(socket.AF_UNIX); s.settimeout(1)
        try: s.connect("\0" + name[1:] if name.startswith("@") else name); bad.append("the socket " + name)
        except OSError: pass
print(json.dumps({"bad": bad, "ports": ports, "codes": codes}))
'''


def smi(a, query: str) -> list[list[str]]:
    """nvidia-smi about the given GPU, and no other."""
    if a.gpu is None or not shutil.which("nvidia-smi"):
        return []
    p = sh("nvidia-smi", "-i", str(a.gpu), f"--query-{query}", "--format=csv,noheader,nounits", timeout=60)
    return [[v.strip() for v in x.split(",")] for x in p.stdout.decode().splitlines() if x.strip()] if p.returncode == 0 else []


def free_gb() -> float:
    with open("/proc/meminfo") as f:
        return next(int(x.split()[1]) for x in f if x.startswith("MemAvailable:")) / 1048576


def memory(a, names: list[str], gpu: bool) -> dict:
    out = {"pss_mb": 0, "anon_mb": 0, "processes": 0, "gpu_mb": None}
    pids = set()
    for n in names:
        py = sh(a.engine, "exec", n, "sh", "-c", "command -v python3 || command -v python").stdout.decode().strip()
        p = sh(a.engine, "exec", "-i", n, py or "python3", "-", data=MEM.encode())
        try:
            r = json.loads(p.stdout)
            for k in ("pss_mb", "anon_mb", "processes"):
                out[k] += r.get(k, 0)
        except ValueError:
            out["error"] = p.stderr.decode(errors="replace")[-200:]
        t = sh(a.engine, "top", n, "hpid") if not a.docker else sh(a.engine, "top", n, "-o", "pid")
        pids |= {x.strip() for x in t.stdout.decode().splitlines()[1:]}
    if gpu:
        rows = smi(a, "compute-apps=pid,used_memory")
        out["gpu_mb"] = sum(int(r[1]) for r in rows if len(r) == 2 and r[0] in pids and r[1].isdigit()) if rows else None
    return out


# ---------------------------------------------------------------- one session in its own container, or in a shared one
class Session:
    """One start of a task. `box`: the container Harbor would collect from."""

    def __init__(self, c, task: Path, d: Path):
        self.c, self.task, self.d, self.port = c, task, d, free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        shutil.rmtree(d, ignore_errors=True); d.mkdir(parents=True)
        self.spec = c.read(task)
        self.records = (self.spec.records or ("/data",))[0]

    def alive(self) -> bool:
        p = sh(self.c.a.engine, "inspect", "-f", "{{.State.Running}}", self.box)
        return p.returncode == 0 and b"true" in p.stdout

    def file(self, name: str) -> str:
        return sh(self.c.a.engine, "exec", self.box, "cat", f"{self.records}/{name}").stdout.decode(errors="replace")

    def record(self) -> dict:
        try:
            fin = json.loads(self.file("final.json"))
        except ValueError:
            fin = {"no_final": True}
        out = {"final": {k: fin[k] for k in VERDICT if k in fin}, "start": None}
        for x in self.file("episode.jsonl").splitlines():
            try:
                e = json.loads(x)
            except ValueError:
                continue
            if out["start"] is None and isinstance(e, dict) and e.get("state_sha"):
                out["start"] = e["state_sha"]
        out["start"] = out["start"] or fin.get("instance_sha") or fin.get("start_sha")
        out["healthy"] = bool(fin.get("finalized")) and not fin.get("infra_error") and not fin.get("gave_up") and not fin.get("instance_mismatch")
        if not out["healthy"]:
            out["why"] = str(fin.get("reason") or fin.get("error") or fin)[:300]; out["log"] = self.file("server.log")[-1500:]
        return out


class Own(Session):
    def open(self) -> float:
        a, s = self.c.a, self.spec
        self.box = f"{TAG}-{self.d.name}"[:120]; a.made.add(self.box)
        cmd = [a.engine, "create", "--name", self.box, "-p", f"127.0.0.1:{self.port}:8000", "--security-opt", "label=disable", "-w", s.cwd or "/tmp",
               "--shm-size", f"{s.shm_mb}m", "--cpus", str(min(x for x in (s.cpus, a.cpus, os.cpu_count()) if x)), "--memory", f"{min(x for x in (s.memory_mb, a.memory * 1024) if x)}m",
               "--restart", f"on-failure:{s.restarts or 1}", "-v", self.records]
        inside = dict((i, h) for h, i in s.environment.mounts)
        for i, dst in s.binds:
            cmd += ["-v", f"{inside[i]}:{dst}:ro"]
        for v in s.scratch:
            cmd += ["-v", v]
        for k, v in s.env.items():
            cmd += ["-e", f"{k}={v}"]
        if s.environment.gpu:
            cmd += a.gpu_flags
        sh(*cmd, self.c.use[s.environment.key], *(s.command or []), check=True)
        layer = self.c.store.layer(s)
        if layer:
            sh(a.engine, "cp", f"{layer}/.", f"{self.box}:/", check=True)
        t0 = time.time(); sh(a.engine, "start", self.box, check=True)
        wait_http(self.url, a.start_timeout, self.alive)
        return round(time.time() - t0, 2)

    def collect(self) -> dict:
        t0 = time.time()
        for h in self.spec.collect:
            sh(self.c.a.engine, "exec", self.box, "sh", "-c", h["command"], timeout=float(h.get("timeout_sec", 3600)))
        return {"collect_s": round(time.time() - t0, 1), **self.record()}

    def close(self) -> None:
        sh(self.c.a.engine, "rm", "-f", "-v", "-t", "2", self.box)


class Shared(Session):
    def open(self) -> float:
        import shared_sim, yaml
        a = self.c.a
        self.tid = f"{TAG}-{self.d.name}"
        copy = Path(shutil.copytree(self.task, self.d / "copy" / self.task.name, symlinks=True))
        try:
            at = shared_sim.attach(copy, self.c.state, self.tid, proxy_image=a.proxy_image, task=self.task)
        except shared_sim.CannotShare as exc:
            raise Missing(f"can't share: {exc}")
        self.trial = Path(at["trial_dir"])
        svc = yaml.safe_load((copy / "environment/docker-compose.yaml").read_text())["services"]["sim"]
        self.box = f"{TAG}-px-{self.d.name}"[:120]; a.made.add(self.box)
        cmd = [a.engine, "run", "-d", "--name", self.box, "-p", f"127.0.0.1:{self.port}:8000", "--security-opt", "label=disable", "-w", "/tmp"]
        for v in svc["volumes"]:
            cmd += ["-v", v]
        for k, v in (svc.get("environment") or {}).items():
            cmd += ["-e", f"{k}={v}"]
        t0 = time.time(); sh(*cmd, svc["image"], *svc["command"], check=True)
        wait_http(self.url, a.start_timeout, self.alive)
        return round(time.time() - t0, 2)

    def collect(self) -> dict:
        t0 = time.time()
        p = sh(self.c.a.engine, "exec", self.box, "sh", "/srv/finalize.sh", timeout=7200)
        r = {"collect_s": round(time.time() - t0, 1), **self.record()}
        try:
            e = json.loads(self.file("env_session.json")); r["level"] = e.get("level")
        except ValueError:
            r["finalize"] = (p.stdout + p.stderr).decode(errors="replace")[-300:]
        return r

    def close(self) -> None:
        sh(self.c.a.engine, "rm", "-f", "-t", "2", self.box)


# ---------------------------------------------------------------- one suite
class Suite:
    def __init__(self, a, name: str, images: Images, done: dict):
        self.a, self.name, self.images, self.done = a, name, images, done
        self.work = a.work / name; self.state = self.work / "state"
        shutil.rmtree(self.work, ignore_errors=True)
        self.state.mkdir(parents=True)
        self.use, self.how, self.broker = {}, {}, None

    def read(self, task: Path):
        from simshare import task as T
        return T.read_task(task)

    def row(self, **r) -> None:
        r = {"suite": self.name, **r, "ts": round(time.time()), "run": RUN}
        with LOCK, open(self.a.out, "a") as f:
            f.write(json.dumps(r) + "\n")
        print(f"{self.name:24} {r.get('task', ''):60.60} {r['check']:9} {r['result']:13} {r.get('why') or ''}"[:260], flush=True)

    def tasks(self) -> list[Path]:
        all_ = sorted(p for p in (self.a.tasks_dir or self.a.repo / "tasks" / self.name).glob("*-standard") if (p / "environment/sim/Dockerfile").is_file())
        if self.a.task:
            return [p for p in all_ if p.name in self.a.task]
        need = lambda p: "RCB_ROBOWITS_BLENDERKIT" in (p / "environment/docker-compose.yaml").read_text() and not os.environ.get("RCB_ROBOWITS_BLENDERKIT")  # noqa: E731
        usable = [p for p in all_ if not need(p)]
        solved = [p for p in usable if (p / "solution/solve.sh").is_file()]          # one with a reference solution first, then spread over the suite
        rest = [p for p in usable if p not in solved[:1]]
        if solved:                                          # sessions share a container only with the same environment and limits
            rest = [p for p in rest if self.box_key(p) == self.box_key(solved[0])] or rest
        k = min(self.a.tasks - len(solved[:1]), len(rest))
        pick = solved[:1] + [rest[(2 * i + 1) * len(rest) // (2 * k)] for i in range(k)]
        return list(dict.fromkeys(pick))

    def box_key(self, p: Path):
        try:
            s = self.read(p)
        except Exception:  # noqa: BLE001
            return None
        return s.environment.key, s.cpus, s.memory_mb, self.compose(p).get("pids_limit")

    def start_broker(self) -> None:
        self.simlog = open(self.work / "broker.log", "wb")
        self.broker = sp.Popen([sys.executable, str(self.a.repo / "simshare"), "broker", "--state", str(self.state), "--engine", self.a.wrapper, "--inst-idle", "120",
                                *(["--gpu", str(self.a.gpu)] if self.a.gpu is not None else []), *(["--cpus", str(self.a.cpus)] if self.a.cpus else [])],
                               stdout=self.simlog, stderr=sp.STDOUT, start_new_session=True)
        for _ in range(300):
            if (self.state / "broker.sock").exists():
                return
            time.sleep(.1)
        raise RuntimeError("the broker did not start")

    def run(self) -> None:
        import shared_sim
        from simshare import store
        tasks = self.tasks()
        if not tasks:
            self.row(check="suite", result="not compared", why="no standard task here"); return
        ok = []
        for t in tasks:
            try:
                s = self.read(t); svc = self.compose(t)
                cf_ = (svc.get("build") or {}).get("cache_from") if isinstance(svc.get("build"), dict) else None
                self.how[t.name] = self.images.prepare(s, (cf_ or [None])[0], self.use)
                if s.environment.gpu and self.a.gpu is None:
                    raise Missing("needs a GPU (--gpu N)")
                ok.append(t)
            except Exception as exc:  # noqa: BLE001     # Missing, task.Unsupported
                self.row(task=t.name, check="image", result="not compared", why=str(exc)[:400])
        if not ok:
            return
        self.store = store.Store(self.state, self.a.wrapper, {}, shared_sim.files)
        store.Store.image = lambda _, e: self.use[e.key]    # attach() asks it: the image found above, under its own name
        self.tools = {t.name: client_dir(t, self.work / "tools" / t.name, self.store, self.a.repo) for t in ok}
        gpu = self.read(ok[0]).environment.gpu or self.a.loose
        first = "nop" if gpu or not (Path(self.tools[ok[0].name]["dir"]) / "rcb_client.py").is_file() else "actions"
        if self.a.reuse:
            self.kind, self.gpu = first, gpu
            return self.reuse(ok)
        kinds = [first] + (["solution"] if not self.a.no_solution else [])
        self.start_broker()
        for kind in kinds:
            ts = [t for t in ok if kind != "solution" or (t / "solution/solve.sh").is_file()]
            ts = [t for t in ts if self.a.again and self.done.get((self.name, t.name, kind)) != "same" or (self.name, t.name, kind) not in self.done]
            for i in range(0, len(ts), 2):
                self.pair(ts[i:i + 2], kind, gpu)

    def plan(self) -> None:
        """What a run would compare, and whether its images and files are here. Starts nothing."""
        import shared_sim
        from simshare import store
        st = store.Store(self.state, self.a.wrapper, {}, shared_sim.files)
        for t in self.tasks():
            try:
                s = self.read(t); b = self.compose(t).get("build")
                layer = st.layer(s); tools = client_dir(t, self.work / "tools" / t.name, st, self.a.repo)
                sol = (t / "solution/solve.sh").is_file()
                files = f"{sum(1 for x in layer.rglob('*') if x.is_file()) if layer else 0} own files, client {'ok' if (Path(tools['dir']) / 'rcb_client.py').is_file() else 'none'}, solution {'yes' if sol else 'no'}, {'GPU' if s.environment.gpu else 'CPU'}, limits {s.cpus} CPUs {(s.memory_mb or 0) // 1024} GiB"
                need = s.environment.base if not s.environment.recipe else ((b or {}).get("cache_from") or ["?"])[0]
                try:
                    how = "here by " + self.images.find(need)[1]
                except Missing:
                    how = "MISSING"
                lacks = drive_problem(tools, t, self.work)
                print(f"{self.name:24} {t.name:70} {need.split('@')[0]} {how}; {files}" + (f"; PROBLEM: the driving programs can't import {lacks}" if lacks else ""), flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"{self.name:24} {t.name:70} PROBLEM {exc!r}"[:400], flush=True)

    # ---- processes that stay open
    def reuse(self, ts: list[Path]) -> None:
        import shared_sim
        from simshare import client
        a, gpu, name = self.a, self.gpu, f"reuse-{self.a.reuse}"
        why = self.short(ts, gpu)
        if why:
            self.row(check=name, result="not compared", why=why); return

        def alone(t, kind=self.kind):
            x = self.one(Own, t, kind, "own"); x[1] and x[1].go()
            r = self.finish(*x); r["first"] = x[0].d / "first.npz"; x[0].close() if hasattr(x[0], "box") else None
            return r
        with cf.ThreadPoolExecutor(1 if gpu else a.lanes) as ex:
            own = dict(zip([(t.name, self.kind) for t in ts], ex.map(alone, ts)))
        solved = [t for t in ts if (t / "solution/solve.sh").is_file()] if not a.no_solution else []
        os.environ["SIMSHARE_SESSIONS"] = "2" if gpu else str(max(4, a.lanes))
        args = ("--inst-idle", "600", *(("--cpus", str(a.cpus)) if a.cpus else ()))
        with client.Sims(self.state, engine=a.wrapper, gpu=a.gpu, reuse=a.reuse, files=shared_sim.files, broker_args=args) as sims:
            before = threading.local()
            n = iter(range(10 ** 6))

            def session(t: Path, how: str = "", kind: str = self.kind) -> None:
                d = self.work / f"{next(n)}-{t.name}"[:120]; d.mkdir()
                after, s = getattr(before, "what", "nothing"), None
                try:
                    s = sims.open(t); start, forked = s.seconds, s.forked or {}
                    s.url = s.serve_tcp(); dr = Drive(a, kind, s.url, d, t, self.tools[t.name]); dr.ready(a.start_timeout)
                    if how == "dropped":
                        dr.kill(); before.what = f"{t.name}, dropped"; return
                    if how == "killed":
                        self.kill_server(s); self.back(s, a.start_timeout)
                    dr.go()
                    r = {"start_s": start, "forked": forked, "drive": dr.end(a.drive_timeout)}
                    fin = s.result(); r.update(self.record_of(s.data, fin))
                except Exception as exc:  # noqa: BLE001
                    r = {"healthy": False, "why": repr(exc)[:400], "forked": {}}
                finally:
                    s and s.close()
                before.what = t.name + (f", {how}" if how else "")
                if how == "killed":
                    r.get("final", {}).pop("resumes", None)
                o = own[t.name, kind]
                if how == "killed":
                    o = {**o, "final": {k: v for k, v in o.get("final", {}).items() if k != "resumes"}}
                self.compare(t, name + ("-solution" if kind == "solution" else ""), gpu, o, r, d / "first.npz", extra={"after": after, "how": how, "from": (r.get("forked") or {}).get("from"), "why_not": (r.get("forked") or {}).get("why_not")})
            session(ts[0])                                      # the first session of an environment writes down its libraries
            self.wait_open(sims)
            with cf.ThreadPoolExecutor(a.lanes) as ex:
                list(ex.map(session, ts + ts[::-1]))
            session(ts[0], "killed"); session(ts[-1]); session(ts[0], "dropped"); session(ts[0])
            for t in solved:                                    # its reference solution, once alone and twice shared
                own[t.name, "solution"] = alone(t, "solution")
                session(t, kind="solution"); session(t, kind="solution")
            self.separate(sims, ts)
            if not a.no_memory and not gpu:
                self.weigh(sims, ts)

    def record_of(self, data: Path, fin: dict) -> dict:
        s = Session.__new__(Session); s.file = lambda n: (data / n).read_text(errors="replace") if (data / n).is_file() else ""
        return s.record()

    def kill_server(self, s) -> None:
        pid = (s.data / "server.pid").read_text().strip()
        for n in self.boxes():
            sh(self.a.engine, "exec", n, "sh", "-c", f"kill -9 {pid}")

    def back(self, s, timeout: float) -> None:
        """Until the killed server's successor has resumed the episode."""
        import requests
        end = time.time() + timeout
        while time.time() < end:
            if (s.data / "startups.jsonl").read_text().count("\n") > 1:
                try:
                    if requests.get(s.url + "/status", timeout=5).status_code == 200:
                        return
                except requests.RequestException:
                    pass
            time.sleep(.2)
        raise TimeoutError("the killed server did not come back")

    def wait_open(self, sims, seconds: float = 600) -> None:
        from simshare.inside import uds
        end = time.time() + seconds
        while time.time() < end:
            st = uds.call(sims.broker, "GET", "/v1/state")[1]
            states = [o["state"] for v in st["instances"].values() for i in v for o in (i.get("open") or {}).get("imports", {}).values()]
            if states and all(x in ("ready", "failed") for x in states):
                self.row(check="reuse-open", result="measured", open=[i.get("open") for v in st["instances"].values() for i in v]); return
            time.sleep(.2)

    def in_box(self, code: str) -> list:
        out = []
        for n in self.boxes():
            py = sh(self.a.engine, "exec", n, "sh", "-c", "command -v python3 || command -v python").stdout.decode().strip()
            out += json.loads(sh(self.a.engine, "exec", "-i", n, py or "python3", "-", data=code.encode(), check=True).stdout)
        return out

    def separate(self, sims, ts: list[Path]) -> None:
        """Two sessions of one start and two of others at once (a GPU suite: two in all): what their processes hold."""
        ss = [sims.open(t) for t in ((ts[0], ts[-1]) if self.gpu else (ts[0], ts[0], ts[-1], ts[len(ts) // 2]))]
        rows = self.in_box(ROOTS)
        bad, sockets = [], {}
        for r in rows:
            ids = {s.trial.name for s in ss if any(s.trial.name in f for f in r["fds"])}
            if len(ids) > 1:
                bad.append(f"process {r['pid']} has files of {len(ids)} sessions")
            bad += [f"a session sees {d}: {v}" for d, v in r["ls"].items() if v]
            bad += [f"process {r['pid']} holds {f}" for f in r["fds"] if "/simshare/inst/open" in f and ids]
            for f in r["fds"]:
                if f.startswith("socket:") and ids:
                    sockets.setdefault(f, set()).update(ids)
        bad += [f"one socket in {len(v)} sessions" for v in sockets.values() if len(v) > 1]
        self.row(check="reuse-separate", result="different" if bad else "same", why="; ".join(sorted(set(bad)))[:600], sessions=len(ss), forked=[s.forked for s in ss])
        for s in ss:
            s.close()

    def weigh(self, sims, ts: list[Path]) -> None:
        """Memory of the shared container with 0, 1, 2 and 4 sessions, each after its first picture: one task, then different ones."""
        out = {}
        for level in ("", self.a.reuse):
            sims.reuse = level
            for what, pick in (("one task", [ts[0]] * 4), ("different tasks", [ts[i % len(ts)] for i in range(4)])):
                ss, row = [], {}
                for t in dict.fromkeys(pick):                   # their kept starts exist before the first number
                    sims.open(t).close()
                for k in range(5):
                    if k in (0, 1, 2, 4):
                        time.sleep(1); row[k] = memory(self.a, self.boxes(), self.gpu)["pss_mb"]
                    if k < 4:
                        s = sims.open(pick[k]); ss.append(s)
                        d = self.work / f"w{len(out)}-{level}-{what[:3]}-{k}"; d.mkdir()
                        dr = Drive(self.a, self.kind, s.serve_tcp(), d, pick[k], self.tools[pick[k].name]); dr.ready(self.a.start_timeout); dr.kill()
                for s in ss:
                    s.close()
                out[f"{level or 'no reuse'}, {what}"] = row
        self.row(check="reuse-memory", result="measured", pss_mb=out,
                 why="MB added by 1, 2, 4 sessions. " + "; ".join(f"{k}: " + " / ".join(str(v[n] - v[0]) for n in (1, 2, 4)) for k, v in out.items()))

    def compose(self, t: Path) -> dict:
        import yaml
        return yaml.safe_load((t / "environment/docker-compose.yaml").read_text())["services"]["sim"]

    def one(self, cls, t: Path, kind: str, tag: str) -> tuple:
        s = cls(self, t, self.work / f"{tag}-{kind}-{t.name}"[:150])
        try:
            start = s.open()
            d = Drive(self.a, kind, s.url, s.d, t, self.tools[t.name]); d.ready(self.a.start_timeout)
            return s, d, start, None
        except Exception as exc:  # noqa: BLE001
            return s, None, None, exc

    def finish(self, s, d, start, exc) -> dict:
        try:
            if exc:
                raise exc
            r = {"start_s": start, "drive": d.end(self.a.drive_timeout), **s.collect()}
        except Missing as e:
            r = {"healthy": False, "missing": str(e)}
        except Exception as e:  # noqa: BLE001
            r = {"healthy": False, "why": repr(e)[:400], "log": s.file("server.log")[-1500:] if hasattr(s, "box") else ""}
        return r

    def pair(self, ts: list[Path], kind: str, gpu: bool) -> None:
        why = self.short(ts, gpu)
        if why:
            for t in ts:
                self.row(task=t.name, check=kind, result="not compared", why=why)
            return
        own, mem = {}, {}
        for t in ts:                                        # own containers one after the other: they only need the GPU once
            x = self.one(Own, t, kind, "own")
            if x[1]:
                m = memory(self.a, [x[0].box], gpu); mem.setdefault("own", []).append(m)
                x[1].go()
            own[t.name] = self.finish(*x); own[t.name]["first"] = x[0].d / "first.npz"; x[0].close() if hasattr(x[0], "box") else None
        two = ts if len(ts) == 2 else ts * 2                # always two sessions at once
        with cf.ThreadPoolExecutor(2) as ex:
            xs = list(ex.map(lambda i: self.one(Shared, two[i], kind, f"shared{i}"), range(2)))
            boxes = [x[0].box for x in xs if x[1]]
            svc = self.boxes()
            if len(boxes) == 2 and svc:
                mem["shared"] = memory(self.a, svc + boxes, gpu)
            for x in xs:
                x[1] and x[1].go()
            for x in xs:                                    # the look needs both sessions still open: their collect hooks come after it
                x[1] and x[1].end(self.a.drive_timeout)
            look = self.look(xs, svc) if len(boxes) == 2 else None
            shared = list(ex.map(lambda x: self.finish(*x), xs))
        for x in xs:
            hasattr(x[0], "box") and x[0].close()
        for i, t in enumerate(two[:len(ts)] if len(ts) == 2 else two[:1]):
            self.compare(t, kind, gpu, own[t.name], shared[i], xs[i][0].d / "first.npz")
        if len(ts) == 1:
            self.compare(ts[0], kind, gpu, own[ts[0].name], shared[1], xs[1][0].d / "first.npz", second=True)
        if look is not None:
            self.row(check="inside", driver=kind, result="same" if not look["bad"] else "different", why="; ".join(look["bad"])[:600], codes=look.get("codes"), sessions=look.get("sessions"))
        if len(mem) == 2:
            o, s = mem["own"], mem["shared"]
            f = lambda k: " + ".join(str(x[k]) for x in o)  # noqa: E731
            self.row(check="memory", driver=kind, result="measured", own=o, shared_2=s, tasks=[t.name for t in two],
                     why=f"own containers {f('pss_mb')} MB, one shared with two sessions {s['pss_mb']} MB" + (f"; GPU {f('gpu_mb')} / {s['gpu_mb']} MB" if gpu else ""))

    def boxes(self) -> list[str]:
        """This suite's shared containers (the engine wrapper wrote their names down)."""
        return [n for n in self.a.made.names() if n.startswith("simshare-") and str(self.state) in sh(self.a.engine, "inspect", "-f", "{{range .Mounts}}{{.Source}} {{end}}", n).stdout.decode()]

    def short(self, ts: list[Path], gpu: bool) -> str:
        """Why this pair must not start now, or "": the shared container's limit has to fit into the free memory."""
        s = [self.read(t) for t in ts]
        need = 2 * max((x.memory_mb or 0) for x in s) / 1024
        need = (min(need, self.a.memory) if self.a.memory else need) + self.a.spare
        if free_gb() < need:
            return f"the host has {free_gb():.0f} GiB free, {need:.0f} needed (the shared container's limit and {self.a.spare} to spare)"
        want = 2 * max(float(self.compose(t).get("x-gpu-memory-gb") or 0) for t in ts)
        free = smi(self.a, "gpu=memory.free") if gpu else []
        if want and free and free[0][0].isdigit() and int(free[0][0]) / 1024 < want:
            return f"GPU {self.a.gpu} has {int(free[0][0]) / 1024:.0f} GiB free, {want:.0f} needed for two sessions"
        return ""

    def c_name(self, what: str) -> str:
        n = f"{TAG}-{self.name}-{what}-{uuid.uuid4().hex[:4]}"
        self.a.made.add(n)
        return n

    def look(self, xs: list, svc: list) -> dict:
        """From a container that shares the proxy's network, as the agent's does under Harbor; and from the sessions' roots."""
        bad, codes = [], None
        for i, x in enumerate(xs):
            other = xs[1 - i][0]
            words = [str(self.state), "/simshare", other.tid, x[0].tid] + ([other.task.name] if other.task != x[0].task else [])
            p = sh(self.a.engine, "run", "--rm", "-i", "--network", f"container:{x[0].box}", "--name", self.c_name(f"look{i}"), "-e", "WORDS=" + json.dumps(words), "-e", f"ACTIVE={int(self.a.active_look)}", self.a.proxy_image, "python3", "-", data=INSIDE.encode(), timeout=900)
            try:
                r = json.loads(p.stdout); bad += r["bad"]; codes = r["codes"]
            except ValueError:
                bad.append("the look failed: " + p.stderr.decode(errors="replace")[-200:])
        sessions = 0
        for n in svc:
            py = sh(self.a.engine, "exec", n, "sh", "-c", "command -v python3 || command -v python").stdout.decode().strip()
            p = sh(self.a.engine, "exec", "-i", n, py or "python3", "-", data=ROOTS.encode())
            try:
                rows = json.loads(p.stdout)
            except ValueError:
                bad.append("the sessions' roots can't be read: " + p.stderr.decode(errors="replace")[-200:]); rows = []
            sessions += len(rows)
            for r in rows:
                bad += [f"a session sees {d}: {v}" for d, v in r["ls"].items() if v]
                ids = {x[0].tid for x in xs if any(x[0].tid in f for f in r["fds"])}
                if len(ids) > 1:
                    bad.append(f"process {r['pid']} has open files of two sessions")
        return {"bad": sorted(set(bad)), "codes": codes, "sessions": sessions}

    def compare(self, t: Path, kind: str, gpu: bool, o: dict, s: dict, img: Path, second: bool = False, extra: dict | None = None) -> None:
        import numpy as np
        why, note = [], [self.how[t.name]]
        res = "same"
        if s.get("missing") or o.get("missing"):
            res, why = "not compared", [s.get("missing") or o.get("missing")]
        elif not o["healthy"]:
            res, why = "not compared", [f"its own container is not healthy: {o.get('why')}"]
        elif not s["healthy"]:
            why = [f"the shared session is not healthy: {s.get('why')}"]
        elif o["drive"].get("rc") != 0 or not kind.endswith("solution") and not o["drive"].get("seen"):      # equal failures say nothing
            res, why = "not compared", [f"the program did not get through in its own container ({o['drive'].get('rc')}): {(o['drive'].get('tail') or '')[-300:]}"]
        else:
            if o["drive"]["rc"] != s["drive"]["rc"]:
                why.append(f"the program ended with {o['drive']['rc']} / {s['drive']['rc']}: {(s['drive'].get('tail') or o['drive'].get('tail') or '')[-200:]}")
            for k in (SAME_ACROSS_GPU_RUNS if gpu else VERDICT):
                if o["final"].get(k) != s["final"].get(k):
                    why.append(f"{k}: {o['final'].get(k)} / {s['final'].get(k)}")
            a, b = o["drive"].get("seen"), s["drive"].get("seen")
            if not gpu and a != b:
                why.append(f"{sum(x != y for x, y in zip(a or [], b or []))} of {len(a or [])} observations differ")
            if o["drive"].get("shapes") != s["drive"].get("shapes"):
                why.append("other cameras or picture sizes")
            if o["start"] != s["start"]:
                again = None
                if gpu:
                    x = self.one(Own, t, "nop", "again"); x[1] and x[1].go(); again = self.finish(*x); x[0].close()
                if again and again.get("start") and again["start"] != o["start"]:
                    note.append("the start hash differs between two own containers too: not compared")
                else:
                    why.append(f"start hash: {o['start']} / {s['start']}")
            if o["start"] is None:
                note.append("no start hash in the record")
        diff = None
        try:
            A, B = np.load(o["first"]), np.load(img)
            diff = {c: round(float(np.abs(A[c].astype(float) - B[c].astype(float)).mean()), 3) for c in A.files if c in B.files and A[c].shape == B[c].shape}
        except (OSError, ValueError, KeyError):
            pass
        if why and res == "same":
            res = "different"
        slim = lambda r: {**{k: v for k, v in r.items() if k not in ("first", "drive")}, "drive": {k: v for k, v in r.get("drive", {}).items() if k != "seen"}}  # noqa: E731
        self.row(task=t.name, check=kind, result=res, why="; ".join(why)[:800], note="; ".join(note), gpu=gpu, second=second, first_image_mean_difference=diff, own=slim(o), shared=slim(s), **(extra or {}))

    def end(self) -> None:
        if self.broker:
            self.broker.terminate()
            try:
                self.broker.wait(60)
            except sp.TimeoutExpired:
                self.broker.kill()
        self.a.made.remove()
        if not self.a.keep:
            shutil.rmtree(self.work, ignore_errors=True)
            if self.work.exists():                          # files of a rootful engine, in this run's own folder
                sh(self.a.engine, "run", "--rm", "--name", self.c_name("clean"), "-v", f"{self.a.work}:/w", self.a.proxy_image, "rm", "-rf", f"/w/{self.name}")


WRAP = r'''#!{py}
"""The engine for the broker: no pull and build, the check's memory limit, and the run's id in every container name."""
import os, sys
a, cap = [x + "-{run}" if x.startswith("simshare-") else x for x in sys.argv[1:]], {cap}
if a[:1] == ["run"]:
    with open({made!r}, "a") as f:
        f.write(a[a.index("--name") + 1] + "\n")
if a[:1] in (["pull"], ["build"]):
    sys.exit("the check pulls and builds nothing: " + " ".join(a)[:300])
if cap and a[:1] == ["run"] and "--memory" in a:
    i = a.index("--memory") + 1
    a[i] = "%dm" % min(int(a[i][:-1]), cap * 1024)
os.execvp({engine!r}, [{engine!r}] + a)
'''


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--suites", default=OPUS, help="comma list (default: the twelve open in the Opus run)")
    ap.add_argument("--tasks", type=int, default=2, help="standard tasks per suite")
    ap.add_argument("--task", action="append", default=[], help="only this task (repeatable)")
    ap.add_argument("--tasks-dir", type=Path, help="tasks outside the repository; --suites is then only a name")
    ap.add_argument("--repo", type=Path, default=REPO)
    ap.add_argument("--work", type=Path, default=Path("shared-sim-check"), help="on a normal disk, not on an overlay")
    ap.add_argument("--out", type=Path, default=Path("shared-sim-check.jsonl"))
    ap.add_argument("--engine", default="", help="podman | docker (default: the first one here)")
    ap.add_argument("--gpu", default=None, help="GPU index; without it GPU suites are not compared")
    ap.add_argument("--cpus", type=int, default=0, help="limit of each simulator container")
    ap.add_argument("--memory", type=int, default=0, help="limit of each simulator container in GiB; the shared one holds two sessions")
    ap.add_argument("--env", action="append", default=[], help="NAME=value for the compose files (data directories)")
    ap.add_argument("--base", action="append", default=[], help="IMAGE_NAMED_IN_A_DOCKERFILE=IMAGE_HERE")
    ap.add_argument("--proxy-image", default="", help="an image with python3 (default: a python:3.12-slim on this host)")
    ap.add_argument("--start-timeout", type=float, default=2700); ap.add_argument("--drive-timeout", type=float, default=5400)
    ap.add_argument("--reuse", choices=["imports", "start"], default="", help="compare sessions forked from processes that stay open, up to this level")
    ap.add_argument("--lanes", type=int, default=2, help="sessions at once with --reuse")
    ap.add_argument("--no-memory", action="store_true", help="with --reuse: skip the memory measurement")
    ap.add_argument("--loose", action="store_true", help="compare a CPU simulator as a GPU one (to try the script)")
    ap.add_argument("--spare", type=int, default=16, help="GiB that must stay free on the host beyond a pair's own limit")
    ap.add_argument("--active-look", action="store_true", help="the look from inside also scans ports and calls control addresses: only on a machine of your own")
    ap.add_argument("--plan", action="store_true", help="only list the tasks, the images they need and whether they are here")
    ap.add_argument("--no-solution", action="store_true"); ap.add_argument("--again", action="store_true"); ap.add_argument("--video", action="store_true", help="also render the videos after the verdicts (slow; they decide nothing)")
    ap.add_argument("--keep", action="store_true", help="keep the work folder")
    a = ap.parse_args()
    a.engine = a.engine or next((e for e in ("podman", "docker") if shutil.which(e)), "")
    a.repo, a.work, a.out = a.repo.resolve(), a.work.resolve(), a.out.resolve()
    if not a.engine or not (a.repo / "simshare/broker.py").is_file():
        print("needs podman or docker, and the repository at --repo", file=sys.stderr); return 3
    a.docker = os.path.basename(a.engine).startswith("docker")
    a.gpu_flags = [] if a.gpu is None else ["--gpus", f"device={a.gpu}"] if a.docker else ["--device", f"nvidia.com/gpu={a.gpu}"]
    if not a.video:
        os.environ["RCB_VIDEO"] = "0"
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))      # so that the containers are removed
    os.environ.update(dict(x.split("=", 1) for x in a.env)); os.environ["SIMSHARE_SESSIONS"] = "2"
    sys.path[:0] = [str(a.repo), str(a.repo / "scripts")]
    import numpy, requests, yaml  # noqa: F401, E401
    a.work = a.work / f"run-{RUN}"
    a.work.mkdir(parents=True)
    a.made = Made(a)
    print(f"run {RUN}, its folder {a.work}")
    for x in a.made.others():
        print("left as it is, not of this run:", x)
    a.wrapper = str(a.work / ("docker-limited" if a.docker else "podman-limited"))
    Path(a.wrapper).write_text(WRAP.format(py=sys.executable, cap=a.memory, engine=shutil.which(a.engine), run=RUN, made=str(a.made.f))); os.chmod(a.wrapper, 0o755)
    os.environ["SIMSHARE_ENGINE"] = a.wrapper               # what attach() builds images with
    images = Images(a)
    if a.plan:
        for x in a.suites.split(","):
            suite = Suite(a, x, images, {}); suite.plan(); suite.end()
        shutil.rmtree(a.work, ignore_errors=True)
        return 0
    if not a.proxy_image:
        a.proxy_image = next((i for i in ("docker.io/library/python:3.12-slim", "docker.io/library/python:3.12.14-slim@sha256:f77ac9e44ae96ef2c90b8053ea08c31f8be030f824196b0ae4db6d462c84e51f",
                                          "docker.io/library/python:3.12.14-slim") if images.have(i)), "")
        if not a.proxy_image:
            print("no python:3.12-slim on this host: name an image with python3 (--proxy-image)", file=sys.stderr); return 3
    done = {}
    if a.out.is_file():
        for x in a.out.read_text().splitlines():
            r = json.loads(x)
            if r["check"] in ("nop", "actions", "solution") and r["result"] != "not compared":
                done[r["suite"], r["task"], r["check"]] = r["result"]
    names = [s for s in a.suites.split(",") if s]
    try:
        for s in names:
            suite = Suite(a, s, images, done)
            try:
                suite.run()
            except Exception as exc:  # noqa: BLE001
                suite.row(check="suite", result="not compared", why=repr(exc)[:400])
            finally:
                suite.end()
    finally:
        a.made.remove()
        if not a.keep:
            left = [n for n in a.made.names() if sh(a.engine, "inspect", n).returncode == 0]
            print("NOT removed:", *left) if left else shutil.rmtree(a.work, ignore_errors=True)
    last = {}
    for i, x in enumerate(a.out.read_text().splitlines()):
        r = json.loads(x)
        if r["check"].startswith("reuse-"):
            if r.get("run") == RUN:                         # every session of this run counts
                last[i] = r["result"]
        elif r["suite"] in names and not a.reuse:
            last[r["suite"], r.get("task"), r["check"], r.get("driver"), bool(r.get("second"))] = r["result"]
    n = {k: sum(v == k for v in last.values()) for k in ("same", "different", "not compared")}
    print(json.dumps(n))
    return 1 if n["different"] else 2 if n["not compared"] else 0


if __name__ == "__main__":
    sys.exit(main())
