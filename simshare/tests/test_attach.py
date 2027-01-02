#!/usr/bin/env python3
"""Reading a task and attaching a copy of it, without an engine: what is the container's and what the session's, what can't share, what is
written, and that a refused copy stays as it was."""
import json, os, shutil, sys, tempfile, tomllib, unittest
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import example  # noqa: E402

at, store, task = example.module("attach"), example.module("store"), example.module("task")
IMAGE = store.Store.image
STAGES = "FROM a:1 AS files\nFROM b:1\nRUN make\nENV Z=1\nCOPY . /srv/\nCOPY --from=c:1 /x.py /srv/x.py\nWORKDIR /tmp\n"


def files(d: Path) -> dict:
    return {str(p.relative_to(d)): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


class Read(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup); self.d = Path(d.name)

    def test_the_two_parts(self):
        a, b = (task.read_task(example.make(self.d, n, x, STAGES)) for n, x in (("a", 0), ("b", 1)))
        self.assertEqual(a.environment.key, b.environment.key)                       # one container for both
        self.assertIn("RUN make", a.environment.recipe); self.assertNotIn("COPY . /srv/", a.environment.recipe)
        self.assertEqual([(c.dest, c.image) for c in a.copies], [("/srv/", None), ("/srv/x.py", "c:1"), ("/srv/start.json", None)])
        self.assertEqual((a.env, a.cwd, a.command, a.restarts, a.records), ({"Z": "1", "TASK": "a"}, "/tmp", ["python", "/srv/server.py"], 3, ("/data",)))
        self.assertEqual(task.read_task(example.make(self.d, "c", restart="no")).restarts, 0)

    def test_what_cannot_share(self):
        for text, why in (("FROM a\nCOPY x /x\nUSER bob\n", "USER"), ("FROM a\nONBUILD RUN true\n", "ONBUILD")):
            (self.d / "Dockerfile").write_text(text)
            with self.assertRaisesRegex(task.Unsupported, why):
                task.read_dockerfile(self.d)
        t = example.make(self.d); c = t / "environment/docker-compose.yaml"; whole = c.read_text()
        for line, why in (("    network_mode: host", "network_mode"), ("    ipc: host", "ipc"), ("    volumes: [/x:/y]", "writable host")):
            c.write_text(whole.split("    volumes:")[0] + line + "\n")
            with self.assertRaisesRegex(task.Unsupported, why):
                task.read_task(t)
        own = "".join(f"  {o}: {{volumes: ['gate:/g:ro', 'seen:/s:ro']}}\n" for o in ("practice",)) + "  rcb_monitor: {volumes: ['seen:/s']}\n"
        with_volumes = lambda v: whole.rstrip("\n") + f"\n      - {v}\n" + own + "volumes: {gate: , seen: }\n"  # noqa: E731
        c.write_text(with_volumes("gate:/g"))
        with self.assertRaisesRegex(task.Unsupported, r"shares a volume with another service: gate \(practice\)"):
            task.read_task(t)
        c.write_text(with_volumes("seen:/s:ro")); self.assertEqual(task.read_task(t).scratch, ("/s",))      # the monitor's: it only watches
        c.write_text("services: {main: {}}\n")
        with self.assertRaisesRegex(task.Unsupported, "no simulator service"):
            task.read_task(t)


class Export(unittest.TestCase):
    def test_read_only_partial_export_preserves_original_error(self):
        def remove(path, ignore_errors=False):
            if path.exists() and not ignore_errors:
                raise PermissionError("read-only directory")

        with tempfile.TemporaryDirectory() as d:
            st = store.Store(Path(d), "engine")
            with mock.patch.object(st, "have", return_value=True), mock.patch.object(store.shutil, "rmtree", remove), \
                    mock.patch.object(store.subprocess, "Popen") as export, mock.patch.object(store, "run", return_value="id"):
                export.return_value.__enter__.return_value.wait.return_value = 1
                with self.assertRaisesRegex(RuntimeError, "export of image failed"):
                    st.files_of("image")

    def test_literal_arguments_and_export_failure(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            engine = root / "engine ; false '"
            engine.write_text("""#!/bin/sh
case "$1" in
  create) echo "id ; false '" ;;
  export) test "$2" = "id ; false '" || exit 3
          tar -cf - -C "$(dirname "$0")" sample
          exit "${EXPORT_STATUS:-0}" ;;
  rm) touch "$(dirname "$0")/removed" ;;
esac
""")
            engine.chmod(0o700)
            (root / "sample").write_text("ok")
            st = store.Store(root, str(engine))
            self.assertEqual((st.files_of("one") / "sample").read_text(), "ok")
            (root / "removed").unlink()
            with mock.patch.dict(os.environ, EXPORT_STATUS="1"), self.assertRaises(RuntimeError):
                st.files_of("two")
            self.assertTrue((root / "removed").exists())
            self.assertEqual(len(list((root / "files").iterdir())), 1)


class Attach(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(); self.addCleanup(d.cleanup); self.d = Path(d.name)
        self.state = self.d / "state"; self.state.mkdir()
        self.enterContext(mock.patch.object(store.Store, "image", lambda s, e, *more: "localhost/x"))
        self.t = example.make(self.d / "tasks", "count-a", 2.0)
        self.c = Path(shutil.copytree(self.t, self.d / "copy" / self.t.name))

    def test_drop_requires_confirmation_for_a_mounted_trial(self):
        trial = self.state / "trials" / "t"
        trial.mkdir(parents=True)
        (trial / "ctl.sock").touch()
        for reply in (TimeoutError(), (503, {}), (404, {}), (200, {})):
            with mock.patch.object(at.uds, "call", side_effect=[reply]):
                at.drop(self.state, "t")
            self.assertTrue(trial.is_dir(), reply)
        with self.assertRaises(at.CannotShare):
            at.attach(self.c, self.state, "t", lease=False)
        self.assertTrue((trial / "ctl.sock").exists())
        with mock.patch.object(at.uds, "call", return_value=(200, {"released": True})):
            at.drop(self.state, "t")
            at.drop(self.state, "t")
        self.assertFalse(trial.exists())

    def test_locked_rejects_symlink_to_the_original_directory(self):
        trial = self.state / "trial"
        trial.mkdir()
        original = self.state / "original"

        def swap(*args):
            trial.rename(original)
            trial.symlink_to(original)

        with mock.patch.object(at.fcntl, "flock", swap), at._locked(trial) as current:
            self.assertFalse(current)

    def test_selinux_enforcement_matches_on_service_and_proxy(self):
        broker = example.module("broker")
        for flag in ("1", "0"):
            def read(path, *args, **kwargs):
                if str(path) == "/sys/fs/selinux/enforce":
                    return mock.mock_open(read_data=flag)()
                return real_open(path, *args, **kwargs)

            real_open = open
            copy = Path(shutil.copytree(self.t, self.d / flag / self.t.name))
            with mock.patch("builtins.open", read):
                at.attach(copy, self.state, "trial" + flag, lease=False)
                args = broker.isolation_args("off", False, False)
            sim = yaml.safe_load((copy / "environment/docker-compose.yaml").read_text())["services"]["sim"]
            self.assertEqual(sim.get("security_opt", []), ["label=disable"] if flag == "1" else [])
            self.assertEqual("label=disable" in args, flag == "1")

    def test_existing_state_and_trial_are_private(self):
        self.state.chmod(0o755)
        at.attach(self.c, self.state, "t", lease=False)
        for path in (self.state, self.state / "trials/t"):
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)

    def test_what_is_written(self):
        before = files(self.t)
        for reuse, pool in (("", False), ("start", True)):
            c = Path(shutil.copytree(self.t, self.d / f"copy{pool}" / self.t.name))
            out = at.attach(c, self.state, f"t{pool}", lease=False, reuse=reuse, pool=pool)
            s = json.loads((self.state / "trials" / f"t{pool}" / "session.json").read_text()); self.assertEqual(s, out["session"])
            spec = json.loads((self.state / "specs" / f"{s['spec']}.json").read_text())
            self.assertEqual((spec["runtime"]["private"], spec["reuse"]["level"], s.get("reuse"), s["pool"]), (True, "none", reuse or None, pool))
            self.assertEqual("keep_starts" in spec["capacity"], bool(reuse))
            self.assertEqual(json.loads((Path(out["trial_dir"]) / "cfg/layer/srv/start.json").read_text()), {"x": 2.0})
            self.assertEqual((s["collect"], s["command"]), ("python3 /srv/end.py", ["python", "/srv/server.py"]))
            toml = tomllib.loads((c / "task.toml").read_text())
            self.assertEqual(toml["verifier"]["collect"][0]["command"], "sh /simshare/trial/proxy/finalize.sh")
            self.assertEqual((Path(out["trial_dir"]) / "proxy/own.sh").read_text(), "python3 /srv/end.py\n")
            self.assertIn({"source": s["records"] + "/env_session.json", "service": "sim"}, toml["artifacts"])
            sim = yaml.safe_load((c / "environment/docker-compose.yaml").read_text())["services"]["sim"]
            whole = yaml.safe_load((self.t / "environment/docker-compose.yaml").read_text())["services"]["sim"]       # everything of the task's own service is still there
            if at.broker.selinux_enforcing():
                whole["security_opt"] = ["label=disable"]
            self.assertEqual({k: v for k, v in sim.items() if k not in ("command", "environment", "volumes")}, {k: v for k, v in whole.items() if k not in ("command", "environment", "volumes")})
            self.assertEqual(sim["command"], ["sh", "/simshare/trial/proxy/run.sh", "python", "/srv/server.py"])
            self.assertEqual({k: v for k, v in sim["environment"].items() if k != "SIMSHARE_START_S"}, {"TASK": "count-a", **({"SIMSHARE_POOL": "1"} if pool else {})})
            self.assertEqual(sim["volumes"][:-2], whole["volumes"])
        self.assertEqual(files(self.t), before)

    def test_another_seed_is_another_start(self):
        keys = []
        for x in (1, 1, 2):
            shutil.rmtree(self.c); shutil.copytree(self.t, self.c); (self.c / "environment/sim/start.json").write_text(f'{{"x": {x}}}')
            s = at.attach(self.c, self.state, "t", lease=False, reuse="start")["session"]; keys.append((s["spec"], s["start_key"]))
        self.assertEqual(keys[0], keys[1]); self.assertEqual(keys[0][0], keys[2][0]); self.assertNotEqual(keys[0][1], keys[2][1])

    def test_a_record_outside_data(self):
        for d in (self.t, self.c):
            (d / "task.toml").write_text((d / "task.toml").read_text().replace("/data/", "/out/"))
        out = at.attach(self.c, self.state, "t", lease=False)
        sim = yaml.safe_load((self.c / "environment/docker-compose.yaml").read_text())["services"]["sim"]
        self.assertEqual(sim["environment"]["SIMSHARE_RECORDS"], "/out"); self.assertIn(f"{out['trial_dir']}:/simshare/trial", sim["volumes"])

    def test_how_the_own_command_is_kept(self):
        """compose's and the image's own rules: an entrypoint, no command, a list, a health check a runner waits for, no collect hook."""
        c = self.c / "environment/docker-compose.yaml"; whole = c.read_text(); wrap = ["sh", "/simshare/trial/proxy/run.sh"]

        def sim(change, dockerfile=None):
            shutil.rmtree(self.c); shutil.copytree(self.t, self.c); c.write_text(change(whole))
            if dockerfile:
                (self.c / "environment/sim/Dockerfile").write_text(dockerfile)
            at.attach(self.c, self.state, "t", lease=False)
            return yaml.safe_load(c.read_text())["services"]["sim"]
        line = "    command: python /srv/server.py\n"
        s = sim(lambda x: x.replace(line, "    entrypoint: [a, b]\n    command: [c, \"$$X\"]\n")); self.assertEqual((s["entrypoint"], s["command"]), ([*wrap, "a", "b"], ["c", "$$X"]))
        s = sim(lambda x: x.replace(line, ""), f"FROM {example.IMAGE}\nCOPY . /srv/\nENTRYPOINT [\"e\"]\nCMD [\"$Y\"]\n"); self.assertEqual((s["entrypoint"], s.get("command")), ([*wrap, "e", "$$Y"], None))
        s = sim(lambda x: x.replace(line, line + "    healthcheck: {test: [CMD, x], start_period: 1m30s}\n")); self.assertEqual(s["healthcheck"]["start_period"], "1950s")
        s = sim(lambda x: x.replace('environment: {TASK: "count-a"}', "environment: [TASK=count-a]")); self.assertEqual(s["environment"][0], "TASK=count-a")
        (self.c / "task.toml").write_text('artifacts = [{ source = "/data/", service = "sim" }]\n'); at.attach(self.c, self.state, "u", lease=False, task=self.t)
        self.assertEqual(tomllib.loads((self.c / "task.toml").read_text())["verifier"]["collect"][0]["service"], "sim")

    def test_a_prebuilt_image_is_not_built_again(self):
        calls = []

        def ran(argv, **k):
            calls.append([str(x) for x in argv[1:3]]); return mock.Mock(returncode=0 if argv[1] == "pull" else 1, stdout="", stderr="")
        t = example.make(self.d / "p", "p", 0, STAGES); c = t / "environment/docker-compose.yaml"
        c.write_text(c.read_text().replace("build: {context: sim}", "build: {context: sim, cache_from: [ready:1]}"))
        x = task.read_task(t); self.assertEqual(x.prebuilt, "ready:1"); mock.patch.stopall()
        with mock.patch.object(store.subprocess, "run", ran):
            self.assertEqual(IMAGE(store.Store(self.state, "podman"), x.environment, x.prebuilt), "ready:1")
        self.assertIn(["pull", "ready:1"], calls); self.assertNotIn("build", [a[0] for a in calls])

    def test_a_refused_copy_is_as_before(self):
        before = files(self.c)
        with mock.patch.object(at.reader, "read_task", side_effect=task.Unsupported("no")), self.assertRaisesRegex(at.CannotShare, "no"):
            at.attach(self.c, self.state, "t", lease=False)
        with mock.patch.object(at.uds, "call", return_value=(409, {"error": "full"})), self.assertRaisesRegex(at.CannotShare, "full"):
            at.attach(self.c, self.state, "t")
        with self.assertRaises(ValueError):
            at.attach(self.c, self.state, "t", lease=False, reuse="yes")
        self.assertEqual(files(self.c), before)

    def test_a_plugin(self):
        p = self.d / "keeps.py"; p.write_text("x = 1\n")
        s = at.attach(self.c, self.state, "t", lease=False, plugin={"path": str(p), "level": "seed", "cache_dirs": ["/c"], "processes": 2, "keep_s": 99, "wait_s": 5})["session"]
        spec = json.loads((self.state / "specs" / f"{s['spec']}.json").read_text())
        self.assertEqual((spec["reuse"]["plugin"], spec["reuse"]["level"], spec["runtime"]["plugin"], spec["runtime"]["cache_dirs"]),
                         ("/simshare/plugin/keeps.py", "seed", str(p), ["/c"]))
        self.assertEqual(spec["runtime"]["shm_mb"], 64)
        cap = spec["capacity"]; self.assertEqual((cap["max_workers"], cap["idle_ttl_s"], cap["inst_idle_s"], cap["full_wait_s"]), (2, 99, 99, 5))
        shutil.rmtree(self.c); shutil.copytree(self.t, self.c)
        self.assertNotEqual(at.attach(self.c, self.state, "u", lease=False)["session"]["spec"], s["spec"])      # never one container with and without
        shutil.rmtree(self.c); shutil.copytree(self.t, self.c); f = self.c / "environment/sim/Dockerfile"; f.write_text(f.read_text().replace("COPY . /srv/", "COPY . /opt/x/"))
        with self.assertRaisesRegex(at.CannotShare, "/srv"):
            at.attach(self.c, self.state, "v", lease=False, plugin={"path": str(p)}, task=self.c)


if __name__ == "__main__":
    unittest.main()
