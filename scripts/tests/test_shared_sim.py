#!/usr/bin/env python3
"""Shared simulator services (embodied_first_exam/shared_sim, scripts/shared_sim.py), without a simulator or a container:

- the collect hook during a start is infra or the session's verdict, never "the agent did not start";
- without namespaces no two workers get the same port; a failed namespace set-up leaves the process where it was;
- attaching is all or nothing when the broker goes away, and a refused lease leaves only that copy per-trial;
- the instance container gets the per-session caps times its sessions;
- sessiond gives an idle worker to one session, never exceeds its worker slots, keeps nothing of a failed open, and does
  not resume a closed session;
- a podman copy (CDI devices) attaches by the task it was made from; a long socket path leaves no open descriptor;
  ${VAR:-default} takes the default for an empty VAR; a collect command that times out leaves no process."""
import contextlib, io, json, os, shutil, subprocess, sys, tempfile, threading, time, types, unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "embodied_first_exam" / "shared_sim")]
import efe, efe_ns, sessiond, shared_sim, simd, uds, worker  # noqa: E402

TASKS = ["myosuite-arm-reach-i00-standard", "myosuite-baoding-i00-standard"]


def files(d: Path) -> dict:
    return {str(p.relative_to(d)): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


class Finalize(unittest.TestCase):
    """simd.Broker: the collect hook arrives while the first request still waits for the session."""
    def setUp(self):
        self.dir = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.dir, True)
        self.b = simd.Broker(types.SimpleNamespace(state=self.dir, engine="local", max_instances=1, hb_ttl=90))
        self.gate, self.opening, self.calls = threading.Event(), threading.Event(), []
        inst = types.SimpleNamespace(sock="inst", pending=0, last_active=0, ready=threading.Event(), error=None, iid="i", spec={}, started_at=0)
        inst.ready.set()
        self.b.choose = lambda *a: (inst, False)
        self.t = {"tid": "t", "dir": self.dir, "cfg_dir": self.dir, "state": "leased", "lock": threading.Lock(), "session": {"spec": "s", "config_key": "c"}, "parent": "p"}
        self.enterContext(mock.patch.object(simd.uds, "call", self.call))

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
        with mock.patch.object(simd.uds, "call", side_effect=ConnectionRefusedError()):
            self.assertEqual(self.b.start(self.t)[0], 500)
            code, r = self.b.finalize(self.t, {"timeout_s": 5})
        self.assertEqual((code, r["infra_error"]), (503, 1))


class Caps(unittest.TestCase):
    def test_per_session_caps_times_sessions(self):
        for name, workers in (("myosuite", 8), ("robodojo", 3)):
            spec = shared_sim.S.load_spec(name); m = spec["per_session"]["resources"]["max"]
            a = simd.resource_caps(shared_sim.S.runtime_spec(spec), workers, host_cpus=1000)
            caps = dict(zip(a[::2], a[1::2]))
            self.assertEqual(caps["--memory"], f"{m['memory_gb'] * workers * 1024}m")
            self.assertEqual(caps["--pids-limit"], str(m["pids"] * workers))
            self.assertEqual(float(caps["--cpus"]), m["cpus"] * workers)

    def test_cpus(self):
        s = {"resources": {"cpus": 16}}
        self.assertEqual(simd.resource_caps(s, 3, host_cpus=32), ["--cpus", "32"])
        self.assertEqual(simd.resource_caps(s, 3, cpus=8, host_cpus=32), ["--cpus", "8"])
        self.assertEqual(simd.resource_caps({}, 3, host_cpus=32), [])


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
                st.enter_context(mock.patch.object(efe_ns, name, f(name)))
            fds = len(os.listdir("/proc/self/fd"))
            try:
                return efe_ns.enter(net=True), log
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
        with tempfile.TemporaryDirectory() as d, mock.patch.object(worker.efe_ns, "enter", return_value=None):
            p = os.path.join(d, "spec.json"); Path(p).write_text(json.dumps({"runtime": {}}))
            a = types.SimpleNamespace(spec=p, ns="auto", plugin=None, mode="fresh", wid="w", logdir=d)
            with self.assertRaises(SystemExit):
                worker.Worker(a, 1)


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

    def test_the_worker_listens_on_that_port_only(self):
        w = worker.Worker.__new__(worker.Worker); w.ns, w.base_env, w.port = None, {}, 8000
        w._run_fresh = w._run_reuse = lambda *a, **k: None
        seen = {}
        w._apply_mounts = lambda s: seen.update(port=w.port) or (_ for _ in ()).throw(StopIteration)
        w.ended = threading.Event()
        with self.assertRaises(StopIteration):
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


