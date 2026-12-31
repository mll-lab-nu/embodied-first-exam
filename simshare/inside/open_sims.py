"""sessiond's side of the simulator processes that stay open (warm.py): which one a session is forked from.

ways(b) names them in order of preference; an empty list means a new process, as without reuse. `why` says why not more.

- `imports`: one open process per environment (the variables of a session that are not RCB_*, and the Python that runs it).
  The first session of an environment runs with a Recorder; when it serves, the open process is started with that list.
- `start`: one per start_key (attach.py: the task's files, environment and command, so also the seed). The first session of a
  key makes it and is then a fork of it, which costs what its own start would have. At most `keep_starts` of them and
  `keep_mb` of private memory; the least used goes first, never one with a running session."""
from __future__ import annotations
import hashlib, itertools, json, os, shutil, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
RUN_SH = {"ca027ba6e723544e80cd53f903730c608a744ef8c8190e5de1bc3b33f11b1261"}     # the start script of the Embodied First Exam's services: it runs the server and keeps its log
PYTHONS = ("python", "python3")


def server_of(command: list, env: dict, root: str = "") -> dict | None:
    """What a start command runs: {python, kind, target, args, unbuffered, first, logged}; None: not known, it gets a new process.
    first: a command to run before (roboarc's stage step). logged: run.sh's record (server.log, .service_rc)."""
    c, first = list(command or []), None
    if len(c) > 5 and c[:2] == ["sh", "-c"] and c[2].rstrip().endswith('&& exec "$@"'):
        first, c = ["sh", "-c", c[2], c[3], "true"], c[4:]
    if len(c) == 2 and c[0] in ("sh", "/bin/sh") and os.path.basename(c[1]) == "run.sh":
        try:
            with open(root + c[1], "rb") as f:
                if hashlib.sha256(f.read()).hexdigest() not in RUN_SH:
                    return None
        except OSError:
            return None
        return {"python": "python", "kind": "file", "target": env.get("RCB_SERVER") or "/srv/server.py", "args": [], "first": first, "logged": True}
    if c and c[0] in PYTHONS:
        rest = c[1:]
        while rest and rest[0] == "-u":
            rest = rest[1:]
        if len(rest) >= 2 and rest[0] == "-m":
            return {"python": c[0], "kind": "module", "target": rest[1], "args": rest[2:], "first": first, "logged": False}
        if rest and rest[0].endswith(".py") and rest[0].startswith("/"):
            return {"python": c[0], "kind": "file", "target": rest[0], "args": rest[1:], "first": first, "logged": False}
    return None


def private_mb(pid: int) -> int:
    """Memory that goes when this process goes."""
    try:
        with open(f"/proc/{pid}/smaps_rollup") as f:
            return sum(int(x.split()[1]) for x in f if x.startswith("Private_")) // 1024
    except (OSError, ValueError, IndexError):
        return 0


def born(pid: int) -> str:
    """When this process began ("" when it is gone or only its exit code is left): with the pid, which process it is."""
    try:
        with open(f"/proc/{pid}/stat") as f:
            x = f.read().rsplit(")", 1)[1].split()
        return "" if x[0] in "ZX" else x[19]
    except (OSError, IndexError):
        return ""


def own_names(layers: list) -> tuple:
    """(paths, top-level module names) a session's own files bring: neither may meet a loaded library's."""
    paths, names = set(), set()
    for top in layers:
        for d, sub, files in os.walk(top):
            rel = "/" + os.path.relpath(d, top) if d != top else ""
            paths.update(f"{rel}/{f}" for f in files)
            if os.path.exists(os.path.join(d, "__init__.py")):
                if not os.path.exists(os.path.join(os.path.dirname(d), "__init__.py")):
                    names.add(os.path.basename(d))
                continue                            # inside a package: not top-level
            names.update(f[:-3] for f in files if f.endswith(".py"))
    return paths, names


class Open:
    """An open process: starting | ready | failed."""

    def __init__(self, key: str):
        self.key, self.state, self.why, self.sock, self.proc = key, "starting", "", "", None
        self.info: dict = {}
        self.users, self.last, self.mb, self.pid, self.born, self.sessions = 0, time.time(), 0, 0, "", 0
        self.lock = threading.Lock()
        self.worker = None                          # a start: the worker that holds its root


