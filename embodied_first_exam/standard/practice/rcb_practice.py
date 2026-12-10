"""The practice copy of a `-realtime-sim` task (docs/protocol/eai-standard.md "Practice service"; docs/protocol/tasks.md#modes).

With sim access the agent first gets a simulator of the same scene to calibrate and practise on, then runs the live
realtime episode. The practice copy is this benchmark's own adapter (/srv/server.py, the one the live realtime service
runs) on the sidecar layer (rcb_service.py): the standard mode's service, pausable (time passes only inside /submit),
with resets, the success hidden, never graded. It runs in the `sim` container beside the live service:

    command: python /srv/rcb_practice.py --then python /srv/rcb_realtime.py

starts the practice copy in a process of its own (restarted after a crash, at most RCB_MAX_RESUMES + 1 starts; it
resumes its episode from its journal as any sidecar service does), then becomes the live service (exec), so the live
service keeps the container's life and its crash recovery. Settings, with their defaults:

    RCB_PRACTICE_PORT   8001                    the practice copy's port (the live service keeps 8000)
    RCB_PRACTICE_DATA   /data/practice          its record: episode.jsonl, final.json (kept current), perturbation.json
    RCB_PRACTICE_FLAG   <data>/.live_started    written by the live service when its clock first starts (and again
                                                on its resume); the practice copy also reads the live service's
                                                event log (<RCB_DATA>/episode.jsonl) for the clock's start, so a lost
                                                flag cannot keep it open
    RCB_PRACTICE_RESETS 1000                    its reset budget (in effect unlimited)
    RCB_PRACTICE_SEED   1                       the seed of its perturbation

Perturbation. The practice copy is not the live scene: after every build and every reset it calls the adapter's
`perturb(seed)`, which every adapter of a `-realtime-sim` task declares:

    perturb(seed) -> dict | None    move the practice scene off the frozen instance by a small, physically valid amount
                                    and return what it applied (JSON); None: this adapter cannot (the exact twin)
    perturb = None                  the same, declared

`default_perturb(sim, seed)` below is the shared default for an adapter that can read and set the poses of its movable
objects (`movable_poses()` -> {name: [x, y, z, qw, qx, qy, qz]}, `set_poses({...})`) and, optionally, their dynamics
(`dynamics()` -> {name: {"mass": kg, "friction": mu}}, `set_dynamics({...})`): every start position moves by at most
POS_M in x and y, every start orientation turns by at most ROT_DEG about the vertical, and every mass and friction
coefficient is scaled by a factor in [1 - SCALE, 1 + SCALE]. The live scene is never perturbed. perturbation.json
records the seed, whether the copy is perturbed and the values; the live service copies `practice_perturbed` and
`practice_seed` into final.json, and an adapter that declares no perturbation ships the exact twin
(practice_perturbed false), which the results show.

The practice copy starts its scene off the frozen instance on purpose: it has no start_sha check (start_sha = None).

Closing. Once the live clock has started, a practice /submit in flight stops at its next control step and is answered
409 {"practice_closed": true}; the practice process then exits, freeing its simulator, and the supervisor answers every
request on the port (GET /spec included) with that 409 for the rest of the trial. A practice copy that crashes after
the live start is not built again.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time

POS_M = 0.003          # the default perturbation: at most 3 mm in x and y ...
ROT_DEG = 2.0          # ... at most 2 degrees about the vertical ...
SCALE = 0.10           # ... and masses and friction within +-10 %
HERE = os.path.dirname(os.path.abspath(__file__))


def settings() -> dict:
    env = os.environ.get
    data = env("RCB_PRACTICE_DATA") or "/data/practice"
    return {"port": int(env("RCB_PRACTICE_PORT") or 8001), "data": data,
            "flag": env("RCB_PRACTICE_FLAG") or os.path.join(data, ".live_started"),
            "live_events": env("RCB_PRACTICE_LIVE_EVENTS") or os.path.join(env("RCB_DATA") or "/data", "episode.jsonl"),
            "resets": int(env("RCB_PRACTICE_RESETS") or 1000), "seed": int(env("RCB_PRACTICE_SEED") or 1)}


def live_started(st: dict) -> bool:
    """The live clock has started: its flag, or its event log's clock_start (fail-closed)."""
    if os.path.exists(st["flag"]):
        return True
    try:
        with open(st["live_events"], "rb") as f:
            return b'"ev": "clock_start"' in f.read()
    except OSError:
        return False


def _jsonable(v):
    """perturbation.json's values as JSON (numpy scalars and arrays included)."""
    if hasattr(v, "tolist"):
        return v.tolist()
    if hasattr(v, "item"):
        return v.item()
    return str(v)


def answer_closed(port: int) -> None:
    """After the live start: answer every request on the practice port 409 practice_closed, until the container goes."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    body = json.dumps({"error": "practice is closed: the live episode has started (the practice simulator is available "
                                "only before the live clock first starts)", "practice_closed": True}).encode()

    class Closed(BaseHTTPRequestHandler):
        timeout = 30

        def _closed(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if 0 < n <= (1 << 26):
                    self.rfile.read(n)
                self.send_response(409)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except (OSError, ValueError):
                pass
            self.close_connection = True

        do_GET = do_POST = _closed

        def log_message(self, *args):
            pass

    while True:
        try:
            ThreadingHTTPServer(("0.0.0.0", port), Closed).serve_forever()
        except Exception:  # noqa: BLE001 -- the port still held by the exiting server: try again
            time.sleep(1.0)


# ------------------------------------------------------------------------------------------------ the perturbation
def _rng(seed: int):
    import numpy as np
    return np.random.default_rng(np.random.SeedSequence([int(seed), 0x9A7C]))


def _yaw(q: list, deg: float) -> list:
    """The quaternion (w, x, y, z) turned by `deg` about the world's vertical axis."""
    h = math.radians(deg) / 2.0
    c, s = math.cos(h), math.sin(h)
    w, x, y, z = (float(v) for v in q)
    return [c * w - s * z, c * x - s * y, c * y + s * x, c * z + s * w]


