#!/usr/bin/env python3
"""Sessions forked from a process that stays open (inside/warm.py, inside/open_sims.py), without an engine: a fork behaves as
`python server.py` does, random numbers included; what can't be copied is refused; which commands and files are known."""
import array, json, os, shutil, signal, socket, subprocess, sys, tempfile, textwrap, time, types, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from example import HERE  # noqa: E402
import open_sims  # noqa: E402

WARM = HERE / "inside/warm.py"


class Conn:
    def __init__(self, sock: str, req: dict, fds: dict):
        self.c, self.buf = socket.socket(socket.AF_UNIX), b""
        self.c.settimeout(30); self.c.connect(sock)
        self.c.sendmsg([(json.dumps({**req, "fds": list(fds)}) + "\n").encode()], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", fds.values()))])

    def read(self) -> dict:
        while b"\n" not in self.buf:
            d = self.c.recv(65536)
            if not d:
                return {}
            self.buf += d
        line, self.buf = self.buf.split(b"\n", 1)
        return json.loads(line)


class Fork(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d, True)
        self.lib = self.d / "lib"; self.lib.mkdir()
        self.env = {"PATH": os.environ["PATH"], "PYTHONPATH": str(self.lib), "PYTHONDONTWRITEBYTECODE": "1", "OPENBLAS_NUM_THREADS": "2", "HOME": str(self.d)}

    def server(self, text: str) -> str:
        p = self.d / "server.py"; p.write_text(textwrap.dedent(text)); return str(p)

    def plain(self, server: str, name: str = "plain", **env) -> tuple:
        data = self.d / name; data.mkdir()
        p = subprocess.run([sys.executable, server], env={**self.env, "RCB_DATA": str(data), **env}, cwd=self.d, capture_output=True, text=True, timeout=60)
        return p.returncode, p.stdout, p.stderr, data

    def learn(self, server: str) -> list:
        """The first session: its libraries, as worker.py has them written down."""
        data = self.d / "first"; data.mkdir()
        rec = self.d / "rec.jsonl"
        with open(WARM, "rb") as src, open(rec, "ab") as out:
            f = (src.fileno(), out.fileno())
            p = subprocess.run([sys.executable, "-u", f"/proc/self/fd/{f[0]}", "--record", str(f[1]), json.dumps({"kind": "file", "target": server, "args": []})],
                               env={**self.env, "RCB_DATA": str(data)}, cwd=self.d, pass_fds=f, capture_output=True, text=True, timeout=60)
        self.first = p
        return [json.loads(x) for x in rec.read_text().splitlines()]

    def open(self, plan: list, skip=()) -> dict:
        sock = str(self.d / f"w{time.time_ns()}.sock"); pf = self.d / "plan"; pf.write_text(json.dumps({"imports": plan, "skip": list(skip)}))
        p = subprocess.Popen([sys.executable, "-u", str(WARM), sock, str(pf)], env=self.env, cwd=self.d, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdin.close(), p.stdout.close(), p.stderr.close()))
        r = json.loads(p.stdout.readline())
        for _ in range(200):
            if os.path.exists(sock) or "ready" not in r:
                break
            time.sleep(.01)
        return {**r, "sock": sock, "proc": p}

    def fork(self, sock: str, server: str, name: str, hold: str | None = None, **env):
        data = self.d / name; data.mkdir(exist_ok=True)
        fds = {"log": os.open(data / "log", os.O_WRONLY | os.O_CREAT | os.O_APPEND)}
        if hold:
            s = socket.socket(socket.AF_UNIX); s.bind(hold); s.listen(8); fds["listen"] = s.detach()
        cur = self.d / "cur"; cur.unlink(missing_ok=True); cur.symlink_to(data)           # one path for every session's record, as /data is
        c = Conn(sock, {"env": {**self.env, "RCB_DATA": str(cur), **env}, "cwd": str(self.d), "kind": "file", "target": server, "args": []}, fds)
        self.addCleanup(c.c.close)
        for f in fds.values():
            os.close(f)
        c.pid = c.read()["pid"]; c.data = data
        c.log = lambda: (data / "log").read_text()
        return c

    # ---- as a new process
    def test_a_fork_is_as_python_runs_it(self):
        srv = self.server("""
            import sys, os, json, threading, atexit
            import numpy as np
            atexit.register(lambda: print("exit", flush=True))
            print(json.dumps([__name__, sys.argv, sys.path, __file__, sorted(k for k in os.environ if k.startswith("RCB")), len(os.listdir("/proc/self/task")) > 0,
                              float(np.dot(np.ones(4), np.ones(4))), os.getcwd(), sys.modules["__main__"].__dict__ is globals(), "Recorder" in globals()]))
            t = threading.Thread(target=lambda: print("thread")); t.start()
            sys.exit(7)
            """)
        plan = self.learn(srv)
        self.assertIn("numpy", [r["n"] for r in plan])
        w = self.open(plan)
        self.assertIn("numpy", w["names"])
        c = self.fork(w["sock"], srv, "a")
        self.assertEqual((c.read(), c.read()), ({"entered": True}, {"rc": 7}))
        rc, out, _, _ = self.plain(srv)
        self.assertEqual((rc, out), (7, c.log())); self.assertEqual((self.first.returncode, self.first.stdout), (7, out))

    def test_an_error_and_a_kill(self):
        w = self.open([])
        c = self.fork(w["sock"], self.server("raise ValueError('x')"), "a"); c.read()
        self.assertEqual(c.read(), {"rc": 1}); self.assertTrue(c.log().endswith("ValueError: x\n"))
        srv = self.server("import time\nprint('up', flush=True)\ntime.sleep(60)")
        c = self.fork(w["sock"], srv, "b"); c.read(); os.kill(c.pid, signal.SIGKILL)
        self.assertEqual(c.read(), {"rc": -9})
        c = self.fork(w["sock"], srv, "c"); c.read(); c.c.shutdown(socket.SHUT_RDWR); c.c.close()          # its worker is gone: so is the fork
        for _ in range(100):
            if not os.path.exists(f"/proc/{c.pid}"):
                break
            time.sleep(.05)
        self.assertFalse(os.path.exists(f"/proc/{c.pid}"))

    # ---- random numbers
    DRAWS = """
        import random, uuid, os, json
        import numpy as np
        free = [random.random(), float(np.random.rand()), float(np.random.default_rng().random()), str(uuid.uuid4()), os.urandom(4).hex(), random.Random().random()]
        random.seed(3); np.random.seed(4)
        print(json.dumps([free, [random.random(), float(np.random.rand()), float(np.random.default_rng(5).random())]]))
        """

    def test_unseeded_numbers_differ_and_seeded_ones_do_not(self):
        srv = self.server(self.DRAWS); w = self.open(self.learn(srv))
        rows = []
        for n in "abc":
            c = self.fork(w["sock"], srv, n); c.read(); self.assertEqual(c.read(), {"rc": 0}); rows.append(json.loads(c.log()))
        rows.append(json.loads(self.plain(srv)[1]))
        for i in range(6):
            self.assertEqual(len({str(r[0][i]) for r in rows}), 4, f"draw {i}")
        self.assertEqual(len({str(r[1]) for r in rows}), 1)

    def start(self, w: dict, srv: str, name: str = "start") -> tuple:
        hold = str(self.d / f"{name}.sock")
        c = self.fork(w["sock"], srv, name, hold=hold); self.assertEqual(c.read(), {"entered": True})
        return c.read(), hold, c

    def test_random_numbers_after_a_kept_start(self):
        """Seeded by the server: they go on where a new process would be. Not seeded: new ones in every session."""
        srv = self.server("""
            import faulthandler, random, json
            import numpy as np
            legacy = np.random.RandomState(6); assert isinstance(legacy, np.random.RandomState) and type(legacy).__name__ == "RandomState"
            random.seed(3); rng = np.random.default_rng(5); a = [random.random(), float(rng.random())]
            faulthandler.cancel_dump_traceback_later()
            print(json.dumps([a + [random.random(), float(rng.random()), float(legacy.rand()), str(np.random.RandomState)], [float(np.random.rand())]]))
            """)
        w = self.open(self.learn(srv)); r, hold, _ = self.start(w, srv)
        self.assertEqual(r, {"held": "the scene is built"})
        rows = []
        for n in "abc":
            c = self.fork(hold, srv, n); self.assertEqual((c.read(), c.read()), ({"entered": True}, {"rc": 0})); rows.append(json.loads(c.log()))
        rows.append(json.loads(self.plain(srv)[1]))
        self.assertEqual(len({str(r[0]) for r in rows}), 1); self.assertEqual(len({str(r[1]) for r in rows}), 4)

    def test_a_random_start_is_refused(self):
        for i, (line, why) in enumerate((("np.random.rand()", "unseeded"), ("random.random()", "unseeded"), ("g = np.random.default_rng()", "seeded from the system"),
                                         ("g = random.Random()", "seeded from the system"), ("g = np.random.RandomState()", "server.py:3"))):
            srv = self.server(f"import faulthandler, random\nimport numpy as np\n{line}\nfaulthandler.cancel_dump_traceback_later()\nprint('ran')")
            if not i:
                w = self.open(self.learn(srv))
            r, _, c = self.start(w, srv, f"s{i}")
            self.assertIn(why, r.get("refused", ""), line); self.assertEqual(c.read(), {"rc": 0})
            self.assertNotIn("ran", c.log())

    # ---- a kept start
    def test_a_session_from_a_kept_start_has_its_own_files_and_id(self):
        srv = self.server("""
            import faulthandler, fcntl, json, os, sysconfig, threading
            def open_files():
                return {int(x): os.readlink("/proc/self/fd/" + x) for x in os.listdir("/proc/self/fd")
                        if int(x) > 2 and os.path.islink("/proc/self/fd/" + x)}

            # Without getrandom, CPython caches a read-only fd when warm.py imports random.
            cached = None
            if sysconfig.get_config_var("HAVE_GETRANDOM") == sysconfig.get_config_var("HAVE_GETRANDOM_SYSCALL") == 0:
                cached = next((fd for fd, path in open_files().items() if path == "/dev/urandom"), None)
            D = os.environ["RCB_DATA"]
            faulthandler.dump_traceback_later(50, exit=True)
            with open(D + "/startups.jsonl", "a") as f: f.write(json.dumps({"ts": 1, "pid": os.getpid()}) + "\\n")
            built = object(); f = open(D + "/../notes", "a"); f.write("one\\n"); f.flush()
            t = threading.Thread(target=lambda: None); t.start()                 # held before this
            files = open_files()
            if files.get(cached) == "/dev/urandom" and fcntl.fcntl(cached, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY:
                del files[cached]
            print(json.dumps([json.loads(open(D + "/startups.jsonl").read())["pid"] == os.getpid(), sorted(files.values())]))
            """)
        w = self.open(self.learn(srv)); r, hold, _ = self.start(w, srv)
        self.assertEqual(r, {"held": "a thread"})
        out = []
        for n in "ab":
            shutil.copytree(self.d / "start", self.d / n)                         # as worker.py gives a session the start's files
            c = self.fork(hold, srv, n); self.assertEqual((c.read(), c.read()), ({"entered": True}, {"rc": 0}))
            out.append(json.loads(c.log()))
        self.assertTrue(all(x[0] for x in out)); self.assertTrue(all(x[1] == [str(self.d / "notes")] for x in out), out)

    def test_a_plain_server_is_held_before_its_port(self):
        for i, (text, want) in enumerate((("from http.server import HTTPServer, BaseHTTPRequestHandler\nprint('up')\nHTTPServer(('127.0.0.1', 0), BaseHTTPRequestHandler)", {"held": "its server"}),
                                          ("import asyncio\nasyncio.run(asyncio.sleep(0))", {"held": "an event loop"}),
                                          ("import socket\ns = socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(1)", {"refused": "an open socket (before it listens)"}))):
            srv = self.server(text); w = self.open(self.learn(srv) if i == 1 else [])
            r, hold, c = self.start(w, srv, f"s{i}")
            self.assertEqual(r, want)
            if "held" in r:
                f = self.fork(hold, srv, f"f{i}"); self.assertEqual((f.read(), f.read()), ({"entered": True}, {"rc": 0}), f.log())

    def test_what_has_no_kept_start(self):
        for i, (line, why) in enumerate((("import os; p = os.pipe()", "an open pipe"), ("import socket; s = socket.socket()", "an open socket"),
                                         ("import mmap; m = mmap.mmap(-1, 4096)", "writable shared memory"), ("import tempfile; f = tempfile.TemporaryFile()", "an open /"))):
            srv = self.server(f"import faulthandler\n{line}\nfaulthandler.cancel_dump_traceback_later()")
            if not i:
                w = self.open([])
            r, _, c = self.start(w, srv, f"s{i}")
            self.assertIn(why, r.get("refused", str(r))); c.read()

    # ---- which libraries
    def test_libraries_that_stay_out(self):
        (self.lib / "reads_task.py").write_text("import os\nX = os.environ.get('RCB_TASK')\n")
        (self.lib / "draws.py").write_text("import random\nR = random.Random()\n")
        (self.lib / "late.py").write_text("import os\nX = os.environ.get('MODE')\n")
        (self.lib / "good.py").write_text("X = 1\n")
        (self.d / "own.py").write_text("X = 1\n")
        srv = self.server("import good, own, reads_task, draws, os\nos.environ['MODE'] = '1'\nimport late\nprint(late.X)")
        plan = [r for r in self.learn(srv)]
        self.assertEqual([r["n"] for r in plan if r["n"] in ("good", "own", "reads_task", "draws", "late")], ["good", "own", "reads_task", "draws", "late"])
        (self.d / "own.py").rename(self.d / "elsewhere.py")                         # a task's file is not in the environment
        skip = []
        for _ in range(4):
            w = self.open(plan, skip)
            if "ready" in w:
                break
            skip.append(w["bad"])
        self.assertEqual(sorted(skip), ["draws", "reads_task"])
        self.assertEqual({"good", "own", "late", "draws", "reads_task"} & set(w["names"]), {"good"})


