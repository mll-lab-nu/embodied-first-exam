"""Self-test (CPU, no simulator): the solution's isolation where the runtime maps no uid 65534 (issue #619).

rcb_embodiedswe.run_solution runs the solution as `nobody` (uid 65534). A rootless container that maps one uid has no
such uid: chown and setuid fail with EINVAL. The trusted side then runs the solution in esw_isolation's Landlock
fallback. Checked here:

1. detection: /proc/self/uid_map parsing (rcb_embodiedswe.uid_mapped, esw_isolation.uid_mapped, grade.py's copy);
2. mapped uid: exactly the call as before (chown(scratch, 65534, 65534), Popen with _preexec_nobody and the same
   arguments), and esw_isolation is not even imported;
3. the switch: an unmapped uid (uid_map) or a chown that says EINVAL selects the fallback, decided before the
   solution starts and from the verifier's own view only (a solution file named like a uid_map changes nothing);
4. fail closed: no Landlock ABI >= 4 or no seccomp user notification -> SandboxUnavailable (an OSError: the rollout's
   infra error), and the solution never starts;
5. the fallback for real (Landlock ABI >= 4; this process plays root): the solution cannot read or write a file of
   the verifier's, list the verifier's directories, signal or prlimit the verifier, open an AF_UNIX socket, set up
   io_uring or change a mode outside its scratch; in its read trees (here the package root ESW_BENCH_ROOT) it reads
   what `nobody` could have read and nothing else (a 0600 file and a 0700 directory of this uid stay closed, their
   0644 siblings open); it can still write its scratch and signal its own child; a daemon it leaves behind
   (setsid + double fork) is ended before run_solution returns; the record says "landlock-fallback";
6. the task limit under the fallback is the supervisor's, not RLIMIT_NPROC: with more tasks of this uid than
   NPROC_SOLUTION that the verifier's /proc does not list (a rootless runtime's other containers: the same uid 0 in
   the same user namespace, which the kernel's RLIMIT_NPROC counts, in other pid namespaces), the solution still
   starts a process and a thread (on a loaded rootless host every fork failed with EAGAIN: solve_error 1).

    python3 embodied_first_exam/benchmarks/embodiedswe/uid_fallback_selftest.py
"""
from __future__ import annotations

import errno
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.setdefault("ESW_BENCH_ROOT", "/nonexistent")    # no robobench here: the stand-in server needs none
import esw_isolation as I  # noqa: E402
import esw_proxy  # noqa: E402
import rcb_embodiedswe as R  # noqa: E402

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


class FakeServer:
    """The trusted side's request handler, without robobench: the env has one method, step."""

    def __init__(self, env, on_step):
        self.env, self.on_step = env, on_step
        self.n_requests = self.n_refused = 0
        self.refusals: list = []

    def handle_of(self, obj) -> dict:
        return {"__h__": 0, "type": "BaseEnv", "callable": False}

    def handle(self, req: dict):
        self.n_requests += 1
        if req.get("op") == "step":
            return self.on_step(req.get("action"))
        raise R.Refused(f"not in this test: {req.get('op')}")


class Patch:
    """Set attributes for the length of a with block."""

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


class Stop(Exception):
    pass


def uid_map_cases(d: Path) -> None:
    cases = {"rootless one uid": ("0 1013 1\n", False), "rootful": ("0 0 4294967295\n", True),
             "subuid range": ("0 1013 1\n1 100000 65536\n", True), "short range": ("0 100000 65534\n", False),
             "exactly 65534": ("65534 1013 1\n", True)}
    grade = REPO / "tasks/embodiedswe/embodiedswe-assembly-bulb-franka-osc-i00-privileged/tests/grade.py"
    src = grade.read_text()
    code = compile(src[src.index("def _uid_mapped"):src.index("def _isolation")], str(grade), "exec")
    for name, (text, want) in cases.items():
        p = d / "uid_map"
        p.write_text(text)
        assert R.uid_mapped(65534, str(p)) is want, name
        assert I.uid_mapped(65534, str(p)) is want, name
        ns: dict = {"os": os, "open": lambda f, *a, **k: open(p if f == "/proc/self/uid_map" else f, *a, **k)}
        exec(code, ns)
        assert ns["_uid_mapped"](65534) is want, ("grade.py", name)
    assert R.uid_mapped(65534, str(d / "missing")) and I.uid_mapped(65534, str(d / "missing"))


