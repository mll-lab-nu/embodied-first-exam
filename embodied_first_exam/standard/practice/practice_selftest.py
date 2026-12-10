#!/usr/bin/env python3
"""Realtime with sim access, end to end on a toy robot (numpy + requests; no simulator, no image, a few seconds):
docs/protocol/eai-standard.md "Practice service", #realtime "Latency", "Episodes".

The sidecar's files are laid out as an image puts them in /srv (rcb_service.py, rcb_realtime.py, rcb1.py,
rcb_practice.py, a toy server.py with build() and the shared default perturbation), and the container's command runs:
`rcb_practice.py --then python rcb_realtime.py`. Checked:
  - the practice copy serves on its own port, perturbed (perturbation.json: the seed, the moved pose) and pausable,
    with resets; the shipped practice_client.Robot connects to it only;
  - the live realtime service's first submit starts its clock and closes the practice copy: a long practice submit in
    flight is answered 409 practice_closed, the practice process exits (its simulator freed) and every request on
    the port, GET /spec included, is answered 409;
  - latency.jsonl has one line per answered request with t_recv <= t_answer <= t_sent, and final.json's `latency`
    has decide_s / decide_steps for the submits after the episode's first (a /status poll is not the observation);
  - final.json has prep_s > 0, live_s > 0, the practice copy's record (calls, resets, perturbed, seed, the
    perturbation's values), episode_log (one episode per reset, each left one judged) and success_any;
  - the shared grader (sidecar/grade.py) copies them into reward.json, numbers only;
  - an adapter's step() info {"infra": reason}: before the agent's first command of the episode (held steps of an
    `at` gap) an infrastructure end (infra_reason in episode_log); after it (the agent's own rows) the agent's 0, held
    for review (final.json infra_suspect + held_for_review, reward.json held_for_review = 1, infra_error 0), and the
    key never reaches an answer.
"""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parents[3]
STD = ROOT / "embodied_first_exam/standard"
sys.path.insert(0, str(STD))
import rcb1  # noqa: E402

TOY = '''
import hashlib, importlib.util, os, sys, time
import numpy as np
_s = importlib.util.spec_from_file_location("toy_realtime", %r)
_m = importlib.util.module_from_spec(_s); _s.loader.exec_module(_m)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rcb_practice


class Toy(_m.Toy):
    def movable_poses(self):
        return {"block": [self.x, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0]}

    def set_poses(self, poses):
        self.x = float(poses["block"][0])

    def perturb(self, seed):
        return rcb_practice.default_perturb(self, seed)

    def extra_meta(self):
        return {"safety": {"x_max": self.x}, "done": "must be dropped"}

    def step(self, row):
        if os.environ.get("RCB_PRACTICE") == "1":
            time.sleep(0.01)                          # a practice step takes time: a long submit is still in flight
        flag = os.path.join(os.environ.get("RCB_DATA", "/data"), "toy_external_fault")
        if os.path.exists(flag):                      # a breakdown the agent did not cause (the test drops this file)
            os.remove(flag)
            return True, False, {"infra": "toy_external_fault"}
        if float(row[1]) > 0.04:                      # a breakdown the agent's own rows cause (clip caps rows at 0.05)
            return True, False, {"infra": "toy_breakdown"}
        return super().step(row)


def build():
    return Toy()
'''


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def post(url: str, meta: dict, actions=None):
    parts = [] if actions is None else [rcb1.array_part("actions", np.asarray(actions, dtype=np.float64))]
    return requests.post(url, data=rcb1.encode(meta, parts), headers={"Content-Type": "application/x-rcb1"},
                         timeout=60)


def jpost(url: str, body: dict):
    return requests.post(url, json=body, timeout=60)


def wait(url: str, t: float = 60.0) -> None:
    t0 = time.time()
    while time.time() - t0 < t:
        try:
            if requests.get(url + "/spec", timeout=2).status_code == 200:
                return
        except requests.exceptions.RequestException:
            pass
        time.sleep(0.2)
    raise SystemExit(f"FAIL {url} never came up")


def kill(pidfile: Path) -> None:
    try:
        os.kill(int(pidfile.read_text().strip()), signal.SIGKILL)
    except (OSError, ValueError):
        pass


