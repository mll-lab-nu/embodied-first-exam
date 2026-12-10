#!/usr/bin/env python3
"""scripts/replay_held.py on a toy simulator (numpy; no image, no docker): a real sidecar service
(embodied_first_exam/standard/sidecar/rcb_service.py, in-process) runs episodes that end in an adapter "infra" end after
the agent's commands (held for review); the replay (replay_held.replay, which --inner runs in the sim image) decides:

- a breakdown the agent's rows cause (row[1] > 0.04) reproduces at the same control step: "agent";
- a one-off breakdown the rows do not cause (a flag file the toy consumes) does not: "infra";
- a held episode after a reset is replayed from its own first journal row; the graded episode (final.json resets) is
  the one replayed, not an earlier held one;
- a journal changed after the fact leaves the logged state hashes: "undetermined";
- a replay that ends the episode at the logged step without a breakdown (part off the table): "undetermined";
- no logged state hash inside the episode to check: "undetermined";
- a trial that is not held, or whose held episode was followed by a reset (the graded episode is not held), is refused:
  main() exits non-zero and writes nothing;
- main(): the trial's digest (lock.json, or the runner's copy in <job>.copies.json) against the task's DIGEST; a
  mismatch or an unknown digest turns "infra" into "undetermined"."""
import contextlib
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "embodied_first_exam/standard/sidecar"))
sys.path.insert(0, str(ROOT / "embodied_first_exam/standard"))
import rcb1  # noqa: E402
import rcb_service  # noqa: E402
import replay_held as rh  # noqa: E402

fails: list[str] = []
FLAG = {"path": None}


def check(cond, msg):
    if not cond:
        fails.append(msg)


class Toy:
    """x moves by row[0]; x >= 5 is a success; row[1] > 0.04 breaks the simulator (the agent's doing); row[1] < -0.04
    knocks the part off the table (an ordinary failure end); a flag file breaks it once (not the agent's doing)."""
    raw_dim = 2
    control_dt = 0.01
    max_control_steps = 400
    proprio_layout = ["x"]
    cameras = ["c"]
    depth_cameras: list = []

    def __init__(self):
        self.reset()

    def spec(self):
        return {"cameras": {}, "action_types": {"joints": {"dim": 2}}}

    def interpolable(self, t):
        return True

    def images(self, cams, depth):
        return {c: np.zeros((2, 2, 3), np.uint8) for c in cams}, {}

    def proprio(self):
        return np.array([self.x], np.float32)

    def clip(self, t, rows):
        return rows, []

    def to_sim(self, t, row):
        return np.asarray(row, float)

    def command(self, t):
        return np.zeros(2)

    def hold(self):
        return "joints", np.zeros(2)

    def step(self, row):
        self.x += float(row[0])
        self.n += 1
        if FLAG["path"] and os.path.exists(FLAG["path"]):
            os.remove(FLAG["path"])
            return True, False, {"infra": "toy_external_fault"}
        if float(row[1]) > 0.04:
            return True, False, {"infra": "toy_breakdown"}
        if float(row[1]) < -0.04:
            return True, False, {"why": "part_off_table"}
        if self.x >= 5:
            return False, True, {}
        return False, False, {}

    def reset(self):
        self.x, self.n = 0.0, 0

    def state_sha(self):
        return hashlib.sha256(np.array([self.x, self.n]).tobytes()).hexdigest()[:12]

    def save_trajectory(self, rows, path, meta):
        np.savez(path, actions=rows)

    def render_video(self, rows, path):
        with open(path, "wb") as f:
            f.write(b"mp4")


def submit(svc, rows):
    body = rcb1.encode({"type": "joints", "dt": 0.01, "video": "none"},
                       [rcb1.array_part("actions", np.asarray(rows, dtype=np.float64))])
    code, ctype, out = svc.handle("POST", "/submit", body)
    return code, (json.loads(out) if ctype == "application/json" else rcb1.decode(out)[0])


def run_trial(tmp: Path, plan) -> Path:
    data = tmp / "data"
    data.mkdir(parents=True)
    FLAG["path"] = str(data / "flag")
    svc = rcb_service.Service(Toy(), data=str(data), reset_budget=3, wall_clock_s=600)
    svc.start()
    plan(svc, data)
    svc.on_sigusr1()
    svc.poll()
    return data


