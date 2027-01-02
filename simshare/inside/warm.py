"""The simulator process that stays open (stdlib only, Python 3.8+; runs in the service container with the task's Python).

It never runs an episode itself. Every session is a fork of it, so a session starts from a state that no earlier session
has touched, and its end needs no cleaning. Two kinds:

- imports: the process has loaded the simulator's libraries. A fork enters the session's own namespaces, root, environment
  and /data and runs the task's unchanged server file, as `python server.py` would.
- start: such a fork (without an agent) ran the server up to the last moment at which it can still be copied: just before
  the first GL context, thread, subprocess or CUDA call, at the latest when the scene is built
  (faulthandler.cancel_dump_traceback_later, which every service layer calls then). It waits there, and every session of
  exactly the same task files, environment and command is a fork of it.

What it refuses (problem(), Start.open_files()): a second thread that does not end for a fork (OpenBLAS's do), an open GPU
device, writable shared memory, an open pipe, socket or deleted file. Whoever asked then starts a normal process.

Random numbers: the global generators of `random` and numpy are seeded anew in every fork, as a new process seeds them. A
generator that something seeded from the system before the fork can't be found again: such a library is not loaded in the open
process, such a server gets no kept start (Entropy). What the server seeded itself stays as it is.

Which libraries: learned from the first session of an environment (Recorder), in the order it loaded them. Left out: the task's
own files, a library that reads RCB_* variables, one loaded under an environment the server had changed.

Requests: one JSON line per connection on a Unix socket, with the namespaces as file descriptors. Answers, one JSON line each:
{pid}, {entered} or {failed}, {held} or {refused} (a start), {rc}. The connection's end kills the fork."""
from __future__ import annotations
import array, faulthandler, gc, importlib, json, os, select, signal, socket, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
PLAIN_PATH = list(sys.path[1:])                 # what `python server.py` has after the script's directory
PLAIN_MODULES = frozenset(sys.modules)
DEVICES = ("/dev/nvidia", "/dev/dri", "/dev/kfd", "/dev/dxg")


# ---------------------------------------------------------------- can this process be copied by fork()?
def threads() -> int:
    return len(os.listdir("/proc/self/task"))


def problem() -> str | None:
    """Why a fork of this process would not be a whole copy, or None."""
    for f in os.listdir("/proc/self/fd"):
        try:
            if os.readlink("/proc/self/fd/" + f).startswith(DEVICES):
                return "an open GPU device"
        except OSError:
            pass
    with open("/proc/self/maps") as maps:
        for line in maps:
            p = line.split(None, 5)
            if p[1][1] == "w" and p[1][3] == "s":
                return "writable shared memory " + (p[5].strip() if len(p) > 5 else "")
            if len(p) > 5 and p[5].startswith(DEVICES):
                return "a mapped GPU device"
    if threads() > 1:                           # OpenBLAS ends its threads before a fork and starts them again when needed
        import warnings
        with warnings.catch_warnings():         # Python 3.12 warns of just what this fork finds out, into the server's log
            warnings.simplefilter("ignore")
            pid = os.fork()
        if pid == 0:
            os._exit(0)
        os.waitpid(pid, 0)
        for _ in range(20):
            if threads() == 1:
                return None
            time.sleep(0.01)
        return "%d threads that a fork would lose" % (threads() - 1)
    return None


