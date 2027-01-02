#!/usr/bin/env python3
"""client.py against a stand-in broker (no engine): one address over reset and switch, every episode
its own lease, the old lease dropped, a failed start is an error and never a result, nothing left behind after close."""
import json, os, shutil, socket, sys, tempfile, threading, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import example  # noqa: E402
import uds  # noqa: E402

attach, client = example.module("attach"), example.module("client")
A, B = "count-a", "count-b"


class Client(unittest.TestCase):
    def setUp(self):
        self.state = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.state, True)
        self.dropped, self.fail, self.servers = [], False, []
        self.servers.append(uds.serve(str(self.state / "broker.sock"), self.broker))
        self.addCleanup(lambda: [s.server_close() for s in self.servers])
        self.tasks = {n: example.make(self.state / "tasks", n) for n in (A, B)}
        self.enterContext(mock.patch.object(attach, "attach", self.attach))

    def broker(self, m, p, b):
        if m == "DELETE":
            self.dropped.append(p.rsplit("/", 1)[-1])
            return 200, {"released": True}
        return 200, {}

    def attach(self, copy, state, tid, **_):
        d = state / "trials" / tid; (d / "data").mkdir(parents=True)
        name = copy.name.encode()

        def ctl(m, p, b):
            if p == "/start":
                return (500, {"started": False, "reason": "x"}) if self.fail else (200, {"started": True, "level": "worker"})
            if p == "/finalize":
                (d / "data" / "final.json").write_text(json.dumps({"task": copy.name}))
            return 200, {}
        self.servers.append(uds.serve(str(d / "ctl.sock"), ctl))
        s = socket.socket(socket.AF_UNIX)
        with uds.short(str(d / "rcb.sock")) as p:
            s.bind(p)
        s.listen(8); self.addCleanup(s.close)

        def serve():
            while True:
                try:
                    c, _ = s.accept()
                except OSError:
                    return
                c.recv(10); c.sendall(name); c.close()
        threading.Thread(target=serve, daemon=True).start()
        return {"trial_dir": str(d)}

    def seeds(self, task, seed, out):
        if seed == 987654:
            raise client.SimError("no such seed")
        d = Path(shutil.copytree(task, out / task.name)); (d / "environment/sim/start.json").write_text(json.dumps({"x": seed})); return d

    def ask(self, path):
        with socket.socket(socket.AF_UNIX) as c:
            c.settimeout(10); c.connect(path); c.sendall(b"hi")
            return b"".join(iter(lambda: c.recv(100), b"")).decode()

    def test_life(self):
        with client.Sims(self.state, seeds=self.seeds, find=lambda n: self.tasks.get(n, self.state / "none")) as sims:
            s = sims.open(A); path = s.socket
            self.assertEqual((self.ask(path), s.result()["task"]), (A, A))
            s.switch(B, seed=1)
            self.assertEqual((s.socket, self.ask(path), s.seed, len(self.dropped)), (path, B, 1, 1))
            s.reset()
            self.assertEqual((s.seed, s.task.name, len(self.dropped)), (1, B, 2))
            self.assertEqual(len(list((self.state / "trials").iterdir())), 1)
        self.assertEqual((len(self.dropped), os.path.exists(path), list((self.state / "trials").iterdir())), (3, False, []))

    def test_failures(self):
        with client.Sims(self.state, seeds=self.seeds, find=lambda n: self.tasks.get(n, self.state / "none")) as sims:
            s = sims.open(A)
            with self.assertRaises(FileNotFoundError):
                s.switch("no-such-task")
            self.assertEqual(self.ask(s.socket), A)                 # the running episode is untouched
            with self.assertRaises(client.SimError):
                s.reset(seed=987654)
            self.assertEqual(self.ask(s.socket), A)
            self.fail = True
            with self.assertRaises(client.SimError):
                s.reset()
            self.assertIsNone(s.trial)
            with self.assertRaises(client.SimError):
                sims.open(B)
            self.assertEqual(len(sims.sessions), 1)


if __name__ == "__main__":
    unittest.main()