def chunk(n, v=0.01, brk=0.0, first=0.0):
    r = np.zeros((n, 2))
    r[:, 0] = v
    r[-1, 1] = brk
    r[0, 1] = first or r[0, 1]
    return r


def agent_breaks(svc, data):
    submit(svc, chunk(30))
    submit(svc, chunk(20, brk=0.05))              # the last row breaks it


def external_fault(svc, data):
    submit(svc, chunk(30))
    (data / "flag").write_text("")
    submit(svc, chunk(20))                        # breaks at its first row; the rows are not the cause


def after_reset(svc, data):
    submit(svc, chunk(25))
    svc.handle("POST", "/reset", json.dumps({}).encode())
    submit(svc, chunk(40))
    submit(svc, chunk(10, brk=0.05))


def off_table(svc, data):
    submit(svc, chunk(30))
    (data / "flag").write_text("")
    submit(svc, chunk(20, first=-0.05))           # live: the flag breaks it; replayed: the row ends it ordinarily


def held_then_fault(svc, data):
    agent_breaks(svc, data)                       # episode 0: held (the agent's breakdown), 50 rows
    svc.handle("POST", "/reset", json.dumps({}).encode())
    external_fault(svc, data)                     # episode 1, the graded one: held (a one-off)


def held_then_graded(svc, data):
    external_fault(svc, data)                     # episode 0: held
    svc.handle("POST", "/reset", json.dumps({}).encode())
    submit(svc, chunk(10))                        # episode 1, the graded one: not held


def run_main(task, trial):
    """main() on a trial, the docker replay replaced by the in-process one. Returns the exit code."""
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return rh.main([str(task), str(trial)])
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1


def as_trial(base, name, src, digest=None):
    """A Harbor trial dir <base>/jobs/g/<name> with src's data in artifacts/data and lock.json (digest)."""
    trial = base / "jobs" / "g" / name
    shutil.copytree(src, trial / "artifacts" / "data")
    if digest:
        (trial / "lock.json").write_text(json.dumps({"task": {"name": "toy-task", "digest": digest}}))
    return trial