class Entropy:
    """Notes generators seeded from the system (`default_rng()`, `RandomState()`, `random.Random()`), and whether the global ones
    were seeded with a number. Two forks would draw the same from such a generator, two new processes would not."""

    def __init__(self):
        import random
        self.count, self.py, self.np, self.undo, self.at = 0, False, False, [], ""
        self.numbered, self.state = False, None
        real, w = random.Random.seed, self

        def seed(gen, a=None, version=2):
            if a is None and type(gen).random is random.Random.random and sys._getframe(2).f_globals.get("__name__") != "tempfile":
                w.note()                        # (tempfile makes a new one in every process by itself)
            return real(gen, a, version)
        self.put(random.Random, "seed", seed)

    def note(self) -> None:
        """One more, and where."""
        self.count += 1
        f = sys._getframe(2)
        here = f.f_code.co_filename if f.f_code.co_name == "__call__" else ""         # Is.__call__ below
        while f.f_back is not None and (f.f_code.co_filename == here or f.f_globals.get("__name__", "").split(".")[0] in ("random", "numpy", "secrets")):
            f = f.f_back
        self.at = "%s:%d" % (f.f_code.co_filename, f.f_lineno)

    def put(self, where, name: str, value) -> None:
        self.undo.append((where, name, getattr(where, name))); setattr(where, name, value)

    def look(self) -> None:
        """numpy, once it is loaded: every bit generator without a seed asks randbits()."""
        bits = sys.modules.get("numpy.random.bit_generator")
        real = getattr(bits, "randbits", None)
        if real is None or getattr(real, "of", None) is self:
            return

        def randbits(k):
            if not self.numbered:
                self.note()
            return real(k)
        randbits.of = self
        self.put(bits, "randbits", randbits)
        np, w = sys.modules["numpy.random"], self
        state = np.RandomState

        class Is(type):
            """RandomState(5) first makes a generator from the system and then seeds it with 5: not one of those to note."""

            def __call__(cls, *a, **k):
                w.numbered = bool(a and a[0] is not None or k.get("seed") is not None)
                try:
                    return state(*a, **k) if cls is w.state[1] else type.__call__(cls, *a, **k)
                finally:
                    w.numbered = False

            def __instancecheck__(cls, x):
                return isinstance(x, state)

            def __subclasscheck__(cls, x):
                return issubclass(x, state)
        self.state = (state, Is("RandomState", (state,), {}))
        self.swap(*self.state)

    @staticmethod
    def swap(old, new) -> None:
        for m in list(sys.modules.values()):
            for k, v in list(getattr(m, "__dict__", {}).items()):
                if v is old:
                    setattr(m, k, new)

    def globals(self) -> None:
        """Note who seeds the global generators (a server on its way to its start)."""
        import random
        np = sys.modules.get("numpy.random")
        for real, flag in [(random.seed, "py"), (random.setstate, "py")] + ([(np.seed, "np"), (np.set_state, "np")] if np else []):
            def seeded(*a, _real=real, _flag=flag, **k):
                setattr(self, _flag, True)
                return _real(*a, **k)
            for m in list(sys.modules.values()):
                for k, v in list(getattr(m, "__dict__", {}).items()):
                    if type(v) is type(real) and v == real:       # a bound method is a new object each time
                        self.put(m, k, seeded)

    def end(self) -> None:
        for where, name, value in reversed(self.undo):
            setattr(where, name, value)
        self.undo = []
        if self.state:
            self.swap(self.state[1], self.state[0]); self.state = None


# ---------------------------------------------------------------- the libraries of an environment
def env_change(base: dict) -> dict:
    now = dict(os.environ)
    return {k: now.get(k) for k in set(base) | set(now) if base.get(k) != now.get(k) and not k.startswith("RCB_")}


class Recorder:
    """Writes every library a session loads: its name, file, and sys.path and the changed environment when they differ from
    the line before. Finds modules as Python would (it asks the finders behind it)."""

    def __init__(self, fd: int):
        self.out, self.env, self.last = os.fdopen(fd, "w", buffering=1), dict(os.environ), (None, None)
        sys.meta_path.insert(0, self)

    def find_spec(self, name, path=None, target=None):
        for f in sys.meta_path:
            if f is self or not hasattr(f, "find_spec"):
                continue
            spec = f.find_spec(name, path, target)
            if spec is not None:
                paths, change = list(sys.path), env_change(self.env)
                row = {"n": name, "o": spec.origin, "ns": spec.loader is None}
                if (paths, change) != self.last:
                    self.last = (paths, change); row.update(path=paths, env=change)
                try:
                    self.out.write(json.dumps(row) + "\n")
                except (OSError, ValueError):
                    pass
                return spec
        return None


def reads_task_settings(m) -> bool:
    f = getattr(m, "__file__", None)
    if not f or not f.endswith(".py"):
        return False
    try:
        with open(f, "rb") as s:
            return b"RCB_" in s.read()
    except OSError:
        return False


