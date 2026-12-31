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


def reap_and_wait(b, now):
    """Run the reaper's jobs before advancing the simulated clock or checking the filesystem."""
    with mock.patch.object(threading.Thread, "start", threading.Thread.run):
        b.reap_leases(now)


class Finalize(unittest.TestCase):
    """broker.Broker: the collect hook arrives while the first request still waits for the session."""
    def setUp(self):
        self.dir = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.dir, True)
        self.b = broker.Broker(types.SimpleNamespace(state=self.dir, engine="local", max_instances=1, hb_ttl=90))
        self.gate, self.opening, self.calls = threading.Event(), threading.Event(), []
        inst = broker.Instance("i", {"name": "s"}, self.dir)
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

    def test_drop_during_open_discards_the_new_session(self):
        th, out = self.start()
        self.t["dropping"] = True
        self.gate.set()
        th.join(2)
        self.assertEqual((out[0][0], out[0][1]["started"]), (410, False))
        self.assertEqual(self.calls[-1], ("DELETE", "/v1/sessions/t"))

    def test_no_request_is_the_agents(self):
        self.assertEqual(self.b.finalize(self.t, {"timeout_s": 5})[0], 409)

    def test_an_unreachable_instance_is_infra(self):
        with mock.patch.object(broker.uds, "call", side_effect=ConnectionRefusedError()):
            self.assertEqual(self.b.start(self.t)[0], 500)
            code, r = self.b.finalize(self.t, {"timeout_s": 5})
        self.assertEqual((code, r["infra_error"]), (503, 1))