class OpenSims:
    def __init__(self, d, inst: str, spec: dict):
        self.d, self.spec = d, spec
        cap = spec.get("capacity", {})
        self.dir = os.path.join(inst, "open"); shutil.rmtree(self.dir, ignore_errors=True); os.makedirs(self.dir, mode=0o700)
        self.keep, self.keep_mb = int(cap.get("keep_starts", 4)), int(cap.get("keep_mb", 4096))
        self.max_imports = int(cap.get("open_processes", 4))
        self.imports: dict[str, Open] = {}
        self.starts: dict[str, Open] = {}
        self.refused: dict[str, str] = {}           # start_key -> why this one gets no kept start
        self.held = 0
        self.n, self.lock = itertools.count(1), threading.RLock()

    # ---- which
    def env_key(self, b: dict, server: dict) -> str:
        base = {k: str(v) for k, v in {**os.environ, **self.spec.get("runtime", {}).get("env", {}), **b.get("env", {})}.items()}
        return hashlib.sha256(json.dumps([server["python"], sorted((k, v) for k, v in base.items() if not k.startswith("RCB_"))]).encode()).hexdigest()[:16]

    def ways(self, b: dict) -> dict:
        """{"ways": [...], "why", "record"}: `ways` for worker.py, `record` for the first session of an environment."""
        level, out = b.get("reuse") or "", {"ways": [], "why": "", "record": None, "server": None, "used": []}
        if self.spec.get("reuse", {}).get("plugin"):            # its worker keeps the simulator and says what the session came from
            return dict(out, why="")
        if level not in ("imports", "start"):
            return dict(out, why="off")
        if self.d.a.ns == "off" or not self.spec.get("runtime", {}).get("private"):
            return dict(out, why="needs namespaces and a root per session")
        layers = b.get("layers", [])
        root = next((x for x in reversed(layers) if os.path.exists(x + (b.get("command") or ["", ""])[-1])), "")
        server = server_of(b.get("command"), b.get("env", {}), root)
        out["env"] = b.get("env", {})
        if server is None:
            return dict(out, why="its start command is not one of the known ones")
        out["server"] = server
        key = self.env_key(b, server)
        with self.lock:
            o = self.imports.get(key)
            if o is not None and o.state == "ready" and o.proc.poll() is not None:
                print(f"[sessiond] open process {key} ended ({o.proc.returncode}): the next session makes a new one", flush=True)
                o = None; self.imports.pop(key)
            if o is None:
                if len(self.imports) >= self.max_imports:
                    return dict(out, why=f"already {self.max_imports} open processes for other environments")
                o = self.imports[key] = Open(key); o.state = "learning"
                out["record"] = os.path.join(self.dir, key + ".jsonl")
        if o.state in ("learning", "starting"):
            out["key"] = key if out["record"] else None
            return dict(out, why="the first session of this environment" if out["record"] else "its open process is not ready yet")
        if o.state == "failed":
            return dict(out, why=o.why)
        paths, names = own_names(layers)
        meet = names & set(o.info["names"]) or paths & set(o.info["files"])
        if meet:
            return dict(out, why=f"its own files have a loaded library's name: {sorted(meet)[0]}")
        way = {"level": "imports", "sock": o.sock}
        with self.lock:
            o.users += 1; o.sessions += 1; o.last = time.time()
        out.update(ways=[way], used=[o])
        if level == "start" and self.keep > 0 and b.get("start_key"):
            s, why = self.start(b, way, server)
            if s:
                out["ways"].insert(0, {"level": "start", "sock": s.sock, "from": s.info}); out["used"].append(s)
            out["why"] = why
        return out

    def done(self, w: dict) -> None:
        with self.lock:
            for x in w.get("used", []):
                x.users -= 1; x.last = time.time()
            w["used"] = []

    def lives(self, w: dict, ok: bool) -> None:
        """The first session of an environment serves (or failed): its list of libraries is known."""
        key = w.pop("key", None)
        if not key:
            return
        if ok:
            threading.Thread(target=self.launch, args=(self.imports[key], w["record"], w["server"], w["env"]), daemon=True).start()
        else:
            with self.lock:
                self.imports.pop(key, None)         # the next one records

    # ---- level imports
    def launch(self, o: Open, record: str, server: dict, env: dict) -> None:
        plan, skip = [], []
        with open(record) as f:
            for x in f:
                if x.endswith("\n"):
                    plan.append(json.loads(x))
        o.state, o.sock = "starting", os.path.join(self.dir, o.key + ".sock")
        base = {k: v for k, v in {**os.environ, **self.spec.get("runtime", {}).get("env", {}), **env}.items() if not k.startswith("RCB_")}
        log = open(os.path.join(self.dir, o.key + ".log"), "ab")
        for _ in range(12):
            pf = os.path.join(self.dir, o.key + ".plan")
            with open(pf, "w") as f:
                json.dump({"imports": plan, "skip": skip}, f)
            try:
                os.unlink(o.sock)
            except OSError:
                pass
            p = subprocess.Popen([server["python"], "-u", os.path.join(HERE, "warm.py"), o.sock, pf], env={k: str(v) for k, v in base.items()},
                                 cwd="/tmp", stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, start_new_session=True)
            self.d.spawned.append(p)
            line = p.stdout.readline()
            try:
                r = json.loads(line)
            except ValueError:
                r = {"failed": f"it ended while loading (see open/{o.key}.log)"}
            if "bad" in r:
                skip.append(r["bad"]); p.wait()
                print(f"[sessiond] open process {o.key}: without {r['bad']} ({r['why']})", flush=True)
                continue
            if "ready" in r:
                for _ in range(500):
                    if os.path.exists(o.sock):
                        break
                    time.sleep(0.01)
                o.info, o.proc, o.pid, o.mb = r, p, p.pid, private_mb(p.pid)
                o.info["skip"] = skip
                o.state = "ready"
                print(f"[sessiond] open process {o.key}: {r['ready']} modules, {o.mb} MB private, without {skip}", flush=True)
            else:
                o.why, o.state = r.get("failed", "unknown"), "failed"
            break
        else:
            o.why, o.state = "too many libraries that can't be loaded ahead", "failed"
        if o.state == "failed":
            print(f"[sessiond] no open process {o.key}: {o.why}", flush=True)
        log.close()

    # ---- level start
    def start(self, b: dict, way: dict, server: dict) -> tuple:
        """(the kept start for this session, counted as used by it; why not)."""
        while True:
            s, why = self.find(b, way, server)
            if s is None:
                return None, why
            with self.lock:
                if s.state == "ready":              # not removed meanwhile
                    s.users += 1; s.sessions += 1; s.last = time.time()
                    break
        self.trim(s)
        return s, ""

    def find(self, b: dict, way: dict, server: dict) -> tuple:
        key = b["start_key"]
        with self.lock:
            if key in self.refused:
                return None, self.refused[key]
            if len(self.refused) >= 3 and not self.held:
                return None, "no kept start in this environment: " + next(iter(self.refused.values()))
            s = self.starts.get(key)
            if s is None:
                s = self.starts[key] = Open(key)
        with s.lock:                                # several sessions of a new key: one makes it, the others wait
            if s.state == "failed":
                return None, s.why
            if s.state in ("ready", "gone"):
                if s.state == "ready" and (s.proc.poll() is not None or born(s.pid) != s.born):
                    with self.lock:                 # it died: the next round makes a new one
                        s.state = "gone"; self.starts.pop(key, None)
                    self.drop(s)
                return s, ""
            try:
                self.make(s, b, way, server)
            except (OSError, RuntimeError) as exc:
                s.state, s.why = "failed", str(exc)
            if s.state != "ready":
                with self.lock:
                    self.refused[key] = s.why; self.starts.pop(key, None)
                if s.worker is not None:
                    self.d.kill(s.worker)
                print(f"[sessiond] no kept start for {b['sid']}: {s.why}", flush=True)
                return None, s.why
        return s, ""

    def make(self, s: Open, b: dict, way: dict, server: dict) -> None:
        """A worker opens the session's files in a scratch place and runs the server up to its kept start."""
        n = f"s{next(self.n)}"
        d = os.path.join(self.dir, n); os.mkdir(d, 0o700)
        os.makedirs(os.path.join(d, "data")); os.makedirs(os.path.join(d, "ctl"))
        s.sock = os.path.join(d, "start.sock")
        dirs = {}
        for dst, src in b.get("dirs", {}).items():
            if dst not in b.get("read_only", ()):
                src = os.path.join(d, "v" + dst.replace("/", "_")); os.makedirs(src)
            dirs[dst] = src
        w = s.worker = self.d.spawn(mode="fresh", boot=False, state="start", keep=True)
        s.proc = w.proc
        t0 = time.time()
        self.d._send_open(w, dict(b, sid=n, trial_dir=d, data=os.path.join(d, "data"), ctl_dir=os.path.join(d, "ctl"), dirs=dirs,
                                 open=[way], server=server, hold=s.sock, restart_max=0))
        ev = w.wait(lambda e: e.get("ev") in ("held", "refused", "crashed", "exit"), float(b.get("open_timeout_s", 1800))) or {"why": "too slow"}
        if ev.get("ev") != "held":
            raise RuntimeError(ev.get("why") or f"the server ended before its start ({ev.get('ev')})")
        s.pid, s.info = ev["pid"], {"root": os.path.join(self.d.scratch, w.wid, "1"), "data": os.path.join(d, "data"), "dirs": dirs, "at": ev["why"]}
        s.mb, s.born = private_mb(s.pid), born(s.pid)
        s.state = "ready"
        with self.lock:
            self.held += 1
        print(f"[sessiond] kept start {n} for {b['sid']}: {ev['why']}, {time.time() - t0:.2f} s, {s.mb} MB private", flush=True)

    def trim(self, new: Open) -> None:
        """The least used starts go until the limits hold. One with a running session, and the newest, stay."""
        gone = []
        with self.lock:
            while True:
                kept = [s for s in self.starts.values() if s.state == "ready"]
                if len(kept) <= self.keep and sum(s.mb for s in kept) <= self.keep_mb:
                    break
                free = [s for s in kept if not s.users and s is not new]
                if not free:
                    break
                s = min(free, key=lambda x: x.last); self.starts.pop(s.key); s.state = "gone"; gone.append(s)
        for s in gone:
            self.drop(s)

    def drop(self, s: Open) -> None:
        self.d.kill(s.worker)
        shutil.rmtree(os.path.dirname(s.sock), ignore_errors=True)

    def all(self) -> list:
        return [o for o in [*self.imports.values(), *self.starts.values()] if o.proc is not None]

    def state(self) -> dict:
        with self.lock:
            row = lambda o: {"state": o.state, "why": o.why, "private_mb": o.mb, "users": o.users, "sessions": o.sessions}  # noqa: E731
            return {"imports": {k: dict(row(o), modules=o.info.get("ready"), without=o.info.get("skip")) for k, o in self.imports.items()},
                    "starts": {k[:16]: dict(row(o), at=o.info.get("at")) for k, o in self.starts.items()},
                    "refused": {k[:16]: v for k, v in self.refused.items()}}


