"""Self-test (CPU, standard library only): the formal program's isolation where uid 65534 is not mapped (issue #619).

The privileged verifier (a task's tests/trusted/tools/fullsim/formal.py, turn.py for the turn sports) runs the
submitted program as `nobody` (uid 65534). A rootless container that maps one uid has no such uid; the verifier then
runs the program in tools/fullsim/isolation.py's Landlock fallback. Checked on a task's own copies:

1. the copies: isolation.py, program.py, formal.py and worker.py are one version in every privileged task (and
   formal.py / worker.py equal the files image's sources);
2. detection: /proc/self/uid_map parsing;
3. formal.evaluate (the simulator stubbed, ended right after the decision): a mapped uid chowns the scratch to 65534
   and passes identity 65534 exactly as before, and records "uid-drop"; an unmapped uid or a chown that says EINVAL
   selects the fallback ("landlock-fallback" in reward.json / diagnostics.json); a missing kernel feature
   (Landlock ABI < 4) is the verifier's error (infra_error 1), and the program never starts;
4. Program with a mapped uid: Popen exactly as before (user / group 65534, no supplementary groups, no preexec);
5. the fallback for real (Landlock ABI >= 4; this process plays root): the program cannot read the trusted tree, write
   the verifier's output, signal the verifier or prlimit it, or set up io_uring; in its read trees (here the public
   dev tree) it reads what `nobody` could have read and nothing else (a 0600 file and a 0700 directory of this uid
   stay closed, a 0644 sibling open); it can write its scratch; a daemon it leaves behind is ended by the verifier's
   sweep;
6. the mark's assumption: a process below the verifier that already carries a seccomp filter of its own makes
   Fallback.start() refuse (fail closed); a failure while setting the fallback up is SandboxUnavailable (infra).

    python3 embodied_first_exam/benchmarks/embodied-olympics-match/uid_fallback_selftest.py
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]


def nobody_reaches(path: str) -> bool:
    """Whether `nobody` could pass through every directory above `path` (the fallback gives no more)."""
    p = os.path.realpath(path)
    while p != "/":
        p = os.path.dirname(p)
        if not os.stat(p).st_mode & 0o001:
            return False
    return True


def sandbox_python() -> str | None:
    """An interpreter `nobody` could run, with its standard library (the fallback reads what nobody could)."""
    for exe in (sys.executable, "/usr/bin/python3"):
        try:
            prefix = subprocess.run([exe, "-I", "-c", "import sys; print(sys.base_prefix)"], capture_output=True,
                                    text=True, timeout=30).stdout.strip()
        except OSError:
            continue
        if prefix and nobody_reaches(os.path.realpath(exe)) and nobody_reaches(os.path.join(prefix, "lib")):
            return exe
    return None


def tmp_base() -> str | None:
    """A temporary directory `nobody` could pass through (the test's trees must be as a verifier's are)."""
    for base in (tempfile.gettempdir(), "/tmp", "/var/tmp", "/dev/shm"):
        if os.path.isdir(base) and nobody_reaches(os.path.join(base, "x")):
            return base
    return None

sys.path.insert(0, str(REPO / "scripts"))
from task_conventions import iter_tasks, task_dir  # noqa: E402

TASK = task_dir("embodied-olympics-match-badminton-match-i04-privileged")
TRUSTED, DEV = TASK / "tests/trusted", TASK / "tests/dev"
SOURCE = HERE / "privileged/environment/fullsim/tools/fullsim"


class Stop(Exception):
    pass


class Patch:
    def __init__(self, *triples):
        self.triples, self.saved = triples, []

    def __enter__(self):
        for obj, name, value in self.triples:
            self.saved.append((obj, name, getattr(obj, name)))
            setattr(obj, name, value)
        return self

    def __exit__(self, *exc):
        for obj, name, value in reversed(self.saved):
            setattr(obj, name, value)


def copies() -> None:
    def sha(p):
        return hashlib.sha256(p.read_bytes()).hexdigest()
    tasks = [t for t in iter_tasks() if t.name.startswith("embodied-olympics-match-") and t.name.endswith("-privileged")]
    assert len(tasks) >= 12, tasks
    for name in ("isolation.py", "program.py", "formal.py", "worker.py"):
        found = {sha(p) for t in tasks for p in t.glob(f"*/**/tools/fullsim/{name}")}
        if (SOURCE / name).is_file():
            found.add(sha(SOURCE / name))
        assert len(found) == 1, (name, found)


def load_formal():
    """tools.fullsim.formal from the task's trusted tree, with the simulator's modules stubbed."""
    for k in [k for k in sys.modules if k == "tools" or k.startswith(("tools.", "core"))]:
        del sys.modules[k]
    sys.path.insert(0, str(TRUSTED))
    core, realtime, sport = (types.ModuleType(n) for n in ("core", "core.realtime", "core.sport"))
    realtime.RealtimeService = type("RealtimeService", (), {})
    sport.Refused = type("Refused", (Exception,), {})
    adapter, session = types.ModuleType("tools.fullsim.adapter"), types.ModuleType("tools.fullsim.session")
    adapter.load = lambda sport: types.SimpleNamespace(SLOWDOWN=1, MATCH_WALL_S=60, LEVELS=(1,), READY_TIMEOUT_S=5,
                                                       REPLAY_TIMEOUT_S=5, SPORT=sport, MAX_COMMANDS=1, EVERY=1,
                                                       truth=None)

    def match_config(*a, **k):                  # the first trusted step after the decision: stop here
        raise Stop("stub simulator")
    session.__dict__.update(FROZEN="test", ROOT=TRUSTED, match_config=match_config, plain=lambda x: x,
                            plugin=None, plugin_path=None)
    sys.modules.update({"core": core, "core.realtime": realtime, "core.sport": sport,
                        "tools.fullsim.adapter": adapter, "tools.fullsim.session": session})
    import tools.fullsim.formal as formal
    import tools.fullsim.isolation as isolation
    import tools.fullsim.program as program
    return formal, isolation, program


class FakeRoot(os.PathLike):
    """The trusted tree as the formal check wants it (root-owned, mode 0700), at a real directory."""

    def __init__(self, path):
        self.path = str(path)

    def __fspath__(self):
        return self.path

    def stat(self):
        return types.SimpleNamespace(st_uid=0, st_mode=0o40700)


def detection(iso, d: Path) -> None:
    for text, want in (("0 1013 1\n", False), ("0 0 4294967295\n", True), ("0 1013 1\n1 100000 65536\n", True)):
        (d / "uid_map").write_text(text)
        assert iso.uid_mapped(65534, str(d / "uid_map")) is want, text
    assert iso.uid_mapped(65534, str(d / "nonexistent")) is True


def evaluate_modes(formal, iso, d: Path) -> None:
    policy = d / "policy"
    policy.mkdir()
    (policy / "program.py").write_text("def make_policy(initial):\n    return None\n")
    (policy / "uid_map").write_text("0 0 4294967295\n")           # the agent's files decide nothing
    trusted = d / "trusted"
    trusted.mkdir()

    def run(label, mapped, chown, extra=()):
        calls = []

        def rec_chown(path, uid, gid):
            calls.append(("chown", str(path), uid, gid))
            if chown is not None:
                raise chown

        def no_program(*a, **k):
            raise AssertionError("the program started")
        with Patch((os, "geteuid", lambda: 0), (os, "chown", rec_chown), (formal, "uid_mapped", lambda uid: mapped),
                   (formal, "ROOT", FakeRoot(trusted)), (formal, "Program", no_program), *extra):
            res = formal.evaluate(policy, d / label, sport="stub", level=1, seed=1, dev_root=DEV)
        diag = json.loads((d / label / "diagnostics.json").read_text())
        return res, diag, calls

    res, diag, calls = run("mapped", True, None)
    assert [c[2:] for c in calls] == [(65534, 65534)] and calls[0][1].endswith("/scratch"), calls
    assert diag["isolation"] == "uid-drop" and res["isolation_fallback"] == 0, (res, diag)
    assert res["infra_error"] == 1 and "stub simulator" in diag["trusted_failure"], diag   # the stub's stop

    res, diag, calls = run("unmapped", False, None)
    assert calls == [] and res["isolation_fallback"] == 1, (calls, res)
    assert diag["isolation"]["mode"] == "landlock-fallback", diag

    res, diag, calls = run("einval", True, OSError(errno.EINVAL, "Invalid argument"))
    assert len(calls) == 1 and res["isolation_fallback"] == 1, (calls, res)

    def broken(*a, **k):
        raise ValueError("a walk that fails")
    res, diag, calls = run("setup_error", False, None, ((iso, "exact_rules", broken),))
    assert res["infra_error"] == 1 and "setup failed: ValueError" in diag["trusted_failure"], diag

    res, diag, calls = run("no_landlock", False, None, ((iso, "landlock_abi", lambda: 3),))
    assert res["infra_error"] == 1 and res["success"] == 0 and res["policy_error"] == 1, res
    assert "Landlock ABI 3" in diag["trusted_failure"], diag                 # fail closed: the verifier's error

    # the same decision with Program reached: identity 65534 when mapped, the Fallback when not
    seen = {}

    class Spy:
        def __init__(self, *a, **k):
            seen.update(k)
            raise Stop("spy")
    for label, mapped in (("spy_mapped", True), ("spy_unmapped", False)):
        seen.clear()
        with Patch((formal, "match_config", lambda *a, **k: types.SimpleNamespace(to_json=lambda: {})),
                   (formal, "FullSimService", lambda *a, **k: types.SimpleNamespace(
                       write_final=lambda: None, loop=lambda: None, spec=lambda seat: (200, {}), phase="over",
                       collect=lambda: None, finalized=True, cond=__import__("threading").Condition())),
                   (formal, "plugin", lambda s: types.SimpleNamespace(SPORT=None)), (formal, "plugin_path", str)):
            with Patch((os, "geteuid", lambda: 0), (os, "chown", lambda *a: None),
                       (formal, "uid_mapped", lambda uid: mapped), (formal, "ROOT", FakeRoot(trusted)),
                       (formal, "Program", Spy)):
                formal.evaluate(policy, d / label, sport="stub", level=1, seed=1, dev_root=DEV)
        if mapped:
            assert seen["identity"] == 65534 and seen["sandbox"] is None, seen
        else:
            assert seen["identity"] is None and isinstance(seen["sandbox"], iso.Fallback), seen


def program_mapped(prog, d: Path) -> None:
    calls = {}

    def popen(cmd, **kw):
        calls.update(kw)
        raise Stop
    (d / "out_mapped").mkdir()
    with Patch((prog.subprocess, "Popen", popen)):
        try:
            prog.Program(d / "p.py", d / "out_mapped", {}, worker_root=DEV, identity=65534, workdir=d, cpu_s=10)
        except Stop:
            pass
    assert set(calls) == {"stdin", "stdout", "stderr", "cwd", "user", "group", "extra_groups", "start_new_session",
                          "env", "bufsize"}, sorted(calls)
    assert (calls["user"], calls["group"], calls["extra_groups"], calls["start_new_session"]) == (65534, 65534, [],
                                                                                                    True), calls
    assert calls["env"] == prog.child_env() and calls["bufsize"] == 0, calls
    calls["stderr"].close()


PROBE = r'''
import json, os, resource, signal, time

TRUSTED, OUT = TRUSTED_DIR, OUT_DIR


def t(name, f):
    try:
        f()
        return "allowed"
    except OSError as e:
        return "refused" if isinstance(e, PermissionError) else type(e).__name__


class Policy:
    def __init__(self):
        r = {}
        r["read_trusted"] = t("", lambda: open(TRUSTED + "/secret.py").read())
        r["list_trusted"] = t("", lambda: os.listdir(TRUSTED))
        r["write_output"] = t("", lambda: open(OUT + "/reward.txt", "w").write("1"))
        r["signal_verifier"] = t("", lambda: os.kill(os.getppid(), signal.SIGTERM))
        r["prlimit_verifier"] = t("", lambda: resource.prlimit(os.getppid(), resource.RLIMIT_NOFILE, (1, 1)))
        r["write_scratch"] = t("", lambda: open(os.getcwd() + "/mine.txt", "w").write("x"))
        r["dev_world_readable"] = t("", lambda: open(DEV_DIR + "/extra/ok.py").read())
        r["dev_owner_only_file"] = t("", lambda: open(DEV_DIR + "/extra/secret.py").read())
        r["dev_owner_only_dir"] = t("", lambda: open(DEV_DIR + "/private/x.py").read())

        def uring():
            import ctypes
            libc = ctypes.CDLL(None, use_errno=True)
            fd = libc.syscall(425, 4, ctypes.create_string_buffer(120))   # io_uring_setup
            if fd < 0:
                e = ctypes.get_errno()
                raise (PermissionError if e == 1 else OSError)(e, os.strerror(e))
            os.close(fd)
        r["io_uring"] = t("", uring)
        if os.fork() == 0:
            os.setsid()
            if os.fork() == 0:
                time.sleep(300)
            os._exit(0)
        self.r = r

    def act(self, view):
        return self.r


def make_policy(initial):
    return Policy()
'''


def program_fallback(iso, prog, d: Path) -> None:
    trusted, out, public = d / "trusted_real", d / "out_real", d / "public"
    for p in (trusted, out, public / "policy", public / "scratch"):
        p.mkdir(parents=True)
    (trusted / "secret.py").write_text("SECRET = 1\n")
    dev = d / "dev"                                  # the public dev tree, as a one-uid image has it
    shutil.copytree(DEV, dev)
    for sub in ("extra", "private"):
        (dev / sub).mkdir()
    for rel, mode in (("extra/ok.py", 0o644), ("extra/secret.py", 0o600), ("private/x.py", 0o644)):
        (dev / rel).write_text("X = 1\n")
        (dev / rel).chmod(mode)
    (dev / "private").chmod(0o700)
    for p in (public, public / "policy"):
        p.chmod(0o755)
    (public / "policy" / "program.py").write_text(
        PROBE.replace("TRUSTED_DIR", repr(str(trusted))).replace("OUT_DIR", repr(str(out)))
        .replace("TRUSTED, OUT = ", f"DEV_DIR = {str(dev)!r}\nTRUSTED, OUT = "))
    exe = sandbox_python()
    prefix = subprocess.run([exe, "-I", "-c", "import sys; print(sys.base_prefix)"], capture_output=True, text=True,
                            timeout=30).stdout.strip()
    fb = iso.Fallback(landlock=dict(
        read_exec=[prefix, os.path.dirname(os.path.realpath(exe)), dev],
        read=[public / "policy"], write=[public / "scratch"], protect=[trusted, out, "/tests", "/logs"]))
    assert len(fb.walk["hidden"]) >= 2 and fb.probes, fb.walk["hidden"]     # secret.py and private/: no rule
    with Patch((sys, "executable", exe)):
        program = prog.Program(public / "policy" / "program.py", out, {"spec": {}}, worker_root=dev, identity=None,
                               workdir=public / "scratch", cpu_s=60, sandbox=fb)
    try:
        program.send({"state": {}})
        deadline, msg = time.monotonic() + 30, None
        while msg is None and time.monotonic() < deadline:
            msg = program.poll()
            time.sleep(0.01)
    finally:
        program.close()
        left = fb.end_processes(keep=(program.p.pid,))
        fb.close()
    want = {"read_trusted": "refused", "list_trusted": "refused", "write_output": "refused",
            "signal_verifier": "refused", "prlimit_verifier": "refused", "write_scratch": "allowed",
            "dev_world_readable": "allowed", "dev_owner_only_file": "refused", "dev_owner_only_dir": "refused",
            "io_uring": "refused"}
    assert msg == {"command": want}, (msg, (out / "policy.stderr").read_text()[-2000:])
    assert left and not iso.marked_pids(fb.base, os.getpid()), "a process of the program survived"
    assert not (out / "reward.txt").exists()


STRAY = r'''
import ctypes, struct, sys, time
libc = ctypes.CDLL(None, use_errno=True)
prog = struct.pack("<HBBI", 0x06, 0, 0, 0x7FFF0000)                 # one instruction: allow
class FProg(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]
buf = ctypes.create_string_buffer(prog)
assert libc.prctl(38, 1, 0, 0, 0) == 0                                # no_new_privs
assert libc.prctl(22, 2, ctypes.byref(FProg(1, ctypes.cast(buf, ctypes.c_void_p))), 0, 0) == 0   # a filter of its own
print("ready", flush=True)
time.sleep(60)
'''


def mark_assumption(iso, d: Path) -> None:
    """A process of the verifier's with a seccomp filter of its own: Fallback.start() refuses (is_marked's assumption)."""
    stray = subprocess.Popen([sys.executable, "-I", "-c", STRAY], stdout=subprocess.PIPE, text=True)
    try:
        assert stray.stdout.readline().strip() == "ready"
        fb = iso.Fallback(landlock=None)
        try:
            fb.start()
            raise AssertionError("start() took a verifier process with its own filter for one of the program's")
        except iso.SandboxUnavailable as exc:
            assert "seccomp filter of their own" in str(exc), exc
        finally:
            fb.close()
    finally:
        stray.kill()
        stray.wait()


def main() -> int:
    copies()
    with tempfile.TemporaryDirectory(dir=tmp_base()) as d:
        d = Path(d)
        os.chmod(d, 0o755)
        formal, iso, prog = load_formal()
        detection(iso, d)
        program_mapped(prog, d)
        if not sys.platform.startswith("linux") or iso.landlock_abi() < iso.LANDLOCK_ABI_MIN:
            print("ok eo-match uid fallback: copies, detection, mapped Program (formal and the real fallback skipped: "
                  f"no Landlock ABI >= {iso.LANDLOCK_ABI_MIN} on this kernel)")
            return 0
        evaluate_modes(formal, iso, d)
        mark_assumption(iso, d)
        if sandbox_python() is None or tmp_base() is None:
            print("ok eo-match uid fallback: copies, detection, formal's decision, mapped Program, the mark's "
                  "assumption (the real fallback skipped: no interpreter or temporary directory nobody could reach)")
            return 0
        program_fallback(iso, prog, d)
    print("ok eo-match uid fallback: copies, detection, formal's decision and record (mapped path unchanged, fail "
          "closed), mapped Program unchanged, the mark's assumption, the real fallback (no reach into the verifier or what "
          "nobody could not read; io_uring refused; daemon ended)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