class Attach(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d, True)
        self.state = self.d / "state"; self.state.mkdir()
        self.copies = self.d / "copies"
        for t in TASKS:
            shutil.copytree(shared_sim.S.REPO / "tasks" / "myosuite" / t, self.copies / t)
        self.enterContext(mock.patch.dict(os.environ, {"EFE_SHARED_SIM_SPECS": "myosuite", "EFE_SIMD_STATE": str(self.state)}))
        self.leases = 0

    def broker(self, second):
        """A broker that takes the first lease; second: its answer to the next one, or an exception (it went away)."""
        def call(sock, method, url, body=None, timeout=30):
            if url != "/v1/leases":
                return 200, {}
            self.leases += 1
            if self.leases > 1 and isinstance(second, BaseException):
                raise second
            return (201, {}) if self.leases == 1 else second
        return mock.patch.object(shared_sim.uds, "call", call)

    def test_broker_gone(self):
        before = files(self.copies)
        for exc in (ConnectionRefusedError(), TimeoutError(), shared_sim.http.client.RemoteDisconnected()):
            self.leases = 0; out = io.StringIO()
            with self.broker(exc), contextlib.redirect_stdout(out):
                rc = shared_sim.cmd_attach_dir(types.SimpleNamespace(dir=str(self.copies), state=str(self.state), job="j", proxy_image="x"))
            self.assertEqual((rc, self.leases), (3, 2))
            self.assertEqual(files(self.copies), before)

    def test_refused_lease(self):
        before = files(self.copies)
        with self.broker((409, {"error": "no"})):
            r = shared_sim.attach_dir(self.copies, self.state, "j")
        self.assertEqual((list(r["attached"]), list(r["per_trial"])), (TASKS[:1], TASKS[1:]))
        self.assertEqual({k: v for k, v in files(self.copies).items() if k.startswith(TASKS[1])},
                         {k: v for k, v in before.items() if k.startswith(TASKS[1])})

    def test_podman_copy(self):
        """efe.py -e podman --shared-sim: the CDI copy has another `sim` than the task, and attaches all the same."""
        os.environ["EFE_SHARED_SIM_SPECS"] = "robodojo"
        t = "robodojo-align-blocks-i00-standard"
        with contextlib.redirect_stderr(io.StringIO()) as err, mock.patch.dict(os.environ, {"EFE_PODMAN_BUILD_FROM_SOURCE": "1"}):
            where = efe.podman_copies([t], str(self.d / "out"))
            self.assertIn("driver: cdi", (Path(where[t]) / "environment/docker-compose.yaml").read_text())
            with self.broker((201, {})):
                done = efe.shared_copies([t], str(self.d / "out2"), dict(where))
        self.assertEqual(done, where, err.getvalue())
        self.assertIn("/opt/efe-proxy", (Path(where[t]) / "environment/docker-compose.yaml").read_text())

    def test_efe_broker_gone(self):
        with contextlib.redirect_stderr(io.StringIO()):
            where = {t: str(self.copies / t) for t in TASKS}; before = files(self.copies)
            with self.broker(TimeoutError()):
                self.assertEqual(efe.shared_copies(TASKS, str(self.d / "out"), where), {})
        self.assertEqual((self.leases, files(self.copies)), (2, before))

    def test_efe_refused_then_broker_gone(self):
        """The refused task's staged copy is removed; the broker going away later still leaves everything per-trial."""
        answers = [(409, {"error": "no"}), TimeoutError()]

        def call(sock, method, url, body=None, timeout=30):
            if url != "/v1/leases":
                return 200, {}
            a = answers.pop(0)
            if isinstance(a, BaseException):
                raise a
            return a
        with contextlib.redirect_stderr(io.StringIO()), mock.patch.object(shared_sim.uds, "call", call):
            self.assertEqual(efe.shared_copies(TASKS, str(self.d / "out"), {}), {})
        self.assertEqual(answers, [])

    def test_interp(self):
        with mock.patch.dict(os.environ, {"A_SET": "0", "A_EMPTY": ""}):
            self.assertEqual([shared_sim._interp(x) for x in ("${A_SET:-1}", "${A_EMPTY:-1}", "${A_NOT:-1}", "${A_NOT}")], ["0", "1", "1", ""])


class Processes(unittest.TestCase):
    def test_long_socket_path(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x" * 120, "s.sock")
            uds.serve(p, lambda m, u, b: (200, {"u": u}))
            n = len(os.listdir("/proc/self/fd"))
            for _ in range(20):
                self.assertEqual(uds.call(p, "GET", "/a")[1], {"u": "/a"})
            time.sleep(0.3)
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


if __name__ == "__main__":
    unittest.main()