class Leases(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.b = broker.Broker(types.SimpleNamespace(state=tmp.name, engine="local", max_instances=1,
                                                    hb_ttl=30, lease_idle=3600, lease_max=7200))
        self.inst = broker.Instance("i", {"name": "s"}, tmp.name)
        self.inst.ready.set()
        self.b.instances["s"] = [self.inst]
        self.calls = self.enterContext(mock.patch.object(broker.uds, "call", return_value=(200, {})))
        self.pool = self.make_pool("one")
        self.claim = self.pool["claims"]["1"]

    def make_pool(self, name):
        d = os.path.join(self.b.state_dir, "trials", name)
        t = self.b._trial(name, d, {"spec": "s"}, d)
        t.update(pool=True, claims={})
        self.b.trials[name] = t
        self.b.claim(t)
        t["claims"]["1"].update(state="live", inst=self.inst)
        return t

    def single_final(self, finalized=False):
        d = os.path.join(self.b.state_dir, "trials", "single")
        t = self.b._trial("single", d, {"spec": "s", "config_key": "k"}, d)
        t.update(state="live", inst=self.inst)
        self.b.trials["single"] = t
        final = Path(d, "data", "final.json")
        final.parent.mkdir(parents=True)
        final.write_text(json.dumps({"success": True, "finalized": finalized}, indent=2) + "\n")
        return final

    def test_drop_unfinalized(self):
        final = self.single_final()
        original = final.read_bytes()
        self.assertEqual(self.b.drop("single")[0], 200)
        self.assertEqual(json.loads(final.read_bytes()), {"success": False, "reason": "lease_closed", "infra_error": 1, "finalized": True})
        self.assertEqual(final.with_name("final.unfinalized.json").read_bytes(), original)

    def test_drop_closed_without_finalized_flag(self):
        final = self.single_final()
        original = b'{"success": true}\n'
        final.write_bytes(original)
        self.assertEqual(self.b.finalize(self.b.trials["single"], {})[0], 200)
        self.assertEqual(self.b.drop("single")[0], 200)
        self.assertEqual(final.read_bytes(), original)
        self.assertFalse(final.with_name("final.unfinalized.json").exists())

    def test_drop_after_finalize_pending_close(self):
        final = self.single_final()
        original = b'{"success": true}\n'
        final.write_bytes(original)
        self.calls.side_effect = [(200, {}), (503, {}), (503, {}), (404, {})]
        t = self.b.trials["single"]
        self.assertEqual(self.b.finalize(t, {})[0], 503)
        self.assertTrue(t["final_result"])
        self.assertEqual(self.b.drop("single")[0], 503)
        self.assertEqual(self.b.drop("single")[0], 200)
        self.assertEqual(final.read_bytes(), original)
        self.assertFalse(final.with_name("final.unfinalized.json").exists())

    def test_closing_with_final_result_skips_verdict(self):
        final = self.single_final()
        t = self.b.trials["single"]
        t.update(state="closing", final_result=(503, {}), pending_close=self.inst)
        original = final.read_bytes()
        with mock.patch.object(broker, "_mark_unfinalized") as mark:
            self.assertEqual(self.b.drop("single")[0], 200)
            mark.assert_not_called()
        self.assertEqual(final.read_bytes(), original)

    def test_expiry_respects_verdict_owner(self):
        self.single_final()
        t = self.b.trials["single"]
        t.update(state="closing", verdict_done=True)
        self.claim["final_result"] = (200, {})
        with mock.patch.object(broker, "_mark_unfinalized") as mark:
            self.b.expire(t, "lease_max")
            self.b.expire(self.claim, "lease_max")
            mark.assert_not_called()

    def test_drop_marks_only_after_confirmed_retry(self):
        final = self.single_final()
        original = final.read_bytes()
        self.calls.side_effect = [(503, {}), (200, {})]
        self.assertEqual(self.b.drop("single")[0], 503)
        self.assertEqual(final.read_bytes(), original)
        self.assertEqual(self.b.drop("single")[0], 200)
        self.assertEqual(json.loads(final.read_bytes())["reason"], "lease_closed")
        self.assertEqual(final.with_name("final.unfinalized.json").read_bytes(), original)

    def check_interleaved_verdict(self, expire_first):
        final = self.single_final()
        original = final.read_bytes()
        t = self.b.trials["single"]
        publish = broker._mark_unfinalized
        reasons = []

        def interleave(session, reason, **kwargs):
            if session is t:
                reasons.append(reason)
                if len(reasons) == 1:  # Run the competing transition before the first write.
                    if expire_first:
                        self.assertEqual(self.b.drop("single")[0], 200)
                    else:
                        self.b.expire(t, "simulator_lost")
            publish(session, reason, **kwargs)

        with mock.patch.object(broker, "_mark_unfinalized", interleave):
            if expire_first:
                self.b.lose(self.inst)
            else:
                self.assertEqual(self.b.drop("single")[0], 200)
        expected = "lease_expired: simulator_lost" if expire_first else "lease_closed"
        self.assertEqual(reasons, [expected])
        self.assertEqual(json.loads(final.read_bytes())["reason"], expected)
        self.assertEqual(final.with_name("final.unfinalized.json").read_bytes(), original)

    def test_drop_during_loss(self):
        self.check_interleaved_verdict(True)

    def test_expiry_during_drop(self):
        self.check_interleaved_verdict(False)

    def test_drop_corrupt_final(self):
        final = self.single_final()
        final.write_bytes(b'{"success":')
        self.assertEqual(self.b.drop("single")[0], 200)
        self.assertEqual(final.with_name("final.unfinalized.json").read_bytes(), b'{"success":')
        self.assertEqual(json.loads(final.read_bytes()), {"success": False, "reason": "lease_closed", "infra_error": 1, "finalized": True})

    def test_drop_skips_symlink(self):
        final = self.single_final()
        target = final.rename(final.with_name("target"))
        final.symlink_to(target)
        self.assertEqual(self.b.drop("single")[0], 200)
        self.assertTrue(final.is_symlink())
        self.assertFalse(final.with_name("final.unfinalized.json").exists())

    def test_drop_skips_fifo(self):
        final = self.single_final()
        final.unlink()
        os.mkfifo(final)
        real_open = os.open

        def nonblocking(path, flags):
            self.assertTrue(flags & os.O_NONBLOCK)
            return real_open(path, flags)

        with mock.patch.object(os, "open", nonblocking):
            self.assertEqual(self.b.drop("single")[0], 200)
        self.assertTrue(final.is_fifo())
        self.assertFalse(final.with_name("final.unfinalized.json").exists())

    def test_pool_claim_verdict(self):
        final = Path(self.claim["dir"], "data", "final.json")
        final.write_bytes(b"{}")
        parent = Path(self.pool["dir"], "data", "final.json")
        parent.parent.mkdir()
        parent.write_bytes(b"{}")
        self.assertEqual(self.b.drop("one")[0], 200)
        self.assertEqual(json.loads(final.read_bytes())["reason"], "lease_closed")
        self.assertEqual(final.with_name("final.unfinalized.json").read_bytes(), b"{}")
        self.assertEqual(parent.read_bytes(), b"{}")

    def test_drop_finalized(self):
        final = self.single_final(True)
        original = final.read_bytes()
        self.assertEqual(self.b.finalize(self.b.trials["single"], {})[0], 200)
        self.assertEqual(self.b.drop("single")[0], 200)
        self.assertEqual(final.read_bytes(), original)
        self.assertFalse(final.with_name("final.unfinalized.json").exists())

    def test_lose_unfinalized(self):
        final = self.single_final()
        original = final.read_bytes()
        self.b.lose(self.inst)
        self.assertEqual(json.loads(final.read_bytes()), {"success": False, "reason": "lease_expired: simulator_lost", "infra_error": 1, "finalized": True})
        self.assertEqual(final.with_name("final.unfinalized.json").read_bytes(), original)

    def test_loss_during_finalize(self):
        final = self.single_final()
        self.calls.side_effect = ConnectionResetError()
        with mock.patch.object(self.inst, "gone", return_value=True):
            self.assertEqual(self.b.finalize(self.b.trials["single"], {})[0], 410)
        self.assertEqual(self.b.drop("single")[0], 200)
        self.assertEqual(json.loads(final.read_bytes())["reason"], "lease_expired: simulator_lost")

    def test_no_placeholder_on_expiry(self):
        final = self.single_final()
        final.unlink()
        self.b.lose(self.inst)
        self.assertEqual(json.loads(final.read_bytes()), {"success": False, "reason": "lease_expired: simulator_lost", "infra_error": 1, "finalized": True})
        self.assertEqual(final.stat().st_mode & 0o777, 0o644)
        self.assertFalse(final.with_name("final.unfinalized.json").exists())

    def test_drop_without_final(self):
        final = self.single_final()
        final.unlink()
        self.assertEqual(self.b.drop("single")[0], 200)
        self.assertFalse(final.exists())

    def test_expiry_preserves_corrupt_final(self):
        final = self.single_final()
        final.write_bytes(b"{")
        self.b.lose(self.inst)
        self.assertEqual(json.loads(final.read_bytes())["infra_error"], 1)
        self.assertEqual(final.with_name("final.unfinalized.json").read_bytes(), b"{")

    def test_unfinalized_atomic_publication(self):
        final = self.single_final()
        replace = os.replace
        published = []

        def publish(src, dst):
            if Path(dst) == final:
                self.assertEqual(Path(src).parent, final.parent)
                self.assertEqual(Path(src).stat().st_mode & 0o777, 0o644)
                self.assertTrue(final.exists())
                published.append(json.loads(Path(src).read_bytes()))
            replace(src, dst)

        with mock.patch.object(os, "replace", publish):
            self.assertEqual(self.b.drop("single")[0], 200)
        self.assertEqual(published, [json.loads(final.read_bytes())])
        self.assertEqual(final.stat().st_mode & 0o777, 0o644)

    def test_drop_owns_only_its_claims(self):
        other = self.make_pool("two")
        self.b.claim(self.pool)
        self.b.claim(self.pool)
        self.pool["claims"]["3"].update(state="live", inst=self.inst)
        self.assertEqual(self.b.drop("one")[0], 200)
        self.b.drop("one")
        self.assertEqual([c.args[2] for c in self.calls.call_args_list], ["/v1/sessions/one~a1", "/v1/sessions/one~a3"])
        self.assertTrue(all(c.args[3]["discard"] for c in self.calls.call_args_list))
        self.assertEqual(other["claims"]["1"]["state"], "live")
        self.assertEqual(self.b.claim(self.pool)[0], 410)
        self.assertEqual(self.b.start(self.pool["claims"]["2"])[0], 410)

    def test_claim_cannot_alias_a_single_trial(self):
        # A single trial can legally use this name on the same sessiond.
        self.assertNotEqual(self.claim["tid"], "one.a1")

    def test_parent_age_limit_also_closes_recent_claims(self):
        self.b.a.lease_idle = self.b.a.hb_ttl = 3600
        self.b.a.lease_max = 60
        self.pool["t_lease"] -= 120
        reap_and_wait(self.b, time.monotonic())
        self.assertEqual(self.claim["state"], "expired")
        self.calls.assert_called_once()

    def test_failed_release_is_retryable(self):
        self.calls.side_effect = [TimeoutError(), (503, {}), (200, {})]
        for _ in range(2):
            self.assertEqual(self.b.drop("one")[0], 503)
            self.assertIn("one", self.b.trials)
        self.assertEqual(self.b.drop("one"), (200, {"released": True}))
        self.assertNotIn("one", self.b.trials)

    def test_reap_retries_a_failed_drop_and_leaves_proof_of_release(self):
        ctl = Path(self.pool["dir"], "ctl.sock")
        ctl.touch()
        self.calls.side_effect = [(503, {}), (200, {})]
        self.assertEqual(self.b.drop("one")[0], 503)
        self.assertTrue(ctl.exists())
        reap_and_wait(self.b, time.monotonic())
        self.assertFalse(ctl.exists())
        self.assertNotIn("one", self.b.trials)

    def test_drop_skips_locked_claims_and_closes_the_rest(self):
        self.b.claim(self.pool)
        other = self.pool["claims"]["2"]
        other.update(state="live", inst=self.inst)
        results = []
        th = threading.Thread(target=lambda: results.append(self.b.drop("one")))
        try:
            with self.claim["lock"]:
                th.start()
                th.join(2)
                self.assertFalse(th.is_alive())
                self.assertEqual((results[0][0], other["state"]), (503, "closed"))
                self.assertEqual(self.b.claim(self.pool)[0], 410)
        finally:
            th.join(2)
        self.assertEqual(self.b.drop("one")[0], 200)
        self.assertEqual([c.args[2] for c in self.calls.call_args_list], ["/v1/sessions/one~a2", "/v1/sessions/one~a1"])

    def test_drop_of_locked_single_lease_still_closes_the_session(self):
        t = self.b._trial("single", self.b.state_dir, {"spec": "s"}, self.b.state_dir)
        t.update(state="live", inst=self.inst)
        self.b.trials["single"] = t
        result = []
        th = threading.Thread(target=lambda: result.append(self.b.drop("single")))
        try:
            with t["lock"]:
                th.start()
                th.join(2)
                self.assertFalse(th.is_alive())
                self.assertEqual(result[0][0], 503)
        finally:
            th.join(2)
        self.assertEqual(self.b.drop("single")[0], 200)
        self.calls.assert_called_once()

    def test_failed_delete_does_not_extend_instance_lifetime(self):
        self.calls.side_effect = TimeoutError()
        self.inst.last_active = 10
        self.assertEqual(self.b.drop("one")[0], 503)
        self.assertEqual(self.inst.last_active, 10)

    def test_stopped_instance_releases_pending_claim(self):
        self.calls.side_effect = OSError()
        self.assertEqual(self.b.drop("one")[0], 503)
        self.inst.stopped = True
        self.assertEqual(self.b.drop("one")[0], 200)
        self.assertNotIn("pending_close", self.claim)
        self.assertNotIn("one", self.b.trials)

    def test_dead_process_frees_the_only_instance_slot(self):
        self.inst.proc = mock.Mock()
        self.inst.proc.poll.return_value = 1
        self.calls.side_effect = ConnectionRefusedError()
        self.assertEqual(self.b.drop("one")[0], 200)
        with mock.patch.object(self.b, "start_instance") as boot:
            self.assertEqual(self.b.choose("s", "key"), (boot.return_value, "image"))

    def test_dead_instance_expires_siblings_during_drop(self):
        other = self.make_pool("two")["claims"]["1"]
        self.inst.proc = mock.Mock()
        self.inst.proc.poll.return_value = 1
        self.calls.side_effect = ConnectionRefusedError()
        self.assertEqual(self.b.drop("one")[0], 200)
        self.assertEqual((other["state"], other["expired"]), ("expired", "simulator_lost"))
        self.assertEqual(self.b._route_one(other, "POST", "/heartbeat", {})[0], 410)

    def test_container_exit_must_be_confirmed(self):
        self.b.a.engine = "engine"
        self.inst.container = "container"
        self.calls.side_effect = OSError()
        with mock.patch.object(self.b, "_remove"), mock.patch.object(subprocess, "run") as run:
            for code, status in ((1, ""), (0, "running"), (0, "exited")):
                run.return_value = subprocess.CompletedProcess([], code, status, "")
                self.assertEqual(self.b.drop("one")[0], 200 if status == "exited" else 503)
            self.assertTrue(self.inst.stopped)
            self.assertIn("inspect", run.call_args_list[0].args[0])

    def test_finalize_disconnect_preserves_records_and_collects_once(self):
        for error in (TimeoutError(), broker.http.client.HTTPException()):
            with self.subTest(error=error):
                t = self.make_pool(type(error).__name__)["claims"]["1"]
                records = [Path(t["dir"], "data", name) for name in ("final.json", "env_session.json")]
                for record in records:
                    record.write_text('{"success":true}')
                self.calls.reset_mock()
                self.calls.side_effect = [(200, {"rc": 0}), error, (200, {})]
                with mock.patch.object(self.inst, "gone", return_value=False):
                    result = self.b.finalize(t, {})
                self.assertEqual((result[0], result[1]["infra_error"]), (503, 1))
                self.assertIs(t["pending_close"], self.inst)
                self.assertEqual(self.b.finalize(t, {}), result)
                self.assertEqual(self.calls.call_count, 2)
                self.b.expire(t, "heartbeat_lost")
                self.assertEqual([p.read_text() for p in records], ['{"success":true}'] * 2)

    def test_reap_confirms_exit_after_finalize_transport_error(self):
        self.inst.last_active = 10
        self.calls.side_effect = broker.http.client.HTTPException()
        with mock.patch.object(self.inst, "gone", return_value=False):
            self.assertEqual(self.b.finalize(self.claim, {})[0], 503)
        self.assertIs(self.claim["pending_close"], self.inst)
        self.inst.proc = mock.Mock()
        self.inst.proc.poll.return_value = 1
        reap_and_wait(self.b, time.monotonic())
        self.assertNotIn("pending_close", self.claim)
        self.assertTrue(self.inst.stopped)
        self.assertEqual(self.inst.last_active, 10)

    def check_stalled_close(self, mode):
        if mode == "drop":
            self.calls.return_value = (503, {})
            self.assertEqual(self.b.drop("one")[0], 503)
        elif mode == "pending":
            self.claim.update(state="closed", pending_close=self.inst)
        sibling = self.make_pool("two")["claims"]["1"]
        sibling.update(inst=broker.Instance("other", {"name": "s"}, self.b.state_dir + "/other"))
        blocked, release, recovered = threading.Event(), threading.Event(), threading.Event()
        calls = []

        def close(sock, *args, **kwargs):
            calls.append(sock)
            if sock == self.inst.sock:
                blocked.set()
                release.wait(5)
            else:
                recovered.set()
            return 200, {}

        self.calls.side_effect = close
        now = sibling["last_hb"] + 32
        sweep = threading.Thread(target=self.b.reap_leases, args=(now,))
        sweep.start()
        try:
            self.assertTrue(blocked.wait(2))
            sweep.join(1)
            self.assertFalse(sweep.is_alive())
            self.assertTrue(recovered.wait(1))
            self.assertEqual(sibling["expired"], "heartbeat_lost")
            self.b.reap_leases(now + 2)
            self.assertEqual(calls.count(self.inst.sock), 1)
        finally:
            release.set()
            sweep.join(2)
            for x in (self.claim, sibling):
                with x["lock"]:
                    pass

    def test_stalled_drop_retry_cannot_block_heartbeat_recovery(self):
        self.check_stalled_close("drop")

    def test_stalled_pending_close_cannot_block_heartbeat_recovery(self):
        self.check_stalled_close("pending")

    def test_stalled_expiry_cannot_block_heartbeat_recovery(self):
        self.check_stalled_close("expiry")

    def test_client_heartbeat_budget(self):
        client = module("client")
        stop = mock.Mock()
        stop.wait.side_effect = [False, True]
        client.Session._beat(types.SimpleNamespace(_stop=stop, trial=Path(self.claim["dir"])))
        self.assertEqual((stop.wait.call_args.args[0], self.calls.call_args.kwargs["timeout"]), (4, 2))
        self.assertEqual((broker.HB_TTL, broker.HB_REAP), (30, 2))

    def test_slow_step_keeps_its_lease(self):
        import asyncio, proxy
        client = module("client")
        self.assertLessEqual(max(proxy.HB_S, client.HB_S), broker.HB_TTL / 3)
        self.b.a.hb_ttl = broker.HB_TTL
        self.b.a.lease_idle = self.b.a.lease_max = 3600
        now = self.claim["last_hb"]
        start = now

        async def execute(_, fn):
            return fn()

        def beat(method, path, timeout):
            self.assertEqual((proxy.HB_S, timeout), (4, 2))
            self.assertLessEqual(5 * (proxy.HB_S + timeout), broker.HB_TTL)
            return self.b.trial_route(self.pool, method, path, {})

        async def step(seconds):
            nonlocal now
            now += seconds
            self.b.reap_leases(now)
            if now - start > 120:
                raise asyncio.CancelledError

        loop = types.SimpleNamespace(run_in_executor=execute)
        clock = types.SimpleNamespace(get_running_loop=lambda: loop, sleep=step)
        with mock.patch.object(proxy, "claimed", return_value={"prefix": "/c/1"}), \
                mock.patch.object(proxy, "ctl", beat), mock.patch.object(proxy, "asyncio", clock), \
                mock.patch.object(broker, "time", types.SimpleNamespace(monotonic=lambda: now)), \
                self.assertRaises(asyncio.CancelledError):
            asyncio.run(proxy.heartbeat())
        self.assertEqual(self.claim["state"], "live")
        self.calls.assert_not_called()


class Record(unittest.TestCase):
    def test_new_or_reused_is_always_said(self):
        f = broker.process_of
        self.assertEqual([f({}), f({"forked": {"from": None, "why_not": "x"}, "level": "worker"}), f({"forked": {"from": "start"}, "sim": {"kept": False}}),
                          f({"forked": {"from": "app"}, "level": "config", "sim": {"kept": True}}), f({"level": "config", "sim": {"kept": False}})], ["new", "new", "start", "kept", "new"])


class Caps(unittest.TestCase):
    def argv(self, engine="docker", ns="auto", private=True):
        with tempfile.TemporaryDirectory() as d:
            a = types.SimpleNamespace(state=d, engine=engine, ns=ns, max_workers=1, gpu=None, cpus=0, worker_idle=None)
            b = broker.Broker(a)
            inst = broker.Instance("s", {"name": "s", "runtime": {"private": private}, "image": {"ref": "image"}}, d)
            Path(inst.sock).touch()
            with mock.patch.object(subprocess, "run", return_value=types.SimpleNamespace(returncode=0)) as run, \
                    mock.patch.object(broker.uds, "call"):
                b._boot(inst)
                self.assertIsNone(inst.error)
                argv = run.call_args.args[0]
                b.instances["s"] = [inst]
                b.stop_all()
                self.assertIn("-v", run.call_args.args[0])
                if engine == "docker":
                    self.assertNotIn("-t", run.call_args.args[0])
                return argv

    def test_private_roots_are_disposable(self):
        argv = self.argv()
        self.assertIn("/simshare/work", [argv[i + 1] for i, v in enumerate(argv) if v == "-v"])
        self.assertEqual(argv[argv.index("--work") + 1], "/simshare/work")

    def test_apparmor_exception_requires_enabled_module(self):
        with mock.patch.object(os.path, "exists", return_value=True):
            for flag in ("Y", "N", None):
                with self.subTest(flag=flag), mock.patch("builtins.open", mock.mock_open(read_data=f"{flag}\n")) as read:
                    if flag is None:
                        read.side_effect = PermissionError()
                    args = broker.isolation_args("auto", True, True)
                    self.assertEqual("apparmor=unconfined" in args, flag == "Y")

    def test_namespace_caps(self):
        for engine in ("docker", "podman"):
            for ns, private in (("off", True), ("auto", False), ("auto", True)):
                argv = self.argv(engine, ns, private)
                self.assertIn("--cap-drop", argv)
                self.assertIn("ALL", argv)
                caps = {argv[i + 1] for i, v in enumerate(argv) if v == "--cap-add"}
                wanted = {"CHOWN", "DAC_OVERRIDE", "FOWNER"}
                if ns == "auto":
                    wanted.update(("SYS_ADMIN", "NET_ADMIN"))
                    if private:
                        wanted.add("SYS_CHROOT")
                self.assertEqual(caps, wanted)
                if engine != "docker" or ns == "off":
                    self.assertNotIn("apparmor=unconfined", argv)

    def test_socket_belongs_to_host_directory_owner(self):
        with mock.patch.object(uds.os, "stat", return_value=types.SimpleNamespace(st_uid=123)), \
                mock.patch.object(uds.os, "geteuid", return_value=0), mock.patch.object(uds.os, "chown") as owner, \
                mock.patch.object(uds.os, "chmod") as mode:
            uds.private_socket("trial/rcb.sock")
        owner.assert_called_once_with("trial/rcb.sock", 123, -1, follow_symlinks=False)
        mode.assert_called_once_with("trial/rcb.sock", 0o600)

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
        self.default_wait = self.p.full_wait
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

    def test_dead_claim_frees_a_full_service_before_timeout(self):
        b = broker.Broker(types.SimpleNamespace(state=self.d, engine="local", hb_ttl=broker.HB_TTL,
                                                lease_max=3600, lease_idle=3600))
        t = b._trial("t", self.d, {"spec": "s"}, self.d)
        t.update(pool=True, claims={})
        b.trials["t"] = t
        b.claim(t)
        x = t["claims"]["1"]
        x.update(state="live", inst=broker.Instance("i", {"name": "s"}, self.d))
        w = self.add("busy")
        self.add("busy")
        self.p.sessions[x["tid"]] = dict(self.body(x["tid"]), wid=w.wid, restarts=0)
        self.p.full_wait = self.default_wait
        now = start = x["last_hb"]
        poll = start + broker.HB_REAP

        def tick(dt):
            nonlocal now, poll
            now += dt
            if now >= poll:
                poll += broker.HB_REAP
                reap_and_wait(b, now)

        def call(sock, method, path, body, **kw):
            return self.p.route(method, path, body)
        with mock.patch.object(broker.uds, "call", call), mock.patch.object(time, "time", lambda: now), \
                mock.patch.object(time, "sleep", tick):
            self.assertEqual(self.p.place("A")[1], "cold")
        self.assertEqual(x["state"], "expired")
        self.assertLessEqual(now - start + 2, 34)  # allow the full quit grace period
        self.assertNotIn(w.wid, self.p.workers)

    def test_discard_does_not_wait_for_a_collect_hook(self):
        w = self.add("busy")
        self.p.sessions["a"] = dict(self.body("a"), wid=w.wid, restarts=0)
        w.wait = mock.Mock(return_value=None)
        self.p.kill = sessiond.Sessiond.kill.__get__(self.p)
        w.proc.wait = mock.Mock(side_effect=[subprocess.TimeoutExpired("worker", 2), 0])
        w.proc.kill = mock.Mock()
        self.p.close("a", {"discard": True})
        w.wait.assert_not_called()
        self.assertLessEqual(w.proc.wait.call_args_list[0].args[0], 2)
        w.proc.kill.assert_called_once()
        self.assertNotIn(w.wid, self.p.workers)

    def test_return_nested_trial_directories_without_following_links(self):
        trial = Path(self.d, "trial")
        nested = trial / "data/private"
        nested.mkdir(parents=True)
        nested.chmod(0o500)
        other = Path(self.d, "outside")
        other.mkdir(mode=0o500)
        (nested.parent / "link").symlink_to(other)
        sessiond.return_dirs(str(trial))
        self.assertEqual(nested.stat().st_mode & 0o700, 0o700)
        self.assertEqual(other.stat().st_mode & 0o700, 0o500)

    def test_cleanup_retry_releases_kept_start_once(self):
        ways = {"start": "a"}
        self.p.sessions["a"] = dict(self.body("a"), wid=None, ways=ways)
        with mock.patch.object(self.p.open_sims, "done") as done, \
                mock.patch.object(sessiond, "return_dirs", side_effect=[PermissionError(), None]):
            with self.assertRaises(PermissionError):
                self.p.close("a", {})
            self.assertEqual(self.p.close("a", {})[0], 200)
            done.assert_called_once_with(ways)

    def test_host_can_read_private_records_without_following_links(self):
        trial = Path(self.d, "trial")
        external = Path(self.d, "unrelated")
        external.touch(mode=0o600)
        for name in ("data", "ctl"):
            root = trial / name
            root.mkdir(parents=True)
            for file in ("final.json", "env_session.json"):
                (root / file).touch(mode=0o600)
            (root / "sub").mkdir()
            (root / "sub/final.json").symlink_to(external)
        sessiond.return_dirs(str(trial))
        for record in trial.glob("*/*.json"):
            self.assertEqual(record.stat().st_mode & 0o777, 0o644)
        self.assertEqual(external.stat().st_mode & 0o777, 0o600)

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
    def test_uds_backlog(self):
        self.assertGreaterEqual(uds.UnixHTTPServer.request_queue_size, 128)

    def test_uds_burst(self):
        import errno
        from concurrent.futures import ThreadPoolExecutor

        path = os.path.join(self.enterContext(tempfile.TemporaryDirectory()), "burst.sock")
        start = threading.Barrier(32, timeout=10)

        def call(i):
            start.wait()
            return uds.call(path, "GET", f"/{i}", timeout=10)

        try:
            server = self.enterContext(uds.serve(path, lambda m, u, b: (200, {"url": u})))
            self.addCleanup(server.shutdown)
            with ThreadPoolExecutor(max_workers=32) as pool:
                self.assertEqual(list(pool.map(call, range(32))), [(200, {"url": f"/{i}"}) for i in range(32)])
        except PermissionError as exc:
            if exc.errno == errno.EPERM:
                self.skipTest(f"Unix sockets blocked: {exc}")
            raise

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


if __name__ == "__main__":
    unittest.main()