def fork(way: dict, server: dict, env: dict, root: str, cwd: str, log: str, more: dict | None = None):
    """worker.py: a session's process, forked from the open one. OSError: not possible, use the next way."""
    return Fork(way, server, env, root, cwd, log, more or {})


class Fork:
    """Like Popen, for a process whose parent is the open one."""

    def __init__(self, way, server, env, root, cwd, log, more):
        import array, socket
        fds = {n: os.open(p, os.O_RDONLY) for n, p in (("net", "/proc/self/ns/net"), ("mnt", "/proc/self/ns/mnt"))}
        self.buf, self.pid = b"", 0
        self.c = socket.socket(socket.AF_UNIX)
        try:
            fds["log"] = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
            for n, fd in more.items():
                fds[n] = os.dup(fd)
            self.c.settimeout(30); self.c.connect(way["sock"])
            req = {"fds": list(fds), "root": root, "cwd": cwd, "env": env, **{k: server[k] for k in ("kind", "target", "args")}}
            data = (json.dumps(req) + "\n").encode()
            n = self.c.sendmsg([data], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", fds.values()))])
            self.c.sendall(data[n:])
            self.pid = self.read()["pid"]
            r = self.read()
            if not r.get("entered"):
                raise OSError(r.get("failed") or "the fork ended")
        except (OSError, KeyError) as exc:
            self.c.close()
            raise OSError(str(exc)) from None
        finally:
            for fd in fds.values():
                os.close(fd)
        self.c.settimeout(None)

    def read(self) -> dict:
        while b"\n" not in self.buf:
            d = self.c.recv(1 << 16)
            if not d:
                return {}
            self.buf += d
        line, self.buf = self.buf.split(b"\n", 1)
        return json.loads(line)

    def wait(self) -> int:
        """Its exit code, as subprocess gives it. The open process gone: this one is killed, a crash."""
        import signal
        while True:
            try:
                r = self.read()
            except OSError:
                r = {}
            if "rc" in r:
                return r["rc"]
            if not r:
                try:
                    os.killpg(self.pid, signal.SIGKILL)
                except OSError:
                    pass
                return -signal.SIGKILL


if __name__ == "__main__":
    sys.exit(__doc__)