def load(plan: list, skip: list) -> dict:
    """Load the plan's libraries in its order. {"bad": name, "why"}: this one can't be in an open process; start again
    without it. Else what is loaded."""
    base, paths, change, entropy = dict(os.environ), list(sys.path), {}, Entropy()
    for row in plan:
        name, paths, change = row["n"], row.get("path", paths), row.get("env", change)
        if name in sys.modules or row.get("ns") or any(name == s or name.startswith(s + ".") for s in skip):
            continue
        origin = row["o"]
        if origin not in (None, "built-in", "frozen") and not os.path.isfile(origin):
            continue                            # the task's own file: not in the environment
        if env_change(base) != change:
            continue                            # the server had set something the library may have read
        before, n = set(sys.modules), entropy.count
        sys.path[:] = paths
        try:
            importlib.import_module(name)
        except BaseException:  # noqa: BLE001     # it failed in the session too, or needs something it had
            for m in set(sys.modules) - before:
                del sys.modules[m]
            continue
        entropy.look()
        if sys.path != paths:
            return {"bad": name, "why": "it changes sys.path"}
        why = problem()
        new = [sys.modules.get(m) for m in set(sys.modules) - before]
        if not why and any(reads_task_settings(m) for m in new):
            why = "it reads RCB_* settings"
        if not why and entropy.count > n:
            why = "it seeds a generator from the system at " + entropy.at
        spec = getattr(sys.modules.get(name), "__spec__", None)
        if not why and origin and spec is not None and spec.origin != origin:
            why = "another file than in the session"
        if why:
            return {"bad": name, "why": why}
    entropy.end()
    sys.path[:] = [HERE] + PLAIN_PATH
    mods = {k: m for k, m in list(sys.modules.items()) if k not in PLAIN_MODULES}
    files = sorted({m.__file__ for m in mods.values() if getattr(m, "__file__", None)})
    return {"ready": len(mods), "names": sorted({k.split(".")[0] for k in mods}), "files": files, "env": env_change(base)}


# ---------------------------------------------------------------- one connection
def send(c: socket.socket, **msg) -> None:
    try:
        c.sendall((json.dumps(msg) + "\n").encode())
    except OSError:
        pass


def receive(c: socket.socket) -> tuple:
    """The request and its file descriptors."""
    fds, data = array.array("i"), b""
    while not data.endswith(b"\n"):
        d, anc, _, _ = c.recvmsg(1 << 16, socket.CMSG_SPACE(16 * fds.itemsize))
        for level, kind, raw in anc:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                fds.frombytes(raw[:len(raw) - len(raw) % fds.itemsize])
        if not d:
            raise OSError("the request was cut")
        data += d
    return json.loads(data), list(fds)


class Forks:
    """Answers requests until its owner goes away. The only code that runs in the open process after it is ready."""

    def __init__(self, listener: socket.socket, life: int | None = None):
        self.listener, self.life, self.kids = listener, life, {}

    def next(self) -> tuple | None:
        """Blocks. In a fork: (request, fds, connection). Never returns in the open process itself."""
        while True:
            watch = [self.listener] + list(self.kids.values()) + ([self.life] if self.life is not None else [])
            ready, _, _ = select.select(watch, [], [], 0.05 if self.kids else 1.0)
            while self.kids:
                try:
                    pid, st = os.waitpid(-1, os.WNOHANG)
                except ChildProcessError:
                    break
                if not pid:
                    break
                c = self.kids.pop(pid, None)
                if c is not None:
                    send(c, rc=-os.WTERMSIG(st) if os.WIFSIGNALED(st) else os.WEXITSTATUS(st)); c.close()
            for r in ready:
                if r is self.listener:
                    got = self.fork()
                    if got:
                        return got
                elif r == self.life:
                    if not os.read(r, 1):
                        self.end()
                else:
                    self.hung_up(r)
            if self.life is None and os.getppid() == 1:
                self.end()                      # a kept start whose parent is gone

    def fork(self) -> tuple | None:
        c, _ = self.listener.accept()
        try:
            c.settimeout(10); req, fds = receive(c); c.settimeout(None)
        except (OSError, ValueError):
            c.close(); return None
        pid = os.fork()
        if pid == 0:
            for k in self.kids.values():
                k.close()
            self.kids = {}
            if self.life is not None:
                os.close(self.life)
            self.listener.close()
            send(c, pid=os.getpid())
            return req, fds, c
        for f in fds:
            os.close(f)
        self.kids[pid] = c
        return None

    def hung_up(self, c: socket.socket) -> None:
        for pid, k in list(self.kids.items()):
            if k is c:
                try:
                    if c.recv(1):
                        return
                except OSError:
                    pass
                self.kill(pid)

    @staticmethod
    def kill(pid: int) -> None:
        for f in (os.killpg, os.kill):
            try:
                f(pid, signal.SIGKILL)
            except OSError:
                pass

    def end(self) -> None:
        for pid in list(self.kids):
            self.kill(pid)
        os._exit(0)