class Known(unittest.TestCase):
    def test_start_commands(self):
        ok = lambda c, env=None, root="": open_sims.server_of(c, env or {}, root)  # noqa: E731
        self.assertEqual({k: ok(["python", "-u", "/srv/server.py", "--x"])[k] for k in ("kind", "target", "args", "logged")},
                         {"kind": "file", "target": "/srv/server.py", "args": ["--x"], "logged": False})
        self.assertEqual(ok(["python3", "-m", "a.b", "1"])["target"], "a.b")
        first = ok(["sh", "-c", 'python prepare.py "$1" && exec "$@"', "sh", "python", "/srv/server.py"])
        self.assertEqual((first["target"], first["first"][-1]), ("/srv/server.py", "true"))
        for c in (["bash", "-c", "x"], ["python", "relative.py"], ["node", "x.js"], None, ["sh", "/srv/run.sh"]):
            self.assertIsNone(ok(c), c)
        with tempfile.TemporaryDirectory() as d:                    # a run.sh is only known by its content
            os.makedirs(d + "/srv"); (Path(d) / "srv/run.sh").write_text("exec something\n")
            self.assertIsNone(ok(["sh", "/srv/run.sh"], root=d))

    def test_names_of_a_tasks_own_files(self):
        with tempfile.TemporaryDirectory() as d:
            for p in ("srv/server.py", "srv/rfo/__init__.py", "srv/rfo/task.py", "srv/x/env/a.py"):
                (Path(d) / p).parent.mkdir(parents=True, exist_ok=True); (Path(d) / p).write_text("")
            paths, names = open_sims.own_names([d])
            self.assertEqual(names, {"server", "rfo", "a"}); self.assertIn("/srv/rfo/task.py", paths)


