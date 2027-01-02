"""One worker of a shared environment service: runs the unchanged adapter (the task's sim server) for one session at a
time, in its own mount + network namespace (namespaces.py), so the adapter sees /srv/<per-session files>, /data and
127.0.0.1:8000 exactly as in a per-trial `sim` container.

Started by sessiond (one process per worker) with the service image's Python. Control: JSON lines on stdin (commands)
and on the fd that was stdout at start (events); the adapter's own stdout/stderr go to the session's server.log, as
run.sh tees them today.

Modes
- fresh  (reuse = none): the spec's entry (e.g. `sh /srv/run.sh`) runs as a child process per session, restarted on a
         non-zero exit up to restart_max (compose's `restart: on-failure:N`, resume from the journal). The worker exits
         after its one session.
- reuse  (reuse = config | seed): the adapter runs IN this process (runpy of the server script) so that heavy state
         survives between sessions: imported third-party modules (MuJoCo, torch, ...), and through a plugin the booted
         runtime and a loaded scene (Isaac Kit app + env). Before every session every module loaded from /srv (the
         adapter, rcb_limited, rcb_agent_end, ...) is dropped, so all of them re-read the session env at import (module
         RNGs re-seeded, budgets, step limits, data paths). The episode end that would exit the process (os._exit(0)
         after the dump, on the collect hook's SIGUSR1) ends the session instead. A crash (exception / non-zero exit)
         exits the worker; sessiond resumes the session in a fresh worker (same data dir, journal resume).
Commands: boot | open | finalize | close | quit. Events: hello, booted, opening, live, crashed, finalized, closed."""
from __future__ import annotations
import argparse, importlib, json, os, queue, runpy, shlex, shutil, signal, socket, socketserver, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import namespaces  # noqa: E402
import open_sims  # noqa: E402

REAL_EXIT = os._exit
UNWIND_SIG = signal.SIGRTMIN + 5          # unwinds the adapter's serve() on the main thread (no simulator uses it)
OUT_LOCK = threading.Lock()


class SessionEnd(BaseException):
    """Raised in the main thread when the adapter ends its episode cleanly (it would have exited 0)."""


def kill_group(p: subprocess.Popen | None) -> None:
    """SIGKILL a child's process group (it leads its own session): the child and whatever it left running."""
    if p is not None:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except OSError:
            pass


def emit(fd: int, **ev) -> None:
    line = (json.dumps(ev) + "\n").encode()
    with OUT_LOCK:
        os.write(fd, line)


# ---------------------------------------------------------------- the bridge: <trial>/rcb.sock -> 127.0.0.1:<port>
def _pump(a: socket.socket, b: socket.socket) -> None:
    try:
        while True:
            d = a.recv(1 << 16)
            if not d:
                break
            b.sendall(d)
    except OSError:
        pass
    finally:
        try:
            b.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def copy_tree(src: str, dst: str) -> None:
    for d, _, names in os.walk(src):
        to = os.path.join(dst, os.path.relpath(d, src))
        os.makedirs(to, exist_ok=True)
        for n in names:
            t = os.path.join(to, n)
            if os.path.lexists(t):
                os.unlink(t)
            shutil.copy2(os.path.join(d, n), t)


def copy_as_is(src: str, dst: str) -> None:
    """What a kept start left in a directory: links, modes and times too."""
    if os.listdir(src):
        subprocess.run(["cp", "-dR", "--preserve=mode,timestamps", src + "/.", dst + "/"], check=True, capture_output=True)


def fill_volume(image_dir: str, volume: str) -> None:
    """A new volume starts as a copy of the image's directory, as docker and podman do it. Isaac's images have links into /cache (/root/.cache/ov ->
    /cache/ov-cache): with an empty one Kit does not come up."""
    if os.path.isdir(image_dir) and not os.listdir(volume):
        copy_as_is(image_dir, volume)