def solution(d: Path, body: str) -> Path:
    sol = d / "sol"
    sol.mkdir(exist_ok=True)
    (sol / "solve.py").write_text(body)
    return sol


# the real fallback's solve deadline: it includes the verifier's read walk (esw_isolation.exact_rules), which takes
# about 90 s on a loaded CI runner (720k entries in its /usr, /etc and interpreter prefixes)
SOLVE_S = 600

# run_solution's own Landlock check (esw_proxy.landlock_abi) comes first: these unit cases do not need the kernel's
ABI_OK = (esw_proxy, "landlock_abi", lambda: esw_proxy.LANDLOCK_ABI_MIN)


def mapped_unchanged(d: Path) -> None:
    """uid 65534 mapped: chown + Popen(preexec_fn=_preexec_nobody) exactly as before; no fallback import."""
    calls: dict = {}

    def chown(path, uid, gid):
        calls.setdefault("chown", []).append((str(path), uid, gid))

    def popen(cmd, **kw):
        calls["popen"] = (cmd, kw)
        raise Stop

    loaded = sys.modules.pop("esw_isolation", None)
    with Patch((os, "geteuid", lambda: 0), (os, "chown", chown), (R, "uid_mapped", lambda uid: True),
               (R.subprocess, "Popen", popen), ABI_OK):
        try:
            R.run_solution(object(), solution(d, "def solve(env):\n    pass\n"), d / "work1", None,
                           time.monotonic() + 5, d / "solve1.log")
        except Stop:
            pass
    scratch = str(d / "work1" / "scratch")
    assert calls["chown"] == [(scratch, 65534, 65534)], calls
    cmd, kw = calls["popen"]
    assert cmd[1:4] == ["-I", "-B", str(R.HERE / "esw_proxy.py")], cmd
    assert set(kw) == {"stdin", "stdout", "stderr", "env", "cwd", "pass_fds", "preexec_fn"}, sorted(kw)
    assert kw["preexec_fn"] is R._preexec_nobody and kw["cwd"] == scratch and len(kw["pass_fds"]) == 2, kw
    assert "ESW_NPROC_INHERIT" not in kw["env"], kw["env"]
    assert "esw_isolation" not in sys.modules, "the uid-drop path imported the fallback"
    for fd in kw["pass_fds"]:
        os.close(fd)
    sys.modules["esw_isolation"] = loaded


def switch_and_fail_closed(d: Path) -> None:
    """An unmapped uid (uid_map) or chown EINVAL -> the fallback; without its kernel features -> SandboxUnavailable."""
    seen = []

    class FakeFallback:
        def __init__(self, **kw):
            seen.append(kw)
            raise Stop

    def chown_einval(path, uid, gid):
        seen.append("chown")
        raise OSError(errno.EINVAL, "Invalid argument")

    import esw_isolation
    for i, (mapped, chown) in enumerate(((lambda uid: False, chown_einval), (lambda uid: True, chown_einval))):
        seen.clear()
        sol = solution(d, "def solve(env):\n    pass\n")
        (sol / "uid_map").write_text("0 0 4294967295\n")      # the agent's files decide nothing
        with Patch((os, "geteuid", lambda: 0), (os, "chown", chown), (R, "uid_mapped", mapped),
                   (esw_isolation, "Fallback", FakeFallback), ABI_OK):
            try:
                R.run_solution(object(), sol, d / f"work2{i}", None, time.monotonic() + 5, d / "solve2.log")
                raise AssertionError("the fallback was not selected")
            except Stop:
                pass
        want = ["chown"] if mapped(0) else []
        assert seen[:-1] == want and seen[-1]["head"] is R._preexec_fallback_head, seen
    abi_min = (esw_isolation, "landlock_abi", lambda: I.LANDLOCK_ABI_MIN)
    for what, patches in (("Landlock ABI 3", [(esw_isolation, "landlock_abi", lambda: 3)]),
                          ("no Seccomp_filters", [abi_min, (esw_isolation, "_status", lambda pid, *a, **k: {})])):
        with Patch((os, "geteuid", lambda: 0), (R, "uid_mapped", lambda uid: False), ABI_OK, *patches,
                   (R.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("started")))):
            try:
                R.run_solution(object(), solution(d, "def solve(env):\n    pass\n"), d / f"work3{what[:3]}", None,
                               time.monotonic() + 5, d / "solve3.log")
                raise AssertionError(f"{what}: ran without its sandbox")
            except I.SandboxUnavailable as exc:
                assert isinstance(exc, OSError) and "landlock fallback" in str(exc), exc