# ---------------------------------------------------------------- in a fork
def enter(req: dict, fds: list) -> dict:
    """Into the session's namespaces and root, with its output files. Returns the named descriptors left over."""
    import namespaces
    os.setsid()
    got = dict(zip(req["fds"], fds))
    for n in ("user", "net", "mnt"):            # the user namespace first: it gives the right to enter the others
        if n in got:
            namespaces._setns(got[n]); os.close(got.pop(n))
    if req.get("root"):
        os.chroot(req["root"])
    os.chdir(req.get("cwd") or "/")
    null = os.open("/dev/null", os.O_RDONLY)
    if null != 0:
        os.dup2(null, 0); os.close(null)
    log = got.pop("log")
    os.dup2(log, 1); os.dup2(log, 2); os.close(log)
    return got


class Rng:
    """The global generators of `random` and numpy."""

    @staticmethod
    def states() -> list:
        import random
        np = sys.modules.get("numpy.random")
        return [random.getstate(), None if np is None else [x.tobytes() if hasattr(x, "tobytes") else x for x in np.get_state()]]

    @staticmethod
    def renew(python: bool = True, numpy: bool = True) -> None:
        """Seeded from the system, as in a new process."""
        import random
        np = sys.modules.get("numpy.random")
        if python:
            random.seed()
        if numpy and np is not None:
            np.seed()


def run_main(kind: str, target: str, args: list) -> None:
    """What `python target args` (kind "file") or `python -m target args` (kind "module") does, in this process."""
    import builtins, types
    main = types.ModuleType("__main__")
    main.__builtins__ = builtins
    sys.modules["__main__"] = main
    sys.path_importer_cache.clear()             # the session's root has directories the open process did not see
    importlib.invalidate_caches()
    if kind == "module":
        import runpy
        sys.argv = [target] + args; sys.path[:] = [os.getcwd()] + PLAIN_PATH
        runpy._run_module_as_main(target)
        return
    from importlib.machinery import SourceFileLoader
    main.__file__, main.__cached__, main.__loader__ = target, None, SourceFileLoader("__main__", target)
    sys.argv = [target] + args; sys.path[:] = [os.path.dirname(os.path.abspath(target))] + PLAIN_PATH
    with open(target, "rb") as f:
        code = compile(f.read(), target, "exec", dont_inherit=True)
    exec(code, main.__dict__)


def leave(run) -> None:
    """Run it and end the process as Python would."""
    import atexit
    rc = 0
    try:
        run()
    except SystemExit as e:
        rc = 0 if e.code is None else e.code if isinstance(e.code, int) else 1
        if not (e.code is None or isinstance(e.code, int)):
            print(e.code, file=sys.stderr)
    except BaseException:  # noqa: BLE001
        sys.excepthook(*sys.exc_info()); rc = 1
    for f in (getattr(threading, "_shutdown", None), atexit._run_exitfuncs):
        try:
            f and f()
        except BaseException:  # noqa: BLE001
            sys.excepthook(*sys.exc_info())
    for s in (sys.stdout, sys.stderr):
        try:
            s.flush()
        except Exception:  # noqa: BLE001
            pass
    os._exit(rc & 0xFF)