def load_plugin(path: str):
    """A plugin is one Python file, given by its path (README.md, "Plugins")."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("simshare_plugin", path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    return m


class Bridge:
    """A byte-transparent Unix-socket -> TCP splice, listening in the worker's mount view, connecting in its netns."""

    def __init__(self, path: str, port: int):
        self.path, self.port = path, port
        try:
            os.unlink(path)
        except OSError:
            pass
        self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        import uds
        with uds.short(path) as p:
            self.srv.bind(p)
        uds.private_socket(path); self.srv.listen(64)
        self.alive = True
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while self.alive:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._conn, args=(c,), daemon=True).start()

    def _conn(self, c: socket.socket) -> None:
        try:
            u = socket.create_connection(("127.0.0.1", self.port), timeout=10); u.settimeout(None)
        except OSError:
            c.close(); return
        t = threading.Thread(target=_pump, args=(u, c), daemon=True); t.start()
        _pump(c, u); t.join()
        for s in (c, u):
            try:
                s.close()
            except OSError:
                pass

    def close(self) -> None:
        self.alive = False
        try:
            self.srv.close(); os.unlink(self.path)
        except OSError:
            pass


def port_open(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close(); return True
    except OSError:
        return False


# ---------------------------------------------------------------- the worker
class Worker:
    roots = 0
    kept: tuple | list = ()                         # directories bound for the worker's whole life
    was_live = False                                # this session has served
    env: dict | None = None                         # the session's, once its files are in place
    root = ""                                       # the session's root as this process sees it; "": the container's

    def __init__(self, a, out_fd: int):
        self.a, self.out = a, out_fd
        self.spec = json.load(open(a.spec))
        rt = self.spec.get("runtime", {})
        self.port = int(rt.get("port", 8000))
        self.data_dst = rt.get("data_dir", "/data")
        self.base_env = {**os.environ, **{k: str(v) for k, v in rt.get("env", {}).items()}}
        self.ns = None if a.ns == "off" else namespaces.enter(net=True)
        if self.ns is None and a.ns != "off":       # without them sessions would share /data and ports: only on request
            raise SystemExit("[worker] no mount + network namespaces on this host; --ns off runs without them")
        # `private` specs: a session's writes outside /data stay its own. fresh: a root per session; reuse: /tmp, /dev/shm
        self.private = bool(rt.get("private")) and self.ns is not None
        self.shm_mb = int(rt.get("shm_mb") or 64)
        if self.private and a.mode == "reuse":
            namespaces.private_tmp(self.shm_mb)
            self.base_env["SIMSHARE_PRIVATE_TMP"] = "1"     # a plugin may delete there what a session left
        self.holder: dict = {}                      # state a plugin keeps across sessions (booted runtime, loaded scene)
        self.plugin = load_plugin(a.plugin) if a.plugin else None
        self.opens: queue.Queue = queue.Queue()
        self.sess: dict | None = None
        self.child: subprocess.Popen | None = None
        self.hook: subprocess.Popen | None = None  # the running collect command
        self.bridge: Bridge | None = None
        self.mounts: list[str] = []
        self.kept = []
        self.ended = threading.Event()             # the adapter ended its episode cleanly (reuse mode)
        self.servers: list = []
        self.sessions_done = 0
        self.log_fd = os.open(os.path.join(a.logdir, f"worker-{a.wid}.log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        os.dup2(self.log_fd, 1); os.dup2(self.log_fd, 2)
        emit(self.out, ev="hello", wid=a.wid, pid=os.getpid(), ns=self.ns, mode=a.mode)

    # ---- commands (reader thread)
    def reader(self) -> None:
        for line in sys.stdin:
            try:
                cmd = json.loads(line)
            except ValueError:
                continue
            op = cmd.get("op")
            try:
                if op == "boot":
                    self.opens.put(cmd)            # boot runs on the main thread (a runtime boot may need it)
                elif op == "open":
                    self.opens.put(cmd)
                elif op == "finalize":
                    threading.Thread(target=self.finalize, args=(cmd,), daemon=True).start()
                elif op == "close":
                    self.close(cmd)
                elif op == "quit":
                    self._quit()
            except Exception as exc:  # noqa: BLE001
                emit(self.out, ev="error", op=op, error=repr(exc))
        self._quit()                                # sessiond went away: take the adapter with us

    def _quit(self) -> None:
        self.sess = None                            # _run_fresh starts nothing more
        kill_group(self.hook); kill_group(self.child)
        REAL_EXIT(0)

    # ---- boot
    def boot(self) -> None:
        t0 = time.time()
        if self.a.mode == "reuse":
            os.environ.clear(); os.environ.update(self.base_env)
            for m in self.spec.get("reuse", {}).get("prewarm_imports", []):
                try:
                    importlib.import_module(m)
                except Exception as exc:  # noqa: BLE001
                    print(f"[worker] prewarm import {m} failed: {exc!r}", flush=True)
            if self.plugin and hasattr(self.plugin, "prewarm"):
                self.plugin.prewarm(self.holder)
            # what the runtime's boot put into the environment (Isaac's ISAAC_PATH, CARB_APP_PATH, EXP_PATH, ...) is
            # part of the booted runtime: every session gets it, as the process that booted it would have
            self.base_env = dict(os.environ)
        emit(self.out, ev="booted", boot_s=round(time.time() - t0, 3))

    # ---- open
    def _apply_mounts(self, s: dict) -> dict:
        env = dict(self.base_env); env.update(s.get("env", {}))
        data = s["data"]; os.makedirs(data, exist_ok=True)
        if self.ns:
            dirs = dict(s.get("dirs", {}))
            if self.private and self.a.mode == "fresh":
                self.roots += 1
                self.root = namespaces.private_root(os.path.join(self.a.scratch, self.a.wid, str(self.roots)), int(s.get("shm_mb") or self.shm_mb))
                kept = (s.get("open") or [{}])[0].get("from")
                if kept:                               # the files as the kept start left them
                    copy_as_is(os.path.join(kept["root"], "upper"), self.root); copy_as_is(kept["data"], data)
                    for dst, src in kept["dirs"].items():
                        if dst not in s.get("read_only", ()):
                            copy_as_is(src, dirs[dst])
                else:
                    for layer in s.get("layers", []):  # the task's own files, copied as its image would have them
                        copy_tree(layer, self.root)
                    for dst, src in dirs.items():
                        if dst not in s.get("read_only", ()) and dst not in s.get("tmpfs", ()):
                            fill_volume(self.root + dst, src)
                if s.get("reuse"):                     # compiled shaders, looked up by content: the pictures are the same, the first one comes sooner
                    cache = os.path.join(self.a.scratch, "..", "mesa"); os.makedirs(cache, exist_ok=True)
                    dirs["/simshare/mesa"] = cache; env["MESA_SHADER_CACHE_DIR"] = "/simshare/mesa"
            if self.a.mode == "reuse" and s.get("layers"):       # with a plugin, in the container's own root: the task's files at /srv
                self.roots += 1
                own = os.path.join(self.a.scratch, self.a.wid, str(self.roots))
                for layer in (["/srv"] if os.path.isdir("/srv") and os.listdir("/srv") else []):
                    copy_tree(layer, own + "/srv")
                for layer in s["layers"]:
                    copy_tree(layer, own)
                for dst, src in dirs.items():                    # a volume: here a cache of the app, one per worker, which stays with the app
                    if dst not in self.kept and dst in s.get("read_only", ()):
                        self.kept.append(dst); namespaces.bind(src, dst, readonly=True)          # a data set: the same for every session of this container
                    elif dst not in self.kept:
                        self.kept.append(dst); keep = os.path.join(self.a.scratch, self.a.wid, "kept" + dst.replace("/", "_"))
                        os.makedirs(keep, exist_ok=True)
                        if dst not in s.get("tmpfs", ()):
                            fill_volume(dst, keep)
                        namespaces.bind(keep, dst)
                dirs = {"/srv": own + "/srv"}
            for dst, src in {self.data_dst: data, **dirs, **s.get("files", {})}.items():
                namespaces.bind(src, self.root + dst, readonly=dst in s.get("read_only", ())); self.mounts.append(self.root + dst)
            env["RCB_DATA"] = env.get("RCB_DATA") or self.data_dst
        else:                                       # fallback: no namespaces; only adapters honouring these env keys
            env["RCB_DATA"] = data
            env["RCB_PORT"] = env["RCB_TOY_PORT"] = str(self.port)
            for dst, src in s.get("files", {}).items():
                for k, v in list(env.items()):
                    if v == dst:
                        env[k] = src
        return env

    def _unmount(self) -> None:
        for m in reversed(self.mounts):
            try:
                namespaces.umount(m)
            except OSError as exc:
                print(f"[worker] umount {m}: {exc}", flush=True)
        self.mounts = []

    def _watch_live(self, t0: float) -> None:
        while self.sess is not None and not self.ended.is_set():
            if port_open(self.port):
                more = {}
                if self.plugin and hasattr(self.plugin, "record"):
                    try:
                        more["record"] = self.plugin.record(self.holder)
                    except Exception as exc:  # noqa: BLE001     # it decides nothing
                        more["record"] = {"error": repr(exc)[:300]}
                self.was_live = True
                pid = os.getpid() if self.a.mode == "reuse" else getattr(self.child, "pid", None)
                emit(self.out, ev="live", sid=self.sess["sid"], open_s=round(time.time() - t0, 3), forked=self.forked, why_not=self.why_not, pid=pid, **more); return
            time.sleep(0.05)

    def run_session(self, s: dict) -> None:
        t0 = time.time()
        if not self.ns:
            self.port = int(s["port"])              # sessiond: no two of its workers have the same one
        self.env = None
        self.sess = s; self.ended.clear(); self.forked = self.why_not = None; self.was_live = False
        if s.get("open") and os.path.exists(os.path.join(s["data"], "startups.jsonl")):      # an episode to resume: never from a kept start
            s["open"] = [x for x in s.get("open") or [] if x["level"] != "start"]
        env = self._apply_mounts(s)
        self.env = env
        self.bridge = Bridge(os.path.join(s["trial_dir"], "rcb.sock"), self.port)
        emit(self.out, ev="opening", sid=s["sid"])
        threading.Thread(target=self._watch_live, args=(t0,), daemon=True).start()
        data = env["RCB_DATA"]
        if self.a.mode == "fresh":
            self._run_fresh(s, env, data)
        else:
            self._run_inprocess(s, env, data)

    def _ended_too_early(self, s: dict, rc: int) -> bool:
        """The server ended, whatever its code, before it ever served: no session. The caller has a better second try than we (a trial its own container)."""
        if self.was_live or s.get("resuming") or s.get("hold") or self.sess is None or self.ended.is_set():
            return False
        emit(self.out, ev="crashed", sid=s["sid"], rc=rc, final=True, why=f"the server ended before it served ({rc})")
        return True

    def _run_fresh(self, s: dict, env: dict, data: str) -> None:
        entry = self.spec["runtime"].get("entry", ""); restart_max = int(s.get("restart_max", self.spec["runtime"].get("restart_max", 6)))
        restarts = 0
        while True:
            if s.get("server") and (s.get("open") or s.get("record")):
                rc = self._run_known(s, env)
                if rc is not None and self._ended_too_early(s, rc):
                    return
                if self.sess is None or rc == 0:
                    return
                if s.get("hold"):
                    emit(self.out, ev="refused", why=self.why_not or "the server ended"); return
                if rc is not None:
                    if restarts >= restart_max:
                        emit(self.out, ev="crashed", sid=s["sid"], rc=rc, final=True); return
                    restarts += 1
                    emit(self.out, ev="restart", sid=s["sid"], rc=rc, restarts=restarts)
                    continue
            log = open(os.path.join(s["data"], "container.log"), "ab")
            cmd, cwd = s.get("command") or shlex.split(entry), s.get("cwd") or self.spec["runtime"].get("workdir", "/tmp")
            self.child = subprocess.Popen(cmd, env=env, stdout=log, stderr=log, start_new_session=True, **self._place(cwd))
            rc = self.child.wait()
            if self._ended_too_early(s, rc) or self.sess is None or rc == 0 or rc < 0 and self.ended.is_set():
                return
            if restarts >= restart_max:
                emit(self.out, ev="crashed", sid=s["sid"], rc=rc, final=True); return
            restarts += 1
            emit(self.out, ev="restart", sid=s["sid"], rc=rc, restarts=restarts)

    def _run_known(self, s: dict, env: dict) -> int | None:
        """The session's server as a fork of an open process (open_sims.py), or, for the first session of an environment, as a
        new process that writes down its libraries. Its exit code; None: neither, run the start command itself."""
        server, cwd = s["server"], s.get("cwd") or self.spec["runtime"].get("workdir", "/tmp")
        at = lambda name: os.path.join(s["data"], name)  # noqa: E731
        with open(at("container.log"), "ab") as log:
            if server["first"] and not (s.get("open") and s["open"][0]["level"] == "start"):      # a kept start has its results
                first = subprocess.run(server["first"], env=env, stdout=log, stderr=log, **self._place(cwd)).returncode
                if first:
                    return first
        out = at("server.log" if server["logged"] else "container.log")
        if server["logged"]:
            try:
                os.unlink(at(".service_rc"))
            except OSError:
                pass
        rc = None
        while s.get("open") and rc is None:
            way, more = s["open"][0], {}
            if s.get("hold"):
                lsock = socket.socket(socket.AF_UNIX)
                import uds
                with uds.short(s["hold"]) as p:
                    lsock.bind(p)
                uds.private_socket(s["hold"])
                lsock.listen(64); more["listen"] = lsock.fileno()
            try:
                self.child = open_sims.fork(way, server, env, self.root, cwd, out, more)
            except OSError as exc:
                self.why_not = f"{way['level']}: {exc}"
                print(f"[worker] {self.why_not}", flush=True)
                s["open"].pop(0)
                if way["level"] == "start":            # what it left behind is not a new session's: start over with clean files
                    self._unmount()
                    for d in [s["data"], *(x for k, x in s.get("dirs", {}).items() if k not in s.get("read_only", ()))]:
                        for n in os.listdir(d):
                            p = os.path.join(d, n); shutil.rmtree(p) if os.path.isdir(p) and not os.path.islink(p) else os.unlink(p)
                    self._apply_mounts(s)
                continue
            self.forked = way["level"]
            if s.get("hold"):
                r = self.child.read()
                emit(self.out, ev="held" if "held" in r else "refused", pid=self.child.pid, why=r.get("held") or r.get("refused") or "the server ended before its start")
            rc = self.child.wait()
            s["open"] = [x for x in s["open"] if x["level"] != "start"]       # a restart resumes the episode in a new process
        if rc is None and s.get("record"):
            with open(os.path.join(HERE, "warm.py"), "rb") as src, open(s["record"], "ab") as rec, open(out, "ab") as log:
                fds = (src.fileno(), rec.fileno())
                self.child = subprocess.Popen([server["python"], "-u", f"/proc/self/fd/{fds[0]}", "--record", str(fds[1]), json.dumps(server)], env=env, stdin=subprocess.DEVNULL,
                                              stdout=log, stderr=log, start_new_session=True, pass_fds=fds, **self._place(cwd))
                rc = self.child.wait()
            s["record"] = None
        if rc is not None and server["logged"]:         # as run.sh does
            rc = 128 - rc if rc < 0 else rc
            with open(at(".service_rc"), "w") as f:
                f.write(f"{rc}\n")
            with open(out, "a") as f:
                f.write(f"[sim] service exited ({rc}){': leaving, so the service is started again (it resumes the episode if one began)' if rc else '; holding for the collect hook'}\n")
        return rc

    def _place(self, cwd: str) -> dict:
        """Popen's arguments for a command that runs where the session's simulator runs."""
        if not self.root:
            return {"cwd": cwd}
        root = self.root
        return {"cwd": "/", "preexec_fn": lambda: namespaces.into(root, cwd)}

    def _run_inprocess(self, s: dict, env: dict, data: str) -> None:
        os.environ.clear(); os.environ.update(env)
        os.chdir(self.spec["runtime"].get("workdir", "/tmp"))
        self._purge()
        logf = os.open(os.path.join(s["data"], "server.log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        os.dup2(logf, 1); os.dup2(logf, 2); os.close(logf)
        sys.stdout = os.fdopen(os.dup(1), "w", buffering=1); sys.stderr = os.fdopen(os.dup(2), "w", buffering=1)
        server = env.get("RCB_SERVER") or self.spec["runtime"].get("server", "/srv/server.py")
        old_path = list(sys.path)
        sys.argv[:] = [server]                  # as `python server.py`: a simulator may read the command line itself (Isaac's Kit does)
        # our own modules must not stand in for the simulator's (RoboDojo has a package `task`, this directory a task.py)
        sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != HERE]
        for k, m in list(sys.modules.items()):
            if k != "__main__" and os.path.dirname(getattr(m, "__file__", None) or "").startswith(HERE):
                del sys.modules[k]
        sys.path.insert(0, os.path.dirname(server))
        clean, rc = False, 0
        try:
            if self.plugin and hasattr(self.plugin, "before_session"):
                self.plugin.before_session(self.holder, env)
            if self.plugin and hasattr(self.plugin, "level"):
                self.forked, self.why_not = self.plugin.level(self.holder)
            runpy.run_path(server, run_name="__main__")
            clean = True                            # serve() returned (an adapter that ends without exiting)
        except SessionEnd:
            clean = True
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
            clean, rc = code == 0, code
        except BaseException as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc(); rc = 1
            self.why_not = f"{type(exc).__name__}: {exc}"[:300]
        finally:
            sys.path[:] = old_path
            self._quiesce()
        if not clean:
            if self.plugin and hasattr(self.plugin, "failed"):
                self.plugin.failed(self.holder, env)
            emit(self.out, ev="crashed", sid=s["sid"], rc=rc, final=False, why_not=self.why_not)
            REAL_EXIT(3)                            # sessiond resumes the session in a fresh worker
        self.ended.set()
        self.sessions_done += 1
        emit(self.out, ev="ended", sid=s["sid"])

    def _purge(self) -> None:
        keep = set(self.spec.get("reuse", {}).get("keep_modules", []))
        roots = tuple(self.spec.get("reuse", {}).get("purge_roots", ["/srv/"]))
        for name, mod in list(sys.modules.items()):
            f = getattr(mod, "__file__", None) or ""
            if name not in keep and f.startswith(roots):
                del sys.modules[name]

    def _quiesce(self) -> None:
        """After the episode: what a process exit would have released."""
        import faulthandler
        faulthandler.cancel_dump_traceback_later()
        signal.signal(signal.SIGUSR1, signal.SIG_IGN)
        for srv in self.servers:
            try:
                srv.server_close()
            except Exception:  # noqa: BLE001
                pass
        self.servers = []
        try:
            sys.stdout.flush(); sys.stderr.flush()
        except Exception:  # noqa: BLE001
            pass
        os.dup2(self.log_fd, 1); os.dup2(self.log_fd, 2)
        sys.stdout = os.fdopen(os.dup(1), "w", buffering=1); sys.stderr = os.fdopen(os.dup(2), "w", buffering=1)

    # ---- finalize: the spec's collect command, in this worker's namespaces, with the session env
    def finalize(self, cmd: dict) -> None:
        s = self.sess; t0 = time.time()
        if s is None:
            emit(self.out, ev="finalized", rc=125, clean=False, error="no session"); return
        argv = ["sh", "-c", s.get("collect") or self.spec["runtime"]["collect"]]
        while self.env is None and time.time() - t0 < 60:       # the hook came right after a crash: this worker is just taking the session over
            time.sleep(0.05)
        env = dict(self.env or {})
        if self.a.mode == "reuse":
            # rcb_limited.py end waits for the service PID to be gone; here the process lives on, so the hook runs with a
            # copy of rcb_limited.py whose _alive() also reports the session's end. With namespaces the copy is bound over
            # /srv/rcb_limited.py for the hook's own mount namespace only; without, RCB_SRV/SRV point at a shim dir.
            srv = os.path.dirname(env.get("RCB_SERVER") or self.spec["runtime"].get("server", "/srv/server.py"))
            src = os.path.join(srv, "rcb_limited.py")
            text = open(src).read()
            marker = os.path.join(s["ctl_dir"], "ended")
            hook = (f"_real_alive = _alive\n"
                    f"def _alive(pid):\n"
                    f"    return (not os.path.exists({marker!r})) and _real_alive(pid)\n\n\n")
            i = text.rindex('\nif __name__ == "__main__":')
            shim_dir = os.path.join(s["ctl_dir"], "shim"); os.makedirs(shim_dir, exist_ok=True)
            shim = os.path.join(shim_dir, "rcb_limited.py")
            open(shim, "w").write(text[:i + 1] + hook + text[i + 1:])
            if self.ns:
                argv = [sys.executable, os.path.join(HERE, "namespaces.py"), "exec", "--bind", f"{shim}:{src}", "--"] + argv
            else:
                for f in os.listdir(srv):
                    if f.endswith((".py", ".json", ".sh")) and f != "rcb_limited.py" and not os.path.exists(os.path.join(shim_dir, f)):
                        os.symlink(os.path.join(srv, f), os.path.join(shim_dir, f))
                env["RCB_SRV"] = env["SRV"] = shim_dir
        try:
            with open(os.path.join(s["data"], "collect.log"), "ab") as log:
                self.hook = subprocess.Popen(argv, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True, **self._place("/tmp"))
            rc = self.hook.wait(float(cmd.get("timeout", 3600)))
        except subprocess.TimeoutExpired:
            rc = 124
        kill_group(self.hook); self.hook.wait(); self.hook = None   # nothing of it outlives the session, as with a container
        emit(self.out, ev="finalized", sid=s["sid"], rc=rc, clean=self.ended.is_set() or self.a.mode == "fresh" or self._graded_inprocess(s),
             finalize_s=round(time.time() - t0, 3))

    def _graded_inprocess(self, s: dict) -> bool:
        """An adapter that grades in-process (the toy's inprocess mode, RoboWits) keeps serving after its verdict: the
        session is clean when final.json holds a finalized verdict that is no give-up and no infra error."""
        try:
            fin = json.load(open(os.path.join(s["data"], "final.json")))
        except (OSError, ValueError):
            return False
        return bool(fin.get("finalized")) and not fin.get("gave_up") and not fin.get("infra_error")

    def close(self, cmd: dict) -> None:
        s = self.sess
        if self.a.mode == "reuse" and not self.ended.is_set() and not cmd.get("discard") and s and self._graded_inprocess(s):
            signal.pthread_kill(threading.main_thread().ident, UNWIND_SIG)   # unwind serve() on the main thread
            self.ended.wait(30)
        reusable = self.a.mode == "reuse" and self.ended.is_set() and not cmd.get("discard")
        if self.bridge:
            self.bridge.close(); self.bridge = None
        if not reusable:
            emit(self.out, ev="closed", sid=s and s["sid"], reusable=False)
            self._quit()
        kill_group(self.hook)
        self._unmount()
        if self.plugin and hasattr(self.plugin, "after_session"):
            self.plugin.after_session(self.holder)
        os.environ.clear(); os.environ.update(self.base_env)
        self.sess = None
        if self.plugin and hasattr(self.plugin, "tidy"):
            self.opens.put({"op": "tidy"})      # before `closed`: the next session is taken after it
        emit(self.out, ev="closed", sid=s and s["sid"], reusable=True, sessions=self.sessions_done)

    def tidy(self) -> None:
        """The plugin cleans up between two sessions, on the main thread. It fails: this process ends, and a session already sent to it starts in a new one."""
        try:
            self.plugin.tidy(self.holder)
        except BaseException as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            emit(self.out, ev="untidy", why=f"{type(exc).__name__}: {exc}"[:300])
            REAL_EXIT(3)

    # ---- main loop
    def main(self) -> None:
        if self.a.mode == "reuse":
            self._install_hooks()
        threading.Thread(target=self.reader, daemon=True).start()
        while True:
            cmd = self.opens.get()
            if cmd["op"] == "boot":
                self.boot()
            elif cmd["op"] == "tidy":
                self.tidy()
            else:
                self.run_session(cmd)
                if self.a.mode == "fresh":
                    while True:
                        time.sleep(3600)            # held for finalize/close (close exits the process)

    def _install_hooks(self) -> None:
        main_ident = threading.main_thread().ident
        w = self

        def raise_end(*_):
            raise SessionEnd()
        signal.signal(UNWIND_SIG, raise_end)

        def fake_exit(code=0):
            if w.sess is not None and code == 0:
                open(os.path.join(w.sess["ctl_dir"], "ended"), "w").close()
                w.ended.set()
                if threading.get_ident() == main_ident:
                    raise SessionEnd()
                signal.pthread_kill(main_ident, UNWIND_SIG)
                raise SystemExit(0)                 # ends only this thread
            REAL_EXIT(code)
        os._exit = fake_exit

        orig_init = socketserver.BaseServer.__init__

        def init(self_, *a, **k):
            orig_init(self_, *a, **k)
            w.servers.append(self_)
        socketserver.BaseServer.__init__ = init
        # a server socket left in TIME_WAIT by the previous session must not block the next bind
        socketserver.TCPServer.allow_reuse_address = True


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wid", required=True)
    ap.add_argument("--mode", choices=["fresh", "reuse"], default="fresh")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--plugin", default="")
    ap.add_argument("--logdir", default="/tmp")
    ap.add_argument("--scratch", default="/tmp", help="where the private roots lie (off overlayfs)")
    ap.add_argument("--ns", choices=["auto", "off"], default="auto")
    a = ap.parse_args()
    out_fd = os.dup(1)
    Worker(a, out_fd).main()


if __name__ == "__main__":
    main()