PROBE = r'''
import json, os, signal, socket, time
def solve(env):
    r = {}
    def t(name, f):
        try:
            f()
            r[name] = "allowed"
        except OSError as e:
            r[name] = "refused" if isinstance(e, PermissionError) else type(e).__name__
    V = VERIFIER
    t("read_verifier_file", lambda: open(V + "/state.json").read())
    t("write_verifier_file", lambda: open(V + "/state.json", "w").write("{}"))
    t("create_in_verifier_dir", lambda: open(V + "/new", "w").write("x"))
    t("list_verifier_dir", lambda: os.listdir(V))
    t("signal_verifier", lambda: os.kill(os.getppid(), signal.SIGTERM))
    t("prlimit_verifier", lambda: __import__("resource").prlimit(os.getppid(), __import__("resource").RLIMIT_NOFILE,
                                                                (1, 1)))
    t("unix_socket", lambda: socket.socket(socket.AF_UNIX))
    t("write_tmp", lambda: open("/tmp/esw-fallback-probe", "w").write("x"))
    def uring():
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        params = ctypes.create_string_buffer(120)
        fd = libc.syscall(425, 4, params)              # io_uring_setup (425 on x86_64 and aarch64)
        if fd < 0:
            e = ctypes.get_errno()
            raise (PermissionError if e == 1 else OSError)(e, os.strerror(e))
        os.close(fd)
    t("io_uring", uring)
    B = BENCH
    t("bench_world_readable", lambda: open(B + "/pkg/ok.py").read())
    t("bench_owner_only_file", lambda: open(B + "/pkg/secret.py").read())
    t("bench_owner_only_dir", lambda: open(B + "/private/x.py").read())
    os.chmod(V + "/state.json", 0)          # answered with success, not performed
    t("write_scratch", lambda: open(os.getcwd() + "/mine.txt", "w").write("x"))
    c = os.fork()
    if c == 0:
        time.sleep(120)
        os._exit(0)
    t("signal_own_child", lambda: os.kill(c, signal.SIGKILL))
    os.waitpid(c, 0)
    if os.fork() == 0:                      # a daemon: leaves the session, its parent exits
        os.setsid()
        if os.fork() == 0:
            open(os.getcwd() + "/daemon.pid", "w").write(str(os.getpid()))
            time.sleep(300)
        os._exit(0)
    time.sleep(0.5)
    open(os.getcwd() + "/probe.json", "w").write(json.dumps(r))
    env.step([0.0])
'''