class Start:
    """A server on its way to its kept start: stops it at the first call that a fork could not copy."""
    GL = {"OpenGL.EGL": ("eglCreateContext", "eglInitialize"), "OpenGL.osmesa": ("OSMesaCreateContext", "OSMesaCreateContextExt", "OSMesaCreateContextAttribs"),
          "glfw": ("init", "create_window"), "torch.cuda": ("_lazy_init",)}

    def __init__(self, listener: socket.socket, conn: socket.socket, own_root: bool):
        self.own_root = own_root                # else /dev/shm is everybody's
        self.listener, self.conn, self.done, self.timer, self.undo = listener, conn, False, None, []
        self.rng, self.entropy = Rng.states(), Entropy()
        self.entropy.look(); self.entropy.globals()
        later, cancel = faulthandler.dump_traceback_later, faulthandler.cancel_dump_traceback_later

        def dump_traceback_later(*a, **k):
            self.timer = (a, k); return later(*a, **k)

        def cancel_dump_traceback_later():
            cancel(); self.timer = None; self.hold("the scene is built")
        self.cancel, self.later = cancel, later
        self.put(faulthandler, "dump_traceback_later", dump_traceback_later)
        self.put(faulthandler, "cancel_dump_traceback_later", cancel_dump_traceback_later)
        import socketserver, subprocess
        self.before(socketserver.BaseServer, "__init__", "its server")
        if "asyncio" in sys.modules:
            self.everywhere(sys.modules["asyncio"].new_event_loop, "an event loop")
        listen = socket.socket.listen

        def listening(s, *a):                   # a server made some other way: never past this, whoever waits for the start
            if s.family != socket.AF_UNIX:
                self.hold("it listens")
            return listen(s, *a)
        self.put(socket.socket, "listen", listening)
        self.before(threading.Thread, "start", "a thread")
        self.before(subprocess.Popen, "__init__", "a subprocess")
        for mod, names in self.GL.items():
            m = sys.modules.get(mod)
            for n in names if m is not None else ():
                if callable(getattr(m, n, None)):
                    self.everywhere(getattr(m, n), mod + "." + n)

    def put(self, where, name: str, value) -> None:
        self.undo.append((where, name, getattr(where, name))); setattr(where, name, value)

    def before(self, where, name: str, why: str) -> None:
        real = getattr(where, name)

        def first(*a, **k):
            self.hold(why)
            return real(*a, **k)
        self.put(where, name, first)

    def everywhere(self, real, why: str) -> None:
        """`from X import f` copies the name: replace it in every loaded module."""
        def first(*a, **k):
            self.hold(why)
            return real(*a, **k)
        for m in list(sys.modules.values()):
            for k, v in list(getattr(m, "__dict__", {}).items()):
                if v is real:
                    self.put(m, k, first)

    def open_files(self) -> list:
        """(descriptor, path, flags, position, inheritable) of the files the server has open, to open them again in a session."""
        out, own = [], {0, 1, 2, self.listener.fileno(), self.conn.fileno()}
        for f in os.listdir("/proc/self/fd"):
            try:
                fd = int(f); link = os.readlink("/proc/self/fd/" + f)
            except OSError:
                continue                        # the listing's own descriptor
            if fd in own or link.startswith(("/dev/null", "/dev/zero", "/dev/urandom", "/dev/random")):
                continue
            if not os.path.isfile(link) and not os.path.isdir(link):
                raise RuntimeError("an open %s" % link.split("[")[0].rstrip(":"))
            with open("/proc/self/fdinfo/" + f) as info:
                kv = dict(x.split(":", 1) for x in info.read().splitlines()[:2])
            out.append((fd, link, int(kv["flags"], 8) & ~(os.O_CREAT | os.O_EXCL | os.O_TRUNC | os.O_CLOEXEC), int(kv["pos"]), os.get_inheritable(fd)))
        return out

    def random_start(self) -> str | None:
        """The server drew numbers for its start that a new process would draw anew."""
        now = Rng.states()
        if self.entropy.count:
            return "a generator seeded from the system at " + self.entropy.at
        for i, seeded in enumerate((self.entropy.py, self.entropy.np)):
            if now[i] != self.rng[i] and self.rng[i] is not None and not seeded:
                return "numbers drawn from an unseeded generator"
        return None

    def hold(self, why: str) -> None:
        if self.done or threading.current_thread() is not threading.main_thread():
            return
        self.done = True
        for where, name, value in reversed(self.undo):
            setattr(where, name, value)
        self.entropy.end()
        timer = self.timer
        if timer:
            self.cancel()                       # its C thread would not be copied; armed again in the session
        for s in (sys.stdout, sys.stderr):
            s.flush()
        try:
            files = self.open_files()
            bad = problem() or self.random_start() or ("files in /dev/shm" if self.own_root and os.listdir("/dev/shm") else None)
        except (RuntimeError, OSError) as exc:
            bad = str(exc)
        if bad:
            send(self.conn, refused="%s (before %s)" % (bad, why)); os._exit(0)
        import random
        rng, pid, (py, np) = random.getstate(), os.getpid(), (self.entropy.py, self.entropy.np)
        gc.collect(); gc.freeze()
        send(self.conn, held=why)
        req, fds, c = Forks(self.listener).next()
        # from here on: a session
        self.conn.close()
        try:
            for f in enter(req, fds).values():
                os.close(f)
            for fd, path, flags, pos, inherit in files:
                new = os.open(path, flags)
                if os.path.isfile(path):
                    os.lseek(new, pos, os.SEEK_SET)
                if new != fd:
                    os.dup2(new, fd, inherit); os.close(new)
            Rng.renew(python=not py, numpy=not np)
            if py:
                random.setstate(rng)            # Python seeds it at every fork
            own_record(pid)
        except BaseException as exc:  # noqa: BLE001
            send(c, failed=repr(exc)); os._exit(1)
        send(c, entered=True)
        os.set_inheritable(c.fileno(), False)
        self.conn = c                           # stays open: its end says that this process is gone
        if timer:
            self.later(*timer[0], **timer[1])


