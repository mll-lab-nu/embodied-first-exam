#!/usr/bin/env python3
"""Broker, session daemon and worker without a simulator or a container:

- the collect hook during a start is infra or the session's verdict, never "the agent did not start";
- without namespaces no two workers get the same port; a failed namespace set-up leaves the process where it was;
- the container gets the per-session caps times its sessions;
- an idle worker goes to one session, the worker slots are never exceeded, nothing of a failed open is kept, a closed session is not resumed;
- a long socket path leaves no open descriptor; a collect command that times out leaves no process."""
import contextlib, json, os, shutil, socket, subprocess, sys, tempfile, threading, time, types, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from example import HERE, module  # noqa: E402
import namespaces, sessiond, uds, worker  # noqa: E402

broker = module("broker")


class Proxy(unittest.TestCase):
    """inside/proxy.py between an agent that waits for an answer and a session that dies."""
    def ask(self, session, then=None):
        """What the agent gets for a long request, and after how long."""
        import asyncio
        import proxy
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True)

        async def go():
            up = await asyncio.start_unix_server(session, os.path.join(d, "rcb.sock")); srv = await asyncio.start_server(proxy.handle, "127.0.0.1", 0)
            r, w = await asyncio.open_connection(*srv.sockets[0].getsockname()); t0 = time.time()
            w.write(b"POST /submit HTTP/1.1\r\nContent-Length: 300000\r\n\r\n" + b"x" * 300000)
            if then:
                asyncio.get_running_loop().call_later(.3, then, proxy)
            try:
                got = await asyncio.wait_for(r.read(), 10)
            except ConnectionError:
                got = b""
            took = time.time() - t0; w.close(); srv.close(); up.close()
            for _ in range(100):
                if proxy.OPEN:
                    await asyncio.sleep(.05)
            self.assertEqual(proxy.OPEN, set())
            return got, took
        with mock.patch.dict(proxy.START, {"started": True, "dir": d}, clear=True):
            return asyncio.run(go())

    def test_it_dies_with_a_request_half_read(self):
        async def dies(r, w):
            await r.readexactly(10); w.transport.abort()
        got, s = self.ask(dies); self.assertEqual(got, b""); self.assertLess(s, 5)

    def test_it_is_lost_while_the_agent_waits(self):
        async def silent(r, w):
            await r.read()
        got, s = self.ask(silent, lambda proxy: proxy.lost("simulator_lost")); self.assertEqual(got, b""); self.assertLess(s, 5)

    def test_an_answer_before_the_request_is_read(self):
        async def early(r, w):
            await r.readexactly(10); w.write(b"HTTP/1.0 413 Too Large\r\n\r\nno"); await w.drain(); w.write_eof(); await r.read()
        self.assertTrue(self.ask(early)[0].endswith(b"no"))