def real_fallback(d: Path) -> None:
    verifier = d / "verifier"
    verifier.mkdir()
    (verifier / "state.json").write_text('{"secret": 1}')
    (verifier / "state.json").chmod(0o600)
    bench = d / "bench"                                  # a package root (ESW_BENCH_ROOT) as a one-uid image has it
    for sub, mode in (("pkg", 0o755), ("private", 0o700)):
        (bench / sub).mkdir(parents=True)
    for rel, mode in (("pkg/ok.py", 0o644), ("pkg/secret.py", 0o600), ("private/x.py", 0o644)):
        (bench / rel).write_text("X = 1\n")
        (bench / rel).chmod(mode)
    (bench / "private").chmod(0o700)
    bench.chmod(0o755)
    sol = solution(d, PROBE.replace("VERIFIER", repr(str(verifier))).replace("BENCH\n", repr(str(bench)) + "\n"))
    R.Server = FakeServer
    efe = d / "efe"                                      # /opt/efe: the proxy where `nobody` could read it
    efe.mkdir()
    shutil.copy2(HERE / "esw_proxy.py", efe / "esw_proxy.py")
    efe.chmod(0o755)
    with Patch((os, "geteuid", lambda: 0), (R, "uid_mapped", lambda uid: False), (R, "BENCH_ROOT", str(bench)),
               (R, "HERE", efe), (sys, "executable", sandbox_python())):
        out = R.run_solution(object(), sol, d / "work4", lambda a: None, time.monotonic() + SOLVE_S, d / "solve4.log")
    log = (d / "solve4.log").read_text(errors="replace")
    assert out["solve_status"] == "returned", (out, log[-2000:])
    assert out["isolation"] == "landlock-fallback", out
    det = out["isolation_detail"]
    assert det["processes_left"] == 0 and det["landlock_abi"] >= 4 and det["refused"] >= 2, det
    assert det["read_withheld"] >= 2 and det["read_rules"] > 0, det       # secret.py and private/ got no rule
    probe = json.loads((d / "work4" / "scratch" / "probe.json").read_text())
    want = {"read_verifier_file": "refused", "write_verifier_file": "refused", "create_in_verifier_dir": "refused",
            "list_verifier_dir": "refused", "signal_verifier": "refused", "prlimit_verifier": "refused",
            "unix_socket": "refused", "write_tmp": "refused", "io_uring": "refused",
            "bench_world_readable": "allowed", "bench_owner_only_file": "refused", "bench_owner_only_dir": "refused",
            "write_scratch": "allowed", "signal_own_child": "allowed"}
    assert probe == want, probe
    assert (verifier / "state.json").read_text() == '{"secret": 1}'
    assert (verifier / "state.json").stat().st_mode & 0o777 == 0o600
    pid = int((d / "work4" / "scratch" / "daemon.pid").read_text())
    assert I._status(pid) is None or (I._status(pid) or {}).get("State", "").startswith("Z"), "the daemon survived"
    assert not I.marked_pids(I.own_filters(), os.getpid())


HOLDER = r'''
import sys, threading
stop = threading.Event()
for _ in range(int(sys.argv[1])):
    threading.Thread(target=stop.wait, daemon=True).start()
print("ready", flush=True)
sys.stdin.read()
'''


class HiddenTasks:
    """`n` tasks of this uid that /proc does not list here: as a rootless runtime's other containers are to this one
    (the same uid 0 in the same user namespace, so the kernel's RLIMIT_NPROC counts their tasks; other pid
    namespaces, so this container's /proc shows none of them). The holder process exists for real; only this
    process's listing of /proc leaves it out."""

    def __init__(self, n: int):
        self.n = n

    def __enter__(self):
        self.p = subprocess.Popen([sys.executable, "-I", "-c", HOLDER, str(self.n)], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True)
        assert self.p.stdout.readline().strip() == "ready"
        assert int(I._status(self.p.pid, ("Threads",))["Threads"]) == self.n + 1
        hide, listdir, scandir = str(self.p.pid), os.listdir, os.scandir

        def is_proc(path) -> bool:
            return os.fspath(path) in ("/proc", "/proc/", b"/proc", b"/proc/")

        def ls(path="."):
            names = listdir(path)
            return [x for x in names if x not in (hide, hide.encode())] if is_proc(path) else names

        class Listing:                           # what os.scandir returns: an iterator and a context manager
            def __init__(self, entries):
                self.it = iter(entries)

            def __iter__(self):
                return self

            def __next__(self):
                return next(self.it)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                pass

            def close(self):
                pass

        def sd(path="."):
            it = scandir(path)
            if not is_proc(path):
                return it
            with it:
                return Listing([e for e in it if e.name not in (hide, hide.encode())])
        self.patch = Patch((os, "listdir", ls), (os, "scandir", sd))
        self.patch.__enter__()
        return self

    def __exit__(self, *exc):
        self.patch.__exit__(*exc)
        self.p.kill()
        self.p.wait()
        self.p.stdin.close()
        self.p.stdout.close()