def own_record(old: int) -> None:
    """The kept start wrote its process id into the record; the collect hook signals the process named there."""
    data = os.environ.get("RCB_DATA") or "/data"
    p = os.path.join(data, "startups.jsonl")
    if os.path.isfile(p):
        rows = [json.loads(x) for x in open(p) if x.strip()]
        for r in rows:
            if r.get("pid") == old:
                r.update(pid=os.getpid(), ts=time.time())
        with open(p, "w") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)
    p = os.path.join(data, "server.pid")
    if os.path.isfile(p) and open(p).read().strip() == str(old):
        with open(p, "w") as f:
            f.write(str(os.getpid()))


def session(req: dict, fds: list, conn: socket.socket, change: dict) -> None:
    """In a fork of a process with loaded libraries: run the request's server."""
    try:
        extra = enter(req, fds)
        os.environ.clear(); os.environ.update(req["env"])
        for k, v in change.items():             # what loading the libraries set
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        Rng.renew()
        for s in (sys.stdout, sys.stderr):
            s.reconfigure(write_through=True)
        if "record" in extra:
            Recorder(extra["record"])
        if "listen" in extra:
            Start(socket.socket(fileno=extra["listen"]), conn, bool(req.get("root")))
    except BaseException as exc:  # noqa: BLE001
        send(conn, failed=repr(exc)); os._exit(1)
    os.set_inheritable(conn.fileno(), False)
    send(conn, entered=True)
    leave(lambda: run_main(req["kind"], req["target"], req["args"]))


def record(argv: list) -> None:
    """The first session of an environment: a new process, with the list of its libraries written to a descriptor."""
    fd, server = int(argv[0]), json.loads(argv[1])
    os.set_inheritable(fd, False)
    Recorder(fd)
    leave(lambda: run_main(server["kind"], server["target"], server["args"]))


def main() -> None:
    if sys.argv[1] == "--record":
        return record(sys.argv[2:])
    sock, plan_file = sys.argv[1], sys.argv[2]
    p = json.load(open(plan_file))
    sys.path.insert(1, HERE)
    import namespaces  # noqa: F401  # needed in the fork, where this directory is out of reach
    import atexit, random, runpy, subprocess, types  # noqa: F401, E401
    out = os.dup(1); os.dup2(2, 1)
    del sys.path[1]
    r = load(p["imports"], p["skip"])
    if "bad" not in r:
        why = problem()
        if why:
            r = {"failed": why}
    os.write(out, (json.dumps(r) + "\n").encode()); os.close(out)
    if "ready" not in r:
        os._exit(3)
    gc.collect(); gc.freeze()
    s = socket.socket(socket.AF_UNIX)
    s.bind(sock + ".new"); os.chmod(sock + ".new", 0o600); s.listen(64)
    os.rename(sock + ".new", sock)              # who sees it can connect
    req, fds, conn = Forks(s, life=0).next()
    session(req, fds, conn, r["env"])


if __name__ == "__main__":
    main()