class Finalize(unittest.TestCase):
    """broker.Broker: the collect hook arrives while the first request still waits for the session."""
    def setUp(self):
        self.dir = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.dir, True)
        self.b = broker.Broker(types.SimpleNamespace(state=self.dir, engine="local", max_instances=1, hb_ttl=90))
        self.gate, self.opening, self.calls = threading.Event(), threading.Event(), []
        inst = types.SimpleNamespace(sock="inst", pending=0, last_active=0, ready=threading.Event(), error=None, iid="i", spec={}, started_at=0)
        inst.ready.set()
        self.b.choose = lambda *a: (inst, False)
        self.t = {"tid": "t", "dir": self.dir, "cfg_dir": self.dir, "state": "leased", "lock": threading.Lock(), "session": {"spec": "s", "config_key": "c"}, "parent": "p"}
        self.enterContext(mock.patch.object(broker.uds, "call", self.call))

    def call(self, sock, method, url, body=None, timeout=30):
        self.calls.append((method, url))
        if url == "/v1/sessions":
            self.opening.set(); self.gate.wait(20)
            return 201, {"level": "worker", "timings": {}}
        return 200, {}

    def start(self):
        out = []
        th = threading.Thread(target=lambda: out.append(self.b.start(self.t))); th.start()
        self.assertTrue(self.opening.wait(10), self.t)
        return th, out

    def test_a_container_that_is_gone(self):
        """Refused or missing: gone. Busy, starting or stopped by us: not."""
        i = broker.Instance("i-1", {"name": "s"}, self.dir); self.assertFalse(i.gone())                    # not up yet
        i.ready.set(); self.assertTrue(i.gone())
        s = socket.socket(socket.AF_UNIX); self.addCleanup(s.close); s.bind(i.sock); self.assertTrue(i.gone())
        s.listen(1); self.assertFalse(i.gone())                                                          # it need not answer
        s.close(); i.stopped = True; self.assertFalse(i.gone())

    def test_its_sessions_are_lost_and_the_next_gets_a_new_one(self):
        os.makedirs(os.path.join(self.dir, "specs")); json.dump({"name": "s"}, open(os.path.join(self.dir, "specs", "s.json"), "w"))
        b = broker.Broker(self.b.a); i = broker.Instance("s-1", {"name": "s"}, self.dir); i.ready.set(); b.instances["s"] = [i]
        os.makedirs(os.path.join(self.dir, "data")); final = os.path.join(self.dir, "data", "final.json"); json.dump({"success": True, "finalized": False}, open(final, "w"))
        self.t.update(state="live", inst=i, session={"spec": "s", "config_key": "c", "task": "x"}); b.trials["p"] = {"pool": True, "claims": {"a1": self.t}, "state": "leased"}
        new = object()
        with mock.patch.object(b, "start_instance", return_value=new):
            self.assertEqual(b.choose("s", "c"), (new, "image"))
        self.assertEqual((b.instances["s"], self.t["state"]), ([], "expired"))
        self.assertEqual(b._route_one(self.t, "POST", "/heartbeat", {}), (410, {"state": "expired", "why": "simulator_lost"}))
        self.assertEqual(b.finalize(self.t, {"timeout_s": 5})[0], 410)
        f = json.load(open(final)); self.assertEqual((f["success"], f["infra_error"], f["reason"]), (False, 1, "lease_expired: simulator_lost"))

    def test_waits_for_the_start_and_collects(self):
        th, out = self.start()
        threading.Timer(0.5, self.gate.set).start()
        code, _ = self.b.finalize(self.t, {"timeout_s": 20}); th.join()
        self.assertEqual((code, out[0][0]), (200, 200))
        self.assertIn(("POST", "/v1/sessions/t/finalize"), self.calls)

    def test_a_start_longer_than_the_hook_is_infra(self):
        th, out = self.start()
        code, r = self.b.finalize(self.t, {"timeout_s": 0.4})
        self.assertEqual((code, r["infra_error"]), (503, 1))
        self.gate.set(); th.join()
        self.assertEqual((out[0][0], self.t["state"]), (410, "closed"))
        self.assertTrue(any(m == "DELETE" for m, _ in self.calls), "the session that opened late is closed")

    def test_expired_during_the_start(self):
        th, out = self.start()
        self.t.update(state="expired", expired="lease_max"); t0 = time.time()
        self.assertEqual(self.b.finalize(self.t, {"timeout_s": 0.4})[0], 410)
        self.assertLess(time.time() - t0, 5)
        self.gate.set(); th.join()

    def test_no_request_is_the_agents(self):
        self.assertEqual(self.b.finalize(self.t, {"timeout_s": 5})[0], 409)

    def test_an_unreachable_instance_is_infra(self):
        with mock.patch.object(broker.uds, "call", side_effect=ConnectionRefusedError()):
            self.assertEqual(self.b.start(self.t)[0], 500)
            code, r = self.b.finalize(self.t, {"timeout_s": 5})
        self.assertEqual((code, r["infra_error"]), (503, 1))


class Record(unittest.TestCase):
    def test_new_or_reused_is_always_said(self):
        f = broker.process_of
        self.assertEqual([f({}), f({"forked": {"from": None, "why_not": "x"}, "level": "worker"}), f({"forked": {"from": "start"}, "sim": {"kept": False}}),
                          f({"forked": {"from": "app"}, "level": "config", "sim": {"kept": True}}), f({"level": "config", "sim": {"kept": False}})], ["new", "new", "start", "kept", "new"])


