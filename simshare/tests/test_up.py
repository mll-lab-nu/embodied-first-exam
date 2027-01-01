#!/usr/bin/env python3
"""up / drop: what a trainer without a service manager calls. One broker per state directory, however many ask at once; a dropped
trial leaves nothing; the engine is a stand-in, so no container starts."""
import json, os, shutil, signal, subprocess, sys, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]


class UpDrop(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d, True)
        self.engine = self.d / "engine"; self.engine.write_text("#!/bin/sh\nexit 0\n"); self.engine.chmod(0o755)
        self.state = self.d / "s"

    def run_(self, *a) -> list:
        return [sys.executable, str(HERE), *a, "--state", str(self.state)]

    def test_one_broker(self):
        ps = [subprocess.Popen(self.run_("up", "--engine", str(self.engine), "--cpus", "2", "--lease-s", "3600"), stdout=subprocess.PIPE, text=True) for _ in range(4)]
        out = sorted(p.communicate(timeout=90)[0].strip() for p in ps)
        started = [x for x in out if x.startswith("started ")]
        for x in started:
            self.addCleanup(os.kill, int(x.split()[1]), signal.SIGTERM)
        self.assertEqual((len(started), out.count("up")), (1, 3), out)
        t = self.state / "trials" / "t1"; t.mkdir(parents=True); (t / "session.json").write_text(json.dumps({}))
        self.assertEqual(subprocess.run(self.run_("drop", "--trial-id", "t1"), capture_output=True, timeout=90).returncode, 0)
        self.assertFalse(t.exists())

    def test_drop_without_a_broker_and_a_bad_name(self):
        t = self.state / "trials" / "t1"; t.mkdir(parents=True)
        self.assertEqual(subprocess.run(self.run_("drop", "--trial-id", "t1"), capture_output=True, timeout=90).returncode, 0)
        self.assertFalse(t.exists())
        t.mkdir()
        self.assertNotEqual(subprocess.run(self.run_("drop", "--trial-id", "../trials"), capture_output=True, timeout=90).returncode, 0)
        self.assertTrue(t.exists())

    def test_lease_limits_and_dedicated_broker_exit(self):
        import time
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import example  # noqa: E402
        broker = example.module("broker")

        self.assertEqual(broker.lease_limits(10000, 86400), (7200, 86400))
        self.assertEqual(broker.lease_limits(7200, 600), (600, 600))
        self.assertEqual(broker.lease_limits(300, 600), (300, 600))
        for bad in ((0, 60), (-1, 60), (60, 0), (60, -1), (60, 86401)):
            with self.assertRaises(ValueError):
                broker.lease_limits(*bad)

        # Reject out-of-range lease-s before starting a broker.
        bad_run = subprocess.run(self.run_("up", "--engine", str(self.engine), "--lease-s", "86401"), capture_output=True, text=True, timeout=30)
        self.assertNotEqual(bad_run.returncode, 0)

        # A dedicated broker started with --lease-s exits after one maximum lease.
        out = subprocess.check_output(self.run_("up", "--engine", str(self.engine), "--lease-s", "1"), text=True, timeout=30).strip()
        self.assertTrue(out.startswith("started "), out)
        pid = int(out.split()[1])
        end = time.time() + 10
        while time.time() < end:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            os.kill(pid, signal.SIGTERM)
            self.fail(f"dedicated broker {pid} did not exit after its lease")


if __name__ == "__main__":
    unittest.main()
