"""One worker of a shared environment service: runs the unchanged adapter (the task's sim server) for one session at a
time, in its own mount + network namespace (efe_ns.py), so the adapter sees /srv/<per-session files>, /data and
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
import efe_ns  # noqa: E402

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
        os.chmod(path, 0o666); self.srv.listen(64)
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
    def __init__(self, a, out_fd: int):
        self.a, self.out = a, out_fd
        self.spec = json.load(open(a.spec))
        rt = self.spec.get("runtime", {})
        self.port = int(rt.get("port", 8000))
        self.data_dst = rt.get("data_dir", "/data")
        self.base_env = {**os.environ, **{k: str(v) for k, v in rt.get("env", {}).items()}}
        self.ns = None if a.ns == "off" else efe_ns.enter(net=True)
        if self.ns is None and a.ns != "off":       # without them sessions would share /data and ports: only on request
            raise SystemExit("[worker] no mount + network namespaces on this host; --ns off runs without them")
        # `private` specs: a session's writes outside /data stay its own. fresh: a root per session; reuse: /tmp, /dev/shm
        self.private = bool(rt.get("private")) and self.ns is not None
        self.shm_mb = int(rt.get("shm_mb") or 64)
        self.root = ""                              # the session's root as this process sees it; "": the container's
        if self.private and a.mode == "reuse":
            efe_ns.private_tmp(self.shm_mb)
        self.holder: dict = {}                      # state a plugin keeps across sessions (booted runtime, loaded scene)
        self.plugin = importlib.import_module(f"plugins.{a.plugin}") if a.plugin else None
        self.opens: queue.Queue = queue.Queue()
        self.sess: dict | None = None
        self.child: subprocess.Popen | None = None
        self.hook: subprocess.Popen | None = None  # the running collect command
        self.bridge: Bridge | None = None
        self.mounts: list[str] = []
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
            if self.private and self.a.mode == "fresh":
                self.root = efe_ns.private_root(os.path.join(self.a.scratch, self.a.wid), int(s.get("shm_mb") or self.shm_mb))
                for layer in s.get("layers", []):      # the task's own files, copied as its image would have them
                    copy_tree(layer, self.root)
            for dst, src in {self.data_dst: data, **s.get("dirs", {}), **s.get("files", {})}.items():
                efe_ns.bind(src, self.root + dst, readonly=dst in s.get("read_only", ())); self.mounts.append(self.root + dst)
            if self.root:                              # the other sessions' files are not in it
                for d in self.spec["runtime"].get("hide", []):
                    if os.path.isdir(self.root + d):
                        efe_ns.mount("none", self.root + d, "tmpfs", 1, "size=4k"); self.mounts.append(self.root + d)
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
                efe_ns.umount(m)
            except OSError as exc:
                print(f"[worker] umount {m}: {exc}", flush=True)
        self.mounts = []

    def _watch_live(self, t0: float) -> None:
        while self.sess is not None and not self.ended.is_set():
            if port_open(self.port):
                emit(self.out, ev="live", sid=self.sess["sid"], open_s=round(time.time() - t0, 3)); return
            time.sleep(0.05)

    def run_session(self, s: dict) -> None:
        t0 = time.time()
        if not self.ns:
            self.port = int(s["port"])              # sessiond: no two of its workers have the same one
        self.sess = s; self.ended.clear()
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

    def _run_fresh(self, s: dict, env: dict, data: str) -> None:
        entry = self.spec["runtime"].get("entry", ""); restart_max = int(s.get("restart_max", self.spec["runtime"].get("restart_max", 6)))
        restarts = 0
        while True:
            log = open(os.path.join(s["data"], "container.log"), "ab")
            cmd, cwd = s.get("command") or shlex.split(entry), s.get("cwd") or self.spec["runtime"].get("workdir", "/tmp")
            self.child = subprocess.Popen(cmd, env=env, stdout=log, stderr=log, start_new_session=True, **self._place(cwd))
            rc = self.child.wait()
            if self.sess is None or rc == 0 or rc < 0 and self.ended.is_set():
                return
            if restarts >= restart_max:
                emit(self.out, ev="crashed", sid=s["sid"], rc=rc, final=True); return
            restarts += 1
            emit(self.out, ev="restart", sid=s["sid"], rc=rc, restarts=restarts)

    def _place(self, cwd: str) -> dict:
        """Popen's arguments for a command that runs where the session's simulator runs."""
        if not self.root:
            return {"cwd": cwd}
        root = self.root
        return {"cwd": "/", "preexec_fn": lambda: efe_ns.into(root, cwd)}

    def _run_inprocess(self, s: dict, env: dict, data: str) -> None:
        os.environ.clear(); os.environ.update(env)
        os.chdir(self.spec["runtime"].get("workdir", "/tmp"))
        self._purge()
        if self.plugin and hasattr(self.plugin, "before_session"):
            self.plugin.before_session(self.holder, env)
        logf = os.open(os.path.join(s["data"], "server.log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        os.dup2(logf, 1); os.dup2(logf, 2); os.close(logf)
        sys.stdout = os.fdopen(os.dup(1), "w", buffering=1); sys.stderr = os.fdopen(os.dup(2), "w", buffering=1)
        server = env.get("RCB_SERVER") or self.spec["runtime"].get("server", "/srv/server.py")
        old_path = list(sys.path)
        sys.path.insert(0, os.path.dirname(server))
        clean, rc = False, 0
        try:
            runpy.run_path(server, run_name="__main__")
            clean = True                            # serve() returned (an adapter that ends without exiting)
        except SessionEnd:
            clean = True
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
            clean, rc = code == 0, code
        except BaseException:  # noqa: BLE001
            import traceback
            traceback.print_exc(); rc = 1
        finally:
            sys.path[:] = old_path
            self._quiesce()
        if not clean:
            emit(self.out, ev="crashed", sid=s["sid"], rc=rc, final=False)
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
        env = dict(self.env)
        if self.a.mode == "reuse":
            # rcb_limited.py end waits for the service PID to be gone; here the process lives on, so the hook runs with a
            # copy of rcb_limited.py whose _alive() also reports the session's end. With namespaces the copy is bound over
            # /srv/rcb_limited.py for the hook's own mount namespace only; without, RCB_SRV/SRV point at a shim dir.
            srv = os.path.dirname(env.get("RCB_SERVER") or self.spec["runtime"].get("server", "/srv/server.py"))
            src = os.path.join(srv, "rcb_limited.py")
            text = open(src).read()
            marker = os.path.join(s["ctl_dir"], "ended")
            hook = (f"_efe_real_alive = _alive\n"
                    f"def _alive(pid):\n"
                    f"    return (not os.path.exists({marker!r})) and _efe_real_alive(pid)\n\n\n")
            i = text.rindex('\nif __name__ == "__main__":')
            shim_dir = os.path.join(s["ctl_dir"], "shim"); os.makedirs(shim_dir, exist_ok=True)
            shim = os.path.join(shim_dir, "rcb_limited.py")
            open(shim, "w").write(text[:i + 1] + hook + text[i + 1:])
            if self.ns:
                argv = [sys.executable, os.path.join(HERE, "efe_ns.py"), "exec", "--bind", f"{shim}:{src}", "--"] + argv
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
        emit(self.out, ev="closed", sid=s and s["sid"], reusable=True, sessions=self.sessions_done)

    # ---- main loop
    def main(self) -> None:
        if self.a.mode == "reuse":
            self._install_hooks()
        threading.Thread(target=self.reader, daemon=True).start()
        while True:
            cmd = self.opens.get()
            if cmd["op"] == "boot":
                self.boot()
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
    ap.add_argument("--scratch", default="/tmp", help="where the private roots lie (a host dir)")
    ap.add_argument("--ns", choices=["auto", "off"], default="auto")
    a = ap.parse_args()
    out_fd = os.dup(1)
    Worker(a, out_fd).main()


if __name__ == "__main__":
    main()