class Caps(unittest.TestCase):
    def test_per_session_caps_times_sessions(self):
        for m, workers in (({"cpus": 4, "memory_gb": 5, "pids": 1024}, 8), ({"cpus": 16, "memory_gb": 25, "pids": 2048}, 3)):
            a = broker.resource_caps({"resources": m}, workers, host_cpus=1000)
            caps = dict(zip(a[::2], a[1::2]))
            self.assertEqual(caps["--memory"], f"{m['memory_gb'] * workers * 1024}m")
            self.assertEqual(caps["--pids-limit"], str(m["pids"] * workers))
            self.assertEqual(float(caps["--cpus"]), m["cpus"] * workers)

    def test_cpus(self):
        s = {"resources": {"cpus": 16}}
        self.assertEqual(broker.resource_caps(s, 3, host_cpus=32), ["--cpus", "32"])
        self.assertEqual(broker.resource_caps(s, 3, cpus=8, host_cpus=32), ["--cpus", "8"])
        self.assertEqual(broker.resource_caps({}, 3, host_cpus=32), [])


class Code(unittest.TestCase):
    def test_what_containers_mount_outlives_the_checkout(self):
        with tempfile.TemporaryDirectory() as d:
            src = Path(d) / "src"; (src / "suites").mkdir(parents=True); (src / "a.py").write_text("1"); (src / "suites/b.py").write_text("2")
            one = Path(broker.kept_copy(d, str(src))); (src / "__pycache__").mkdir(); (src / "__pycache__/a.pyc").write_text("x")
            self.assertEqual(broker.kept_copy(d, str(src)), str(one))
            (src / "a.py").write_text("3"); two = Path(broker.kept_copy(d, str(src))); shutil.rmtree(src)
            self.assertEqual([(x / "a.py").read_text() + (x / "suites/b.py").read_text() for x in (one, two)], ["12", "32"])
            self.assertEqual(len(list((Path(d) / "code").iterdir())), 2)


class CacheMounts(unittest.TestCase):
    def test_one_volume_per_directory_and_version(self):
        spec = {"name": "x", "version": "1.2", "runtime": {"cache_volume": "/cache", "cache_dirs": ["/root/.nv", "/a/kit/cache"]}}
        self.assertEqual(broker.cache_mounts(spec), ["-v", "simshare-cache-x:/cache", "-v", "simshare-cache-x-1.2-nv:/root/.nv", "-v", "simshare-cache-x-1.2-cache:/a/kit/cache"])
        self.assertEqual(broker.cache_mounts({"name": "x"}), [])


