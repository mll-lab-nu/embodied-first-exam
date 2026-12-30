"""Shared simulators for a program that runs many episodes itself (training, data collection), without Harbor:

    with Sims(state) as sims:                          # a running simd.py's state dir; or Sims(engine="podman", gpu=0)
        s = sims.open("myosuite-arm-reach-i00-standard", seed=0)
        ...                                            # the agent talks to the task's service over s.socket (or s.serve_tcp())
        print(s.result())                              # ends the episode as the task's own collect hook does; its final.json
        s.reset(seed=1)                                # a new episode of the same task; s.socket stays the same
        s.switch("myosuite-soccer-i00-standard")       # another task, whatever its simulator is

`seed` names one of the task's committed starts (`[metadata] instance_seed`, `[metadata.seeds]`); None: its default. Which
container and which level (seed, config, worker, cold, image) a call gets is the broker's choice. Only this side resets:
the agent gets the socket, which carries the task's own service and nothing else. Official results use one Harbor trial per
episode (docs/protocol/running.md), not this."""
from __future__ import annotations
import json, os, shutil, socket, subprocess, sys, tempfile, threading, time, uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
for _p in (str(HERE), str(REPO / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import uds  # noqa: E402


class SimError(RuntimeError):
    """The simulator could not be brought to this start: an infrastructure failure, never a result."""


def _splice(a: socket.socket, b: socket.socket) -> None:
    try:
        while d := a.recv(1 << 18):
            b.sendall(d)
    except OSError:
        pass
    for s, how in ((b, socket.SHUT_WR), (a, socket.SHUT_RD)):
        try:
            s.shutdown(how)
        except OSError:
            pass


class Session:
    def __init__(self, sims: "Sims"):
        self._sims, self.id = sims, uuid.uuid4().hex[:12]
        self.dir = Path(tempfile.mkdtemp(prefix="efe-session-"))
        self.socket = str(self.dir / "sim.sock")
        self.task: Path | None = None
        self.seed: int | None = None
        self.trial: Path | None = None              # the broker's trial dir of the current episode
        self.level = self.seconds = None
        self._n, self._doors = 0, []
        s = socket.socket(socket.AF_UNIX); s.bind(self.socket); os.chmod(self.socket, 0o666)
        self._listen(s)

    # ---- the agent's side: one address for the session's whole life
    def _listen(self, s: socket.socket) -> None:
        s.listen(128); self._doors.append(s)

        def accept():
            while True:
                try:
                    c, _ = s.accept()
                except OSError:
                    return
                threading.Thread(target=self._relay, args=(c,), daemon=True).start()
        threading.Thread(target=accept, daemon=True).start()

    def _relay(self, c: socket.socket) -> None:
        u = socket.socket(socket.AF_UNIX)
        try:
            with uds.short(str(self.trial / "rcb.sock")) as p:
                u.connect(p)
        except (OSError, TypeError):                # between two episodes, or a crashed service on its way back
            c.close(); u.close(); return
        back = threading.Thread(target=_splice, args=(u, c), daemon=True); back.start()
        _splice(c, u); back.join(); c.close(); u.close()

    def serve_tcp(self, host: str = "127.0.0.1", port: int = 0) -> str:
        """Also serve the session on a TCP port of this host (for clients that take a URL); returns the URL."""
        s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind((host, port)); self._listen(s)
        return f"http://{host}:{s.getsockname()[1]}"

    # ---- the runner's side
    def reset(self, seed: int | None = None) -> "Session":
        """A new episode of this task from `seed` (None: the seed it had)."""
        return self._go(self.task, self.seed if seed is None else seed)

    def switch(self, task: str | Path, seed: int | None = None) -> "Session":
        return self._go(self._sims.find(task), seed)

    def result(self, timeout_s: float = 3600) -> dict:
        """End the episode (the task's own collect hook) and return its final.json."""
        code, r = uds.call(str(self.trial / "ctl.sock"), "POST", "/finalize", {"timeout_s": timeout_s}, timeout=timeout_s + 120)
        f = self.trial / "data" / "final.json"
        if not f.is_file():
            raise SimError(f"{self.task.name}: no verdict ({code} {r})")
        return json.loads(f.read_text())

    @property
    def data(self) -> Path:
        """The current episode's record (what Harbor collects from sim:/data)."""
        return self.trial / "data"

    def close(self) -> None:
        self._leave()
        for s in self._doors:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            s.close()
        self._doors = []
        shutil.rmtree(self.dir, ignore_errors=True)
        self._sims.sessions.discard(self)

    def _leave(self) -> None:
        t, self.trial = self.trial, None
        if t is not None:
            try:
                uds.call(self._sims.broker, "DELETE", f"/v1/leases/{t.name}", timeout=130)
            except OSError:
                pass                                # the broker is gone, and the session with it
            if not self._sims.keep:
                shutil.rmtree(t, ignore_errors=True)

    def _go(self, task: Path, seed: int | None) -> "Session":
        import shared_sim
        t0 = time.time()
        copy = self._sims.copy(task, seed, self.dir / f"copy{self._n}")
        self._leave()
        self._n += 1; tid = f"{self.id}.{self._n}"
        spec = (shared_sim.enabled_spec(task) or shared_sim.ANY)["name"]
        try:
            at = shared_sim.attach(copy, self._sims.state, tid, spec, lease=True, task=copy)
        except SystemExit as exc:
            raise SimError(str(exc)) from None
        finally:
            shutil.rmtree(copy.parent, ignore_errors=True)
        trial = Path(at["trial_dir"])
        code, r = uds.call(str(trial / "ctl.sock"), "POST", "/start", {}, timeout=3700)
        self.task, self.seed, self.trial = task, seed, trial
        if not r.get("started"):
            self._leave()
            raise SimError(f"{task.name}: {r.get('reason')} {r.get('error', '')}".strip())
        self.level, self.seconds = r.get("level"), round(time.time() - t0, 3)
        return self


class Sims:
    def __init__(self, state: str | Path | None = None, *, engine: str = "podman", gpu: int | str | None = None, images: dict[str, str] | None = None,
                 keep: bool = False, broker_args: tuple[str, ...] = ()):
        """state: the state dir of a running simd.py. Without a broker answering there, one is started and ended with this object.
        images: {image named in a Dockerfile: local image or directory}. keep: leave the episodes' records in <state>/trials."""
        self.state = Path(state or tempfile.mkdtemp(prefix="efe-sims-")).resolve()
        self.state.mkdir(parents=True, exist_ok=True)
        self.broker, self.keep, self.sessions, self._proc = str(self.state / "broker.sock"), keep, set(), None
        self._stop = threading.Event()
        if images:
            (self.state / "images.json").write_text(json.dumps(images))
        if not self._up():
            log = open(self.state / "simd.log", "ab")
            self._proc = subprocess.Popen([sys.executable, str(HERE / "simd.py"), "--state", str(self.state), "--engine", engine,
                                           *(["--gpu", str(gpu)] if gpu is not None else []), *broker_args], stdout=log, stderr=log)
            log.close()
            end = time.time() + 30
            while not self._up():
                if self._proc.poll() is not None or time.time() > end:
                    raise SimError(f"the broker did not start: {(self.state / 'simd.log').read_text()[-500:]}")
                time.sleep(0.05)
        threading.Thread(target=self._beat, daemon=True).start()

    def _up(self) -> bool:
        try:
            return uds.call(self.broker, "GET", "/v1/state", timeout=10)[0] == 200
        except OSError:
            return False

    def _beat(self) -> None:
        while not self._stop.wait(15):
            for s in list(self.sessions):
                t = s.trial
                try:
                    t is not None and uds.call(str(t / "ctl.sock"), "POST", "/heartbeat", {}, timeout=10)
                except OSError:
                    pass

    def find(self, task: str | Path) -> Path:
        if (Path(task) / "task.toml").is_file():
            return Path(task).resolve()
        import task_conventions as tc
        d = Path(tc.task_dir(str(task))).resolve()
        if not (d / "task.toml").is_file():
            raise FileNotFoundError(f"no task {task}")
        return d

    def copy(self, task: Path, seed: int | None, out: Path) -> Path:
        """A runner's copy of the task with this seed's files in place."""
        if seed is None:
            return Path(shutil.copytree(task, out / task.name, symlinks=True, ignore=shutil.ignore_patterns("seeds")))
        p = subprocess.run([sys.executable, str(REPO / "scripts/task_seed.py"), "materialize", str(task), "--seed", str(seed), "--out", str(out)],
                           capture_output=True, text=True)
        if p.returncode:
            raise SimError(f"{task.name} seed {seed}: {(p.stderr or p.stdout).strip()[-300:]}")
        return out / task.name

    def open(self, task: str | Path, seed: int | None = None) -> Session:
        s = Session(self); self.sessions.add(s)
        try:
            return s._go(self.find(task), seed)
        except BaseException:
            s.close(); raise

    def close(self) -> None:
        for s in list(self.sessions):
            s.close()
        self._stop.set()
        if self._proc:
            self._proc.terminate()
            try:
                self._proc.wait(30)
            except subprocess.TimeoutExpired:
                self._proc.kill()

    def __enter__(self) -> "Sims":
        return self

    def __exit__(self, *_) -> None:
        self.close()