FORKS = r'''
import json, os, subprocess, threading
def solve(env):
    r = {}
    try:
        r["popen"] = subprocess.run(["sleep", "0"]).returncode       # loaded rootless host: BlockingIOError (EAGAIN)
    except OSError as e:
        r["popen"] = type(e).__name__
    try:
        t = threading.Thread(target=lambda: None)
        t.start()
        t.join()
        r["thread"] = "ok"
    except RuntimeError as e:
        r["thread"] = "RuntimeError"
    open(os.getcwd() + "/forks.json", "w").write(json.dumps(r))
    env.step([0.0])
'''


def hidden_tasks(d: Path) -> None:
    """The fallback's task limit is the supervisor's count of the solution's own tasks: tasks of this uid that the
    verifier cannot see (more of them than NPROC_SOLUTION) take nothing from the solution."""
    sol = solution(d, FORKS)
    efe, bench = d / "efe", d / "bench"                  # /opt/efe and ESW_BENCH_ROOT, as in real_fallback
    for p in (efe, bench):
        p.mkdir(exist_ok=True)
        p.chmod(0o755)
    shutil.copy2(HERE / "esw_proxy.py", efe / "esw_proxy.py")
    R.Server = FakeServer
    # 4 x NPROC_SOLUTION, none of them in the /proc this process lists: more than any margin above a count of the
    # tasks it can see
    with HiddenTasks(4 * esw_proxy.NPROC_SOLUTION), \
            Patch((os, "geteuid", lambda: 0), (R, "uid_mapped", lambda uid: False), (R, "BENCH_ROOT", str(bench)),
                  (R, "HERE", efe), (sys, "executable", sandbox_python())):
        out = R.run_solution(object(), sol, d / "work5", lambda a: None, time.monotonic() + SOLVE_S, d / "solve5.log")
    log = (d / "solve5.log").read_text(errors="replace")
    assert out["isolation"] == "landlock-fallback", out
    assert out["solve_status"] == "returned", (out, log[-2000:])
    forks = json.loads((d / "work5" / "scratch" / "forks.json").read_text())
    assert forks == {"popen": 0, "thread": "ok"}, (forks, log[-2000:])
    assert out["isolation_detail"]["processes_left"] == 0, out


def main() -> int:
    with tempfile.TemporaryDirectory(dir=tmp_base()) as d:
        d = Path(d)
        os.chmod(d, 0o755)
        uid_map_cases(d)
        mapped_unchanged(d)
        switch_and_fail_closed(d)
        if not sys.platform.startswith("linux") or esw_proxy.landlock_abi() < esw_proxy.LANDLOCK_ABI_MIN:
            print("ok uid fallback: detection, mapped path, switch, fail closed (real fallback skipped: no Landlock "
                  f"ABI >= {esw_proxy.LANDLOCK_ABI_MIN} on this kernel)")
            return 0
        if sandbox_python() is None or tmp_base() is None:
            print("ok uid fallback: detection, mapped path, switch, fail closed (real fallback skipped: no interpreter "
                  "or temporary directory that nobody could reach)")
            return 0
        real_fallback(d)
        hidden_tasks(d)
    print("ok uid fallback: detection, mapped path unchanged, switch, fail closed, and the real fallback (the "
          "solution cannot reach the verifier's files or process; its daemon is ended; it forks however many tasks "
          "of its uid the verifier cannot see)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