class Namespaces(unittest.TestCase):
    def enter(self, **fail):
        """enter() with the kernel calls recorded; fail: {call name: the call numbers that fail}."""
        log, n = [], {}

        def f(name):
            def g(*a):
                n[name] = n.get(name, 0) + 1; log.append(name)
                if n[name] in fail.get(name, ()):
                    raise OSError(1, name)
            return g
        with contextlib.ExitStack() as st:
            for name in ("_unshare", "_setns", "_map_ids", "mount", "lo_up"):
                st.enter_context(mock.patch.object(namespaces, name, f(name)))
            fds = len(os.listdir("/proc/self/fd"))
            try:
                return namespaces.enter(net=True), log
            except OSError as exc:
                return exc, log
            finally:
                self.assertEqual(len(os.listdir("/proc/self/fd")), fds)

    def test_enter(self):
        self.assertEqual(self.enter()[0], "caps")
        self.assertEqual(self.enter(_unshare=[1])[0], "userns")
        r, log = self.enter(_unshare=[1, 2])
        self.assertIsNone(r); self.assertNotIn("_setns", log)

    def test_none_means_back_in_the_original_namespaces(self):
        r, log = self.enter(lo_up=[1], _unshare=[2])
        self.assertIsNone(r); self.assertEqual(log[-2:], ["_setns", "_setns"])

    def test_what_cannot_be_undone_raises(self):
        self.assertIsInstance(self.enter(lo_up=[1], _unshare=[2], _setns=[1])[0], OSError)
        self.assertIsInstance(self.enter(_unshare=[1], mount=[1])[0], OSError)

    def test_a_worker_without_namespaces_exits_unless_asked(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(worker.namespaces, "enter", return_value=None):
            p = os.path.join(d, "spec.json"); Path(p).write_text(json.dumps({"runtime": {}}))
            a = types.SimpleNamespace(spec=p, ns="auto", plugin=None, mode="fresh", wid="w", logdir=d)
            with self.assertRaises(SystemExit):
                worker.Worker(a, 1)


class InProcess(unittest.TestCase):
    def test_a_volume_starts_as_the_images_directory(self):
        """Isaac's images have links into /cache: with an empty volume they lead nowhere, and the simulator does not come up."""
        with tempfile.TemporaryDirectory() as d:
            image, home = Path(d, "cache"), Path(d, "home"); (image / "ov-cache/x").mkdir(parents=True); (image / "ov-cache/x/f").write_text("1"); (image / "l").symlink_to("ov-cache"); home.mkdir()
            vols = [Path(d, n) for n in ("one", "two")]
            for v in vols:
                v.mkdir(); worker.fill_volume(str(image), str(v))
                self.assertEqual((v / "ov-cache/x/f").read_text(), "1"); self.assertTrue((v / "l").is_symlink())
            (vols[0] / "ov-cache/x/f").write_text("2")                                    # a private copy each
            self.assertEqual([(p / "ov-cache/x/f").read_text() for p in (image, vols[1])], ["1", "1"])
            worker.fill_volume(str(image), str(vols[0])); self.assertEqual((vols[0] / "ov-cache/x/f").read_text(), "2", "what a session wrote stays")
            (e := Path(d, "e")).mkdir(); worker.fill_volume(str(Path(d, "none")), str(e)); self.assertEqual(os.listdir(e), [])

    def test_our_modules_do_not_hide_the_simulators(self):
        """A simulator may have a package `uds`; the worker runs from a directory with a uds.py."""
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "uds/sim").mkdir(parents=True); (Path(d) / "uds/sim/__init__.py").write_text("x = 5")
            (Path(d) / "server.py").write_text("import uds.sim as r, sys\nopen(sys.path[0] + '/out', 'w').write(str(r.x))\n")
            code = f"""
import os, sys, threading
sys.path.insert(0, {str(HERE / "inside")!r})
import worker, uds
w = object.__new__(worker.Worker); w.spec, w.plugin, w.holder, w.servers, w.sessions_done = {{"runtime": {{}}}}, None, {{}}, [], 0
w.log_fd, w.out, w.ended = os.dup(1), os.dup(1), threading.Event()
w._run_inprocess({{"data": {d!r}, "sid": "s"}}, {{**os.environ, "RCB_SERVER": {d + "/server.py"!r}}}, {d!r})
assert any(p.endswith("inside") for p in sys.path)
"""
            p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr); self.assertEqual((Path(d) / "out").read_text(), "5")


class Tidy(unittest.TestCase):
    """A plugin's cleaning: on the main thread, before the next session; a failure ends the worker."""
    PLUGIN = '''
import threading
def before_session(holder, env): pass
def after_session(holder): holder["log"].append("after")
def tidy(holder):
    holder["log"].append(threading.current_thread() is threading.main_thread())
    if holder.get("bad"): raise RuntimeError("left something")
'''

    def run_worker(self, bad: bool):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "p.py").write_text(self.PLUGIN)
            code = f'''
import json, os, sys, threading
sys.path.insert(0, {str(HERE / "inside")!r})
import worker
w = object.__new__(worker.Worker)
w.plugin, w.holder, w.opens = worker.load_plugin({d + "/p.py"!r}), {{"log": [], "bad": {bad}}}, worker.queue.Queue()
w.a = type("A", (), dict(mode="reuse"))(); w.ended = threading.Event(); w.ended.set(); w.bridge = w.hook = w.child = None; w.mounts = []; w.base_env = {{}}
w.sess, w.sessions_done, w.out = {{"sid": "s", "data": "/"}}, 1, os.dup(1)
w._install_hooks = lambda: None; w.reader = lambda: (w.close({{}}), w.opens.put({{"op": "open"}}))
def opened(cmd): print(json.dumps(w.holder["log"] + ["open"]), flush=True); worker.REAL_EXIT(0)
w.run_session = opened
w.main()
'''
            p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
            return p.returncode, [json.loads(x) for x in p.stdout.splitlines()]

    def test_before_the_next_session(self):
        rc, out = self.run_worker(False)
        self.assertEqual((rc, out[0]["ev"], out[1]), (0, "closed", ["after", True, "open"]))

    def test_a_failure_ends_the_worker(self):
        rc, out = self.run_worker(True)
        self.assertEqual((rc, [x["ev"] for x in out]), (3, ["closed", "untidy"])); self.assertIn("left something", out[1]["why"])