def main() -> int:
    errs: list[str] = []

    def check(ok, what):
        if not ok:
            errs.append(what)
    tmp = Path(tempfile.mkdtemp(prefix="practice_selftest_"))
    srv, data = tmp / "srv", tmp / "data"
    srv.mkdir()
    for src in ("sidecar/rcb_service.py", "realtime/rcb_realtime.py", "rcb1.py", "practice/rcb_practice.py",
                "practice/practice_client.py"):
        shutil.copy(STD / src, srv / Path(src).name)
    (srv / "practice").mkdir()
    shutil.copy(STD / "sidecar/rcb_client.py", srv / "practice/rcb_client.py")
    (srv / "server.py").write_text(TOY % str(STD / "mcp/tests/toy_realtime.py"))
    live_port, prac_port = free_port(), free_port()
    env = {**os.environ, "RCB_DATA": str(data), "RCB_PORT": str(live_port), "RCB_PRACTICE_PORT": str(prac_port),
           "RCB_PRACTICE_DATA": str(data / "practice"), "RCB_RESET_BUDGET": "3", "RCB_SLOWDOWN": "1",
           "RCB_AGENT_END": "1", "RCB_WALL_CLOCK_S": "600", "RCB_CAMERA_WORKER": "0", "PYTHONPATH": str(srv)}
    live = subprocess.Popen([sys.executable, str(srv / "rcb_practice.py"), "--then", sys.executable,
                             str(srv / "rcb_realtime.py")], env=env, cwd=str(srv),
                            stdout=open(tmp / "live.log", "wb"), stderr=subprocess.STDOUT)
    L, P = f"http://127.0.0.1:{live_port}", f"http://127.0.0.1:{prac_port}"
    try:
        wait(P)
        wait(L)
        # the practice copy: perturbed, pausable, with resets; its client connects to it only
        pert = json.loads((data / "practice/perturbation.json").read_text())
        check(pert["perturbed"] and pert["seed"] == 1 and abs(pert["values"]["poses"]["block"][0]) <= 0.003 + 1e-9,
              f"perturbation.json: {pert}")
        sys.path.insert(0, str(srv))
        import practice_client  # noqa: E402
        p = practice_client.Robot(P, timeout=30)
        check(p.base == P, "practice_client connected elsewhere")
        r = p.submit("joint_position", np.array([[0.01, 0.0]] * 5), dt=0.02, interpolate="hold", cameras=[],
                     video="none")
        check(r.meta["control_steps"] == 5, f"practice submit ran {r.meta.get('control_steps')} steps")
        p.reset()
        time.sleep(1.0)
        # a long practice submit (500 steps of 10 ms each) still running when the live clock starts
        import threading
        inflight = {}
        th = threading.Thread(target=lambda: inflight.update(r=post(P + "/submit", {
            "type": "joint_position", "dt": 0.02, "interpolate": "hold", "cameras": []}, [[0.0, 0.0]] * 500)))
        th.start()
        time.sleep(0.5)
        # the live service: the first request with sim access counts from the practice copy's
        q0 = jpost(L + "/observe", {"cameras": []})
        check(q0.status_code == 200, f"live observe {q0.status_code}")
        a = post(L + "/submit", {"type": "joint_position", "dt": 0.02, "interpolate": "hold", "at": 0, "cameras": []},
                 [[0.01, 0.0]] * 20)
        check(a.status_code == 200, f"live submit {a.status_code} {a.text[:200]}")
        th.join(30)
        r = inflight.get("r")
        check(r is not None and r.status_code == 409 and r.json().get("practice_closed") is True,
              f"the in-flight practice submit was answered after the live start: "
              f"{None if r is None else (r.status_code, r.text[:200])}")
        time.sleep(3.0)                              # the practice process exits; the supervisor answers the port
        closed = jpost(P + "/observe", {"cameras": []})
        check(closed.status_code == 409 and closed.json().get("practice_closed") is True,
              f"practice not closed after the live clock started: {closed.status_code} {closed.text[:200]}")
        check(requests.get(P + "/spec", timeout=5).status_code == 409, "practice /spec still answered after closing")
        try:
            os.kill(int((data / "practice/server.pid").read_text().strip()), 0)
            alive = True
        except (OSError, ValueError):
            alive = False
        check(not alive, "the practice process (and its simulator) still runs after closing")
        for _ in range(3):                           # a controller: read, think, poll its status, plan
            jpost(L + "/observe", {"cameras": []})
            time.sleep(0.2)
            requests.get(L + "/status", timeout=5)   # not an observation: decide_s still counts from the observe
            post(L + "/submit", {"type": "joint_position", "dt": 0.02, "interpolate": "hold", "cameras": []},
                 [[0.01, 0.0]] * 5)
        st = requests.get(L + "/status", timeout=5)
        check(st.status_code == 200, "live status")
        # an abandoned episode; then a breakdown before the agent's first command (held steps of an `at` gap):
        # infrastructure; then one the agent's own rows cause: the agent's 0, held for review
        rs = jpost(L + "/reset", {"cameras": []})
        check(rs.status_code == 200, f"live reset {rs.status_code} {rs.text[:200]}")
        (data / "toy_external_fault").write_text("")
        post(L + "/submit", {"type": "joint_position", "dt": 0.02, "interpolate": "hold", "at": 10, "cameras": []},
             [[0.01, 0.0]] * 3)
        time.sleep(0.5)
        rs = jpost(L + "/reset", {"cameras": []})
        check(rs.status_code == 200, f"live reset after the external fault {rs.status_code} {rs.text[:200]}")
        post(L + "/submit", {"type": "joint_position", "dt": 0.02, "interpolate": "hold", "at": 0, "cameras": []},
             [[0.0, 1.0]] * 3)
        time.sleep(0.5)
        seen = jpost(L + "/observe", {"cameras": []}).text + requests.get(L + "/status", timeout=5).text
        check("toy_breakdown" not in seen and '"infra"' not in seen, f"the infra key reached an answer: {seen[:300]}")
        os.kill(live.pid, signal.SIGUSR1)              # the collect hook: the agent is gone
        t0 = time.time()
        d = {}
        while time.time() - t0 < 60:
            try:
                d = json.loads((data / "final.json").read_text())
                if d.get("finalized") and not d.get("video_pending"):
                    break
            except (OSError, ValueError):
                pass
            time.sleep(0.3)
        check(d.get("finalized"), "final.json never finalized")
        check(d.get("prep_s", 0) > 0.5 and d.get("live_s", 0) > 0, f"prep_s {d.get('prep_s')} live_s {d.get('live_s')}")
        check(d.get("practice_calls", 0) >= 2 and d.get("practice_resets") == 1 and d.get("practice_perturbed") is True
              and d.get("practice_seed") == 1
              and (d.get("practice_perturbation") or {}).get("values", {}).get("poses", {}).get("block") is not None,
              f"practice record {[(k, d.get(k)) for k in d if 'practice' in k]}")
        lat = d.get("latency") or {}
        check(lat.get("n_submits") == 6 and lat.get("decide_s_p50") is not None and lat["decide_s_p50"] >= 0.15
              and lat.get("decide_steps_p50") is not None, f"latency {lat}")
        log = d.get("episode_log") or []
        check(len(log) == 3 and log[0]["reason"] == "reset" and log[1]["reason"] == "error"
              and log[1].get("infra_reason") == "toy_external_fault" and log[2]["reason"] == "error"
              and log[2].get("infra_suspect") == "toy_breakdown"
              and all(e.get("judged_success") is not None for e in log[:-1]), f"episode_log {log}")
        check(not d.get("infra_error") and d.get("infra_suspect") == "toy_breakdown" and d.get("held_for_review") is True
              and d.get("success") is False, f"the agent-caused breakdown: {[(k, d.get(k)) for k in ('infra_error', 'infra_suspect', 'held_for_review', 'success')]}")
        check("success_any" in d, "success_any missing")
        lines = [json.loads(x) for x in (data / "latency.jsonl").read_text().splitlines()]
        check(all(x["t_recv"] <= x.get("t_answer", x["t_sent"]) <= x["t_sent"] for x in lines)
              and {x["kind"] for x in lines} >= {"observe", "submit", "reset"}, "latency.jsonl lines")
        evs = [json.loads(x) for x in (data / "episode.jsonl").read_text().splitlines()]
        check(any(e["ev"] == "extra_meta_refused" and e["keys"] == ["done"] for e in evs), "extra_meta clash not refused")
        # the shared grader
        out = tmp / "verifier"
        subprocess.run([sys.executable, str(STD / "sidecar/grade.py")], env={**os.environ, "RCB_DATA": str(data),
                       "RCB_VERIFIER_LOG_DIR": str(out)}, check=True, capture_output=True)
        rw = json.loads((out / "reward.json").read_text())
        check(rw.get("infra_error") == 0 and rw.get("held_for_review") == 1 and rw.get("success") == 0
              and rw.get("prep_s", 0) > 0 and rw.get("practice") == 1 and rw.get("practice_seed") == 1
              and rw.get("practice_perturbed") == 1 and rw.get("n_submits") == 6 and "success_any" in rw
              and all(isinstance(v, (int, float)) for v in rw.values()), f"reward.json {rw}")
    finally:
        for f in (data / "practice/supervisor.pid", data / "practice/server.pid"):
            kill(f)
        try:
            live.send_signal(signal.SIGKILL)
        except OSError:
            pass
        live.wait(10)
    if errs:
        print("FAIL practice / latency / episodes selftest:")
        for e in errs:
            print("  -", e)
        print("  (logs:", tmp, ")")
        return 1
    shutil.rmtree(tmp, ignore_errors=True)
    print("ok practice / latency / episodes: practice copy perturbed, pausable, closed at the live clock's start; "
          "prep_s, live_s, latency, episode_log, success_any, infra end before / after the first command; reward.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