class Died(unittest.TestCase):
    """Out of memory, say: an open process or a kept start that is gone is made again, and its worker ended."""

    def test_a_kept_start(self):
        with tempfile.TemporaryDirectory() as d:
            gone, made = [], []
            o = open_sims.OpenSims(types.SimpleNamespace(kill=gone.append), d, {})

            def make(s, *_):
                p = subprocess.Popen(["sleep", "60"]); self.addCleanup(lambda: (p.kill(), p.wait())); made.append(p)
                s.pid, s.born, s.state = p.pid, open_sims.born(p.pid), "ready"
                s.proc, s.worker, s.sock = types.SimpleNamespace(poll=lambda: None), f"w{len(made)}", os.path.join(d, f"s{len(made)}", "x")
            o.make = make
            a, _ = o.start({"start_key": "k"}, {}, {}); b, _ = o.start({"start_key": "k"}, {}, {})
            self.assertIs(a, b); self.assertEqual((len(made), gone), (1, []))
            made[0].kill()                                                      # not waited for: its exit code stays, as in the container
            for _ in range(200):
                if not open_sims.born(made[0].pid):
                    break
                time.sleep(.01)
            c, why = o.start({"start_key": "k"}, {}, {})
            self.assertIsNot(c, a); self.assertEqual((c.state, why, len(made), gone), ("ready", "", 2, ["w1"]))

    def test_an_open_process(self):
        with tempfile.TemporaryDirectory() as d:
            srv = Path(d) / "layer/srv"; srv.mkdir(parents=True); (srv / "server.py").write_text("")
            o = open_sims.OpenSims(types.SimpleNamespace(a=types.SimpleNamespace(ns="auto")), d, {"runtime": {"private": True}})
            b = {"reuse": "imports", "layers": [str(Path(d) / "layer")], "command": ["python", "/srv/server.py"], "env": {}}
            self.assertTrue(o.ways(b)["record"])
            x = next(iter(o.imports.values())); x.state, x.info, x.sock = "ready", {"names": [], "files": []}, "s"
            x.proc = types.SimpleNamespace(poll=lambda: None, returncode=None); self.assertEqual([w["level"] for w in o.ways(b)["ways"]], ["imports"])
            x.proc = types.SimpleNamespace(poll=lambda: -9, returncode=-9)
            r = o.ways(b); self.assertEqual(r["ways"], []); self.assertTrue(r["record"])


class Limits(unittest.TestCase):
    def test_the_least_used_start_goes(self):
        gone = []
        with tempfile.TemporaryDirectory() as d:
            o = open_sims.OpenSims(types.SimpleNamespace(kill=lambda w: gone.append(w)), d, {"capacity": {"keep_starts": 2, "keep_mb": 100}})

            def add(k, mb, last, users=0):
                s = open_sims.Open(k); s.state, s.mb, s.last, s.users, s.worker, s.sock = "ready", mb, last, users, k, f"{d}/{k}/s"; o.starts[k] = s; return s
            add("a", 10, 1, users=1); add("b", 10, 2); add("c", 10, 3); o.trim(add("d", 10, 4))
            self.assertEqual((gone, sorted(o.starts)), (["b", "c"], ["a", "d"]))         # a has a session, d is the newest
            o.trim(add("e", 95, 5))
            self.assertEqual(sorted(o.starts), ["a", "e"])                               # over 100 MB, but nothing left that may go


if __name__ == "__main__":
    unittest.main()