class Pool(unittest.TestCase):
    """sessiond.Sessiond with worker processes replaced by records."""
    def setUp(self):
        d = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, d, True); self.d = d
        spec = {"runtime": {}, "reuse": {"level": "config"}, "capacity": {"max_workers": 2, "idle_workers": 0}}
        p = os.path.join(d, "spec.json"); Path(p).write_text(json.dumps(spec))
        a = types.SimpleNamespace(inst=d, spec=p, ns="off", max_workers=2, idle_ttl=None, plugin=None)
        self.p = sessiond.Sessiond(a)
        self.p.ensure_idle = lambda: None; self.p.full_wait = 0
        self.spawned, self.sent, self.killed, self.replies = [], [], [], lambda w, m: None
        self.p.spawn = self.spawn; self.p.kill = self.kill

    def add(self, state, ck=None):
        w = sessiond.W(f"w{len(self.spawned)}", "reuse", types.SimpleNamespace(poll=lambda: None, returncode=None, wait=lambda *a: 0, kill=lambda: None))
        w.state, w.config_key = state, ck

        def send(**m):
            self.sent.append((w.wid, m)); ev = self.replies(w, m)
            if ev:
                with w.cond:
                    w.events.append(ev); w.cond.notify_all()
        w.send = send; self.spawned.append(w)
        with sessiond.LOCK:
            self.p.workers[w.wid] = w
        return w

    def spawn(self, mode=None, boot=True, state="booting"):
        time.sleep(0.05)
        w = self.add(state); w.events.append({"ev": "booted"}); return w

    def kill(self, w):
        self.killed.append(w.wid); w.state = "dead"; self.p.workers.pop(w.wid, None)

    def body(self, sid):
        return {"sid": sid, "config_key": "A", "ctl_dir": os.path.join(self.d, sid), "trial_dir": self.d, "data": self.d, "open_timeout_s": 2}

    def test_every_worker_has_its_own_port(self):
        self.replies = lambda w, m: {"ev": "live", "sid": m["sid"]} if m["op"] == "open" else None
        for sid in ("a", "b"):
            self.assertEqual(self.p.open(self.body(sid))[0], 201)
        ports = [m["port"] for _, m in self.sent if m["op"] == "open"]
        self.assertEqual(len(set(ports)), 2); self.assertNotIn(8000, ports)

    def test_which_process_a_session_got(self):
        live = {"ev": "live", "pid": 7}
        def sim(sid, **ev):
            self.replies = lambda w, m: {**live, "sid": m["sid"], **ev} if m["op"] == "open" else None
            return self.p.open(self.body(sid))[1]["sim"]
        w = self.add("idle", "B")
        x = sim("a", why_not="the first session"); self.assertEqual((x["kept"], x["why_new"], x["sessions_before"], x["pid"]), (False, "the first session", 0, 7))
        w.state, w.sessions = "idle", 3
        x = sim("b", forked="app", why_not="", record={"start": "exact"})
        self.assertEqual((x["kept"], x["sessions_before"], x["record"], "why_new" in x), (True, 3, {"start": "exact"}, False))
        w.state = "idle"
        self.assertFalse(sim("c", why_not="its simulator was started anew")["kept"])       # what the plugin's level() says
        s = {"restarts": 1, "wid": "w9", "live": {"pid": 8}, "restarted": 5}                 # the kept process refused or died: another one serves
        self.assertEqual(self.p._sim(s, w, {"ev": "crashed", "why_not": "Unclean: x"}),
                         {"kept": False, "worker": "w9", "pid": 8, "sessions_before": 0, "started": 5, "why_new": "Unclean: x"})

    def test_a_zero_is_sent_too(self):
        """A task whose service may not restart (restart_max 0) must not get the default."""
        self.replies = lambda w, m: {"ev": "live", "sid": m["sid"]} if m["op"] == "open" else None
        self.p.open({**self.body("a"), "restart_max": 0})
        self.assertEqual([m.get("restart_max") for _, m in self.sent if m["op"] == "open"], [0])

    def test_the_worker_listens_on_that_port_only(self):
        w = worker.Worker.__new__(worker.Worker); w.ns, w.base_env, w.port = None, {}, 8000
        w._run_fresh = w._run_reuse = lambda *a, **k: None
        seen = {}

        def enough(_):
            seen.update(port=w.port)
            raise InterruptedError
        w._apply_mounts = enough
        w.ended = threading.Event()
        with self.assertRaises(InterruptedError):
            w.run_session({"port": 4321})
        self.assertEqual(seen["port"], 4321)
        with self.assertRaises(KeyError):
            w.run_session({})                           # never the common port 8000

    def test_concurrent_placements(self):
        self.add("idle", "B"); self.add("idle")          # both slots used, both idle
        got, err = [], []

        def place():
            try:
                got.append(self.p.place("A")[0].wid)
            except RuntimeError as exc:
                err.append(str(exc))
        ths = [threading.Thread(target=place) for _ in range(6)]
        [t.start() for t in ths]; [t.join() for t in ths]
        self.assertEqual((len(got), len(set(got)), set(err)), (2, 2, {"no_capacity"}))
        self.assertEqual((len(self.p.workers), self.p.slots), (2, 0))

    def test_a_spawn_that_raises_keeps_no_slot(self):
        self.p.spawn = mock.Mock(side_effect=OSError("no process"))
        with self.assertRaises(OSError):
            self.p.route("POST", "/v1/workers", {"n": 2})
        self.assertEqual(self.p.slots, 0)

    def test_eviction_takes_a_victim_once(self):
        self.p.reuse = "seed"; self.add("idle", "B"); self.add("idle", "C")
        got = []
        ths = [threading.Thread(target=lambda: got.append(self.p.place("A")[0].wid)) for _ in range(2)]
        [t.start() for t in ths]; [t.join() for t in ths]
        self.assertEqual((sorted(self.killed), len(set(got)), len(self.p.workers)), (["w0", "w1"], 2, 2))

    def test_a_full_service_queues(self):
        self.p.full_wait = 5; a = self.add("busy"); self.add("busy")
        threading.Timer(0.3, lambda: setattr(a, "state", "idle")).start()
        self.assertIs(self.p.place("A")[0], a)
        self.p.full_wait = 0.2
        with self.assertRaisesRegex(RuntimeError, "no_capacity"):
            self.p.place("B")

    def test_a_slot_not_yet_a_worker_is_waited_for(self):
        self.p.full_wait = 5; self.add("busy"); self.p.slots = 1      # a prewarm took the last place and has no process yet

        def prewarmed():
            w = self.add("idle"); self.p.slots = 0; return w
        threading.Timer(0.3, prewarmed).start()
        self.assertEqual(self.p.place("A")[1], "worker")

    def test_a_failed_open_leaves_nothing(self):
        self.replies = lambda w, m: None                  # never live
        self.assertEqual(self.p.open(dict(self.body("a"), open_timeout_s=0.2))[0], 500)
        self.assertEqual((self.p.sessions, self.p.workers), ({}, {}))

    def test_no_resume_after_close(self):
        s = dict(self.body("a"), state="live", restarts=0, wid="w9"); self.p.sessions["a"] = s
        real = self.p.spawn

        def spawn(**k):                                   # the session is closed while the replacement starts
            w = real(**k); self.p.sessions.pop("a"); return w
        self.p.spawn = spawn
        self.p._resume(s)
        self.assertEqual((self.p.workers, self.sent, s["wid"]), ({}, [], "w9"))