def main() -> int:
    base = Path(tempfile.mkdtemp(prefix="replay_held_"))
    try:
        cases = [("agent_breaks", agent_breaks, "agent", 50), ("external_fault", external_fault, "infra", 31),
                 ("after_reset", after_reset, "agent", 50)]
        for name, plan, want, steps in cases:
            data = run_trial(base / name, plan)
            fin = json.loads((data / "final.json").read_text())
            check(fin.get("held_for_review") is True and not fin.get("infra_error"),
                  f"{name}: final.json not held for review: {fin.get('held_for_review')}, {fin.get('infra_suspect')}")
            res = rh.replay(data, Toy)
            check(res["verdict"] == want, f"{name}: verdict {res['verdict']} ({res.get('why')}), want {want}")
            check(res["steps_logged"] == steps, f"{name}: {res['steps_logged']} steps logged, want {steps}")
            if name == "after_reset":
                check(res["ep_start"] == 25 and res["resets"] == 1, f"after_reset: ep_start {res['ep_start']}")
        # a journal changed after the fact: the logged hashes catch it
        data = base / "agent_breaks" / "data"
        j = np.fromfile(data / "trajectory_live.f64").reshape(-1, 2)
        j[5, 0] += 0.5
        j.tofile(data / "trajectory_live.f64")
        res = rh.replay(data, Toy)
        check(res["verdict"] == "undetermined" and "hash" in res["why"], f"tampered: {res}")
        # not held: refused
        data = run_trial(base / "plain", lambda svc, d: submit(svc, chunk(10)))
        try:
            rh.replay(data, Toy)
            fails.append("plain: a trial without infra_suspect was replayed")
        except SystemExit:
            pass
        # the host side finds the data directory of a Harbor trial
        trial = base / "trial"
        shutil.copytree(base / "agent_breaks" / "data", trial / "artifacts" / "data")
        check(rh.data_dir(trial) == trial / "artifacts" / "data", "data_dir: artifacts/data not found")
        check(rh.trial_root(trial / "artifacts" / "data", trial / "artifacts" / "data") == trial, "trial_root")

        # an ordinary end at the logged step (the part off the table), not a breakdown: undetermined, never infra
        data = run_trial(base / "off_table", off_table)
        fin = json.loads((data / "final.json").read_text())
        check(fin.get("held_for_review") is True, f"off_table: final.json not held: {fin.get('infra_suspect')}")
        res = rh.replay(data, Toy)
        check(res["verdict"] == "undetermined" and res["replay_step"] == 31 and "without a breakdown" in res["why"]
              and res["infra_conditions"]["held_step_clean"] is False, f"off_table: {res}")
        # the graded episode (final.json resets = 1) is replayed, not the earlier held one: a one-off, so infra
        data = run_trial(base / "held_then_fault", held_then_fault)
        fin = json.loads((data / "final.json").read_text())
        res = rh.replay(data, Toy)
        check(fin.get("held_for_review") is True and fin["resets"] == 1 and res["resets"] == 1
              and res["ep_start"] == 50 and res["steps_logged"] == 31 and res["verdict"] == "infra",
              f"held_then_fault: {fin.get('resets')} {res}")
        f2 = dict(fin, resets=0)                  # final.json naming another episode than its end: refused
        (data / "final.json").write_text(json.dumps(f2))
        try:
            rh.replay(data, Toy)
            fails.append("held_then_fault: a final.json resets that is not the held end's was replayed")
        except SystemExit:
            pass
        # no logged state hash inside the episode (checkpoint lines removed): undetermined
        data = run_trial(base / "no_hash", external_fault)
        ev = [e for e in rh.events(data) if e.get("ev") != "submit"]
        (data / "episode.jsonl").write_text("".join(json.dumps(e) + "\n" for e in ev))
        res = rh.replay(data, Toy)
        check(res["verdict"] == "undetermined" and res["hashes_checked"] == 0
              and res["infra_conditions"] == {"hashes_checked": False, "held_step_clean": True, "digest_match": None},
              f"no_hash: {res}")

        # main(): refusals, digest
        task = base / "toy-task"
        task.mkdir()
        dg = "sha256:" + "a" * 64
        (task / "DIGEST").write_text(dg + "\n")
        rh.run_in_image = lambda task, data, timeout, keep: rh.replay(data, Toy)
        for name, plan in (("plain", None), ("held_then_graded", held_then_graded)):
            src = base / name / "data" if plan is None else run_trial(base / name, plan)
            if plan is not None:
                fin = json.loads((src / "final.json").read_text())
                check(not fin.get("held_for_review") and fin["resets"] == 1, f"{name}: final.json {fin}")
            t = as_trial(base, name, src, dg)
            code = run_main(task, t)
            check(code not in (0, None) and not list(t.rglob(rh.RESULT)),
                  f"{name}: main exit {code}, wrote {list(t.rglob(rh.RESULT))}")
        src = base / "external_fault" / "data"
        for name, digest, want in (("same", dg, "infra"), ("other", "sha256:" + "b" * 64, "undetermined"),
                                   ("unknown", None, "undetermined"), ("copy", "sha256:" + "c" * 64, "infra")):
            if name == "copy":                    # the runner's own copy of this version
                (base / "jobs" / "g.copies.json").write_text(
                    json.dumps({"toy-task": {"copy": "sha256:" + "c" * 64, "source": dg}}))
            t = as_trial(base, name, src, digest)
            code = run_main(task, t)
            out = json.loads((t / rh.RESULT).read_text())
            check(out["verdict"] == want and code == (0 if want == "infra" else 3)
                  and out["digest_match"] is {"same": True, "other": False, "unknown": None, "copy": True}[name]
                  and out["infra_conditions"]["hashes_checked"] and out["infra_conditions"]["held_step_clean"],
                  f"digest {name}: exit {code} {out}")
    finally:
        shutil.rmtree(base, ignore_errors=True)
    for f in fails:
        print("FAIL", f)
    if fails:
        return 1
    print("replay_held: agent-caused breakdown -> agent, one-off -> infra, after a reset, graded episode chosen, "
          "tampered / ordinary end / no hash / digest mismatch -> undetermined, not held -> refused: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