def default_perturb(sim, seed: int) -> dict | None:
    """The shared default (module docstring): None when the adapter has no pose setter."""
    if not (callable(getattr(sim, "movable_poses", None)) and callable(getattr(sim, "set_poses", None))):
        return None
    rng = _rng(seed)
    poses, moved = sim.movable_poses(), {}
    for name in sorted(poses):
        p = [float(v) for v in poses[name]]
        dx, dy = (float(v) for v in rng.uniform(-POS_M, POS_M, 2))
        dyaw = float(rng.uniform(-ROT_DEG, ROT_DEG))
        moved[name] = [p[0] + dx, p[1] + dy, p[2], *_yaw(p[3:7], dyaw)]
    sim.set_poses(moved)
    out = {"poses": {k: [round(v, 6) for v in p] for k, p in moved.items()}, "pos_m": POS_M, "rot_deg": ROT_DEG}
    if callable(getattr(sim, "dynamics", None)) and callable(getattr(sim, "set_dynamics", None)):
        dyn = {}
        for name, d in sorted(sim.dynamics().items()):
            dyn[name] = {k: float(v) * float(rng.uniform(1.0 - SCALE, 1.0 + SCALE)) for k, v in sorted(d.items())}
        sim.set_dynamics(dyn)
        out.update(dynamics={k: {kk: round(vv, 6) for kk, vv in v.items()} for k, v in dyn.items()}, scale=SCALE)
    return out


class PracticeSim:
    """The adapter, perturbed after its build and after every reset; everything else is the adapter's own."""

    start_sha = None                     # the practice copy starts off the frozen instance on purpose

    def __init__(self, sim, seed: int, record: str):
        object.__setattr__(self, "_sim", sim)
        object.__setattr__(self, "_seed", int(seed))
        object.__setattr__(self, "_record", record)
        object.__setattr__(self, "_applied", 0)
        self._perturb()

    def __getattr__(self, name):
        return getattr(self._sim, name)

    def __setattr__(self, name, value):
        setattr(self._sim, name, value)

    def reset(self) -> None:
        self._sim.reset()
        self._perturb()

    def _perturb(self) -> None:
        fn = getattr(self._sim, "perturb", None)
        values = fn(self._seed) if callable(fn) else None
        object.__setattr__(self, "_applied", self._applied + 1)
        rec = {"seed": self._seed, "perturbed": values is not None, "declared": hasattr(self._sim, "perturb"),
               "values": values, "applied": self._applied, "ts": time.time()}
        tmp = self._record + ".tmp"
        with open(tmp, "w") as f:
            json.dump(rec, f, indent=1, default=_jsonable)
        os.replace(tmp, self._record)


# ------------------------------------------------------------------------------------------------ the processes
def serve() -> None:
    """The practice copy itself: this benchmark's adapter on the sidecar layer, on its own port and data directory."""
    st = settings()
    os.environ.update(RCB_PRACTICE="1", RCB_PRACTICE_FLAG=st["flag"], RCB_PRACTICE_LIVE_EVENTS=st["live_events"],
                      RCB_DATA=st["data"], RCB_PORT=str(st["port"]), RCB_RESET_BUDGET=str(st["resets"]))
    os.makedirs(st["data"], exist_ok=True)
    sys.path.insert(0, HERE)
    import rcb_service                   # noqa: E402 -- reads RCB_PRACTICE and RCB_PRACTICE_FLAG at import
    import server                        # noqa: E402 -- the benchmark's adapter, the one the live service runs

    def build():
        return PracticeSim(server.build(), st["seed"], os.path.join(st["data"], "perturbation.json"))
    rcb_service.main(build, st["port"])


def supervise() -> None:
    """Start the practice copy again after a crash (it resumes its own episode), at most RCB_MAX_RESUMES + 1 times."""
    st = settings()
    os.makedirs(st["data"], exist_ok=True)
    with open(os.path.join(st["data"], "supervisor.pid"), "w") as f:
        f.write(str(os.getpid()))
    for _ in range(int(os.environ.get("RCB_MAX_RESUMES") or 2) + 1):
        if live_started(st):                     # closed: no simulator is built again; the port answers 409
            break
        with open(os.path.join(st["data"], "server.log"), "ab") as log:
            rc = subprocess.call([sys.executable, "-u", os.path.abspath(__file__), "--serve"], stdout=log,
                                 stderr=subprocess.STDOUT)
        if rc == 0 or live_started(st):
            break
        time.sleep(2.0)
    if live_started(st):
        answer_closed(st["port"])


def main(argv: list[str]) -> int:
    if argv[:1] == ["--serve"]:
        serve()
        return 0
    if argv[:1] == ["--supervise"]:
        supervise()
        return 0
    if argv[:1] != ["--then"] or len(argv) < 2:
        print("usage: rcb_practice.py --then <the live service's command...>", file=sys.stderr)
        return 2
    st = settings()
    os.makedirs(st["data"], exist_ok=True)
    os.environ.setdefault("RCB_PRACTICE_DATA", st["data"])      # the live service reads both (rcb_realtime.py)
    os.environ.setdefault("RCB_PRACTICE_FLAG", st["flag"])
    env = {k: v for k, v in os.environ.items() if k != "RCB_PORT"}
    subprocess.Popen([sys.executable, "-u", os.path.abspath(__file__), "--supervise"], env=env,
                     stdin=subprocess.DEVNULL)
    live = argv[1:]
    os.execvp(live[0], live)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