class Root(unittest.TestCase):
    def test_the_drivers_files_and_not_ours(self):
        """An overlay of / shows an empty file where the engine mounted a driver library: a session's root gets those mounts again."""
        at = ["/", "/proc", "/dev/shm", "/usr/lib/libcuda.so.1", "/etc/hosts", "/simshare/trials", "/simshare/inst", "/simshare/data/1", "/simshare/code", "/opt/tool"]
        text = "".join(f"1 2 0:1 / {p} rw - ext4 x rw\n" for p in at)
        with mock.patch("builtins.open", mock.mock_open(read_data=text)):
            self.assertEqual(namespaces.engine_mounts(), ["/etc/hosts", "/opt/tool", "/usr/lib/libcuda.so.1"])


class Broker(unittest.TestCase):
    def test_a_gpu_service_needs_a_gpu(self):
        with tempfile.TemporaryDirectory() as d:
            b = broker.Broker(types.SimpleNamespace(state=d, engine="podman", gpu=None))
            os.makedirs(os.path.join(d, "trials", "t")); os.makedirs(os.path.join(d, "specs"))
            Path(d, "trials", "t", "session.json").write_text(json.dumps({"spec": "s"}))
            Path(d, "specs", "s.json").write_text(json.dumps({"runtime": {"gpu": True}}))
            self.assertEqual(b.lease({"trial_id": "t"})[0], 409)

    def test_what_a_session_brings(self):
        with tempfile.TemporaryDirectory() as d:
            b = broker.Broker(types.SimpleNamespace(state=d, engine="podman", gpu=None))
            t = {"dir": f"{d}/trials/t", "cfg_dir": f"{d}/trials/t/cfg"}
            own = b._own(t, {"layers": ["layer"], "scratch": ["/cache"], "binds": {"/assets": "/simshare/data/1"}, "command": ["x"]})
            self.assertEqual(own["layers"], ["/simshare/trials/t/cfg/layer"]); self.assertEqual(own["read_only"], ["/assets"])
            self.assertEqual(own["dirs"], {"/cache": "/simshare/trials/t/v/cache", "/assets": "/simshare/data/1"})
            self.assertTrue(os.path.isdir(f"{d}/trials/t/v/cache")); self.assertEqual(b._own(t, {}), {})


class Processes(unittest.TestCase):
    def test_long_socket_path(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x" * 120, "s.sock")
            uds.serve(p, lambda m, u, b: (200, {"u": u}))
            n = len(os.listdir("/proc/self/fd"))
            for _ in range(20):
                self.assertEqual(uds.call(p, "GET", "/a")[1], {"u": "/a"})
            end = time.time() + 5                          # the server's threads close theirs a moment later
            while len(os.listdir("/proc/self/fd")) > n + 1 and time.time() < end:
                time.sleep(0.05)
            self.assertLessEqual(len(os.listdir("/proc/self/fd")), n + 1)

    def test_collect_timeout_leaves_no_process(self):
        with tempfile.TemporaryDirectory() as d:
            w = worker.Worker.__new__(worker.Worker)
            pidf = os.path.join(d, "pid")
            w.spec = {"runtime": {"collect": f"sleep 60 & echo $! > {pidf}; wait"}}
            w.a = types.SimpleNamespace(mode="fresh"); w.env = dict(os.environ); w.sess = {"sid": "s", "data": d, "ctl_dir": d}
            w.ns = w.hook = None; w.ended = threading.Event(); w.out = os.open(os.devnull, os.O_WRONLY)
            self.addCleanup(os.close, w.out)
            with mock.patch.object(worker, "emit") as emit:
                w.finalize({"timeout": 1})
            self.assertEqual(emit.call_args.kwargs["rc"], 124)
            pid = int(Path(pidf).read_text()); end = time.time() + 5
            alive = lambda: subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()[:1] not in ("", "Z")  # noqa: E731
            while alive() and time.time() < end:
                time.sleep(0.1)
            self.assertFalse(alive())


class AtomicSessionRecord(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.b = broker.Broker(types.SimpleNamespace(state=tmp.name, engine="podman", gpu=None))
        self.inst = broker.Instance("s-1", {"name": "s"}, self.b.state_dir)
        self.calls = self.enterContext(mock.patch.object(broker.uds, "call", return_value=(200, {})))
        tdir = Path(tmp.name) / "trials" / "single"
        (tdir / "data").mkdir(parents=True)
        self.record = tdir / "data" / "env_session.json"
        self.trial = {
            "tid": "single", "dir": str(tdir), "cfg_dir": str(tdir / "cfg"),
            "session": {"spec": "s", "task": "demo", "config_key": "k"},
            "state": "live", "inst": self.inst, "lock": threading.Lock(),
            "level": "fresh", "timings": {}, "last_hb": time.time(), "t_lease": time.time(),
        }
        self.b.trials["single"] = self.trial

    def test_env_session_precedes_expiry_and_release(self):
        replace = os.replace
        events = []

        def publish(src, dst):
            if Path(dst) == self.record:
                self.assertEqual(Path(src).parent, self.record.parent)
                self.assertEqual(self.b._route_one(self.trial, "GET", "/status", {})[1]["state"], "live")
                self.assertFalse(self.record.exists())
                events.append("publish")
            replace(src, dst)

        def release(sock, method, *args, **kwargs):
            self.assertEqual(method, "DELETE")
            self.assertEqual(self.trial["state"], "expired")
            self.assertTrue(self.record.is_file(), "slot released before env_session.json was published")
            self.assertEqual(json.loads(self.record.read_bytes())["expired"], "heartbeat_lost")
            events.append("release")
            return 200, {}

        self.calls.side_effect = release
        with mock.patch.object(os, "replace", publish):
            self.b.expire(self.trial, "heartbeat_lost")
        self.assertEqual(events, ["publish", "release"])

    def test_env_session_failed_replace_preserves_previous_record(self):
        self.record.write_text('{"previous":true}')
        before = set(self.record.parent.iterdir())
        with mock.patch.object(os, "replace", side_effect=OSError("interrupted")) as replace:
            self.assertEqual(self.b.finalize(self.trial, {})[0], 200)
        replace.assert_called_once()
        self.assertEqual(json.loads(self.record.read_bytes()), {"previous": True})
        self.assertEqual(set(self.record.parent.iterdir()), before)


class Shutdown(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.b = broker.Broker(types.SimpleNamespace(state=tmp.name, engine="engine", reap_s=0, inst_idle=900))
        self.run = self.enterContext(mock.patch.object(subprocess, "run"))

    def instances(self, n):
        items = [broker.Instance(str(k), {"name": "s"}, self.b.state_dir) for k in range(1, n + 1)]
        for i in items:
            i.container = i.iid
            i.ready.set()
        self.b.instances["s"] = items.copy()
        return items

    def test_reaper_loses_earlier_containers_during_shutdown(self):
        from concurrent.futures import ThreadPoolExecutor

        items = self.instances(32)
        gate = threading.Barrier(2, timeout=5)

        def gone(i):
            gate.wait()
            if i is items[7]:
                raise StopIteration  # end the sweep after seven losses
            gate.wait()
            return True

        def remove(argv, **kwargs):
            # While removing 7, 11, ..., 31 the sweep notices the loss of 1, 2, ..., 7.
            if int(argv[-1]) in range(7, 32, 4):
                gate.wait()
                gate.wait()

        self.run.side_effect = remove
        with mock.patch.object(broker.Instance, "gone", gone), mock.patch.object(self.b, "_remove"), ThreadPoolExecutor(1) as pool:
            sweep = pool.submit(self.b.reap)
            gate.wait()
            self.b.stop_all()
            with self.assertRaises(StopIteration):
                sweep.result(timeout=5)
        self.assertCountEqual([c.args[0][-1] for c in self.run.call_args_list], [i.container for i in items])

    def test_shutdown_rejects_a_new_spec_during_removal(self):
        self.instances(2)

        def remove(argv, **kwargs):
            if argv[-1] == "1":
                with contextlib.suppress(RuntimeError):
                    self.b.start_instance("late")

        self.run.side_effect = remove
        with mock.patch.object(self.b, "_spec", return_value={"name": "late"}), mock.patch.object(self.b, "_boot") as boot:
            self.b.stop_all()
            boot.assert_not_called()
        self.assertNotIn("late", self.b.instances)
        self.assertEqual([c.args[0][-1] for c in self.run.call_args_list], ["1", "2"])

    def test_shutdown_covers_detached_removals(self):
        a, b, c = self.instances(3)
        # Both paths detach under the lock before doing any engine I/O.
        with mock.patch.object(self.b, "_remove"), mock.patch.object(threading.Thread, "start", threading.Thread.run):
            self.b.stop_instance(a, "idle")
            self.b.lose(b)
            self.b.stop_all()
        self.assertCountEqual([call.args[0][-1] for call in self.run.call_args_list], [a.container, b.container, c.container])

    def test_shutdown_waits_for_a_container_being_created(self):
        release = threading.Event()

        def boot(i):
            if release.wait(5):
                i.container = "late"
            i.ready.set()

        with mock.patch.object(self.b, "_spec", return_value={"name": "s"}), mock.patch.object(self.b, "_boot", boot):
            i = self.b.start_instance("s")
            wait = i.ready.wait

            def finish_launch():
                release.set()
                self.assertTrue(wait(5))

            try:
                with mock.patch.object(i.ready, "wait", finish_launch):
                    self.b.stop_all()
            finally:
                release.set()
                self.assertTrue(wait(5))
        self.assertEqual([call.args[0][-1] for call in self.run.call_args_list], ["late"])


if __name__ == "__main__":
    unittest.main()
