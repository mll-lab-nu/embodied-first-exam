"""Verifier entry point: replay /app/output/trajectory.npz from the frozen instance and write Harbor rewards.

    python /tests/grade.py --family banana_in_bowl --instance /tests/instance.json --traj /app/output/trajectory.npz

Writes /logs/verifier/reward.txt (1/0), reward.json (numeric fields only — Harbor rejects strings), and a
human-viewable replay video /logs/verifier/replay.mp4 (viewport camera + wrist camera) plus replay.last.png.
Up to `--repeat` N fresh-process replays (`rcb_robolab.py replay`; default 1, tests/test.sh passes the task's
`[metadata] replays`; on Isaac only the first replay in a process is bit-exact, env.reset_to does not restore every PhysX
internal) decide, stopping at the first that completes the task: RoboLab's PhysX does not replay bit-wise across processes
and hosts (tasks/robolab/README.md), so the attempt succeeds if ANY replay succeeds (docs/protocol/tasks.md#grading). Every graded replay is
filmed into the same file, so the video kept is the deciding replay's (the successful one, else the last); the filming
never decides. reward.json: `replays` (run), `replays_succeeded`, `success_replay` (1-based, 0 none), `all_success`,
`deterministic` (the replays run ended in one final-state hash: evidence only, 1 with one replay) and
`determinism_checked` (more than one replay ran). The frozen scene rebuilt in each replay must also match
the recorded one (`instance_ok`: exact state hash, or every object / joint pose within tolerance on another host).

Whose failure a 0 is (every path writes a reward; `deterministic`, `grader_error` and `infra_error` are always present):
- the agent's: no file (`missing_trajectory`), another family's trajectory (`wrong_family`), a file that is not a
  trajectory (`bad_trajectory`: not an npz, no `task` / `actions` entry, any entry larger than MAX_STEPS x ACTION_DIM
  float64 numbers + MAX_MEMBER_MARGIN bytes unpacked (checked on the zip directory before it is read; `too_large`),
  pickled or object arrays, the wrong shape, NaN/inf, more than MAX_STEPS rows), or no replay completing the task. The
  replays read a copy holding only the checked `task` and `actions`: no other entry
  of the agent's file is ever unpacked;
- the simulator's (`infra_error` = 1, `sim_error` = 1, `sim_diverged` = 1: no verdict on the agent; issue #624): no replay
  completed the task without a simulator divergence and at least one replay diverged (rcb_robolab.DivergenceGuard: a
  non-finite robot or object state, an arm joint more than 1 rad past its limit, an object teleported or out of the
  workspace, a kinematic table or the robot base moved; the replay stops there; read from each replay's `sim_record`;
  `divergence_count` = the replays that diverged). A joint 0.05-1 rad past its limit is an excursion, a warning only (`sim_excursion`, `excursion_count`). A diverged replay is never a success, whatever the task's term
  said; a later replay can still succeed. Each replay also writes its arm joints after every control step to
  replay_joints_<n>.npz in the log directory (`rcb_robolab.py replay --joint-log`: evidence, never the verdict);
- the verifier's (`grader_error` = 1, with `infra_error` = 1: no verdict on the agent): a replay process that ends
  without a result (Isaac died) or runs out of its time limit (`replay_timed_out`), the rebuilt frozen scene not matching
  the recorded instance (`instance_ok` = 0: the host, not the trajectory), or any other error in this script.
"""
from __future__ import annotations
import argparse, json, os, subprocess, sys, tempfile, time, traceback, zipfile
import numpy as np

LOG_DIR = os.environ.get("RCB_VERIFIER_LOG_DIR", "/logs/verifier")
# Wall-clock limit of ONE replay process, scaled with the trajectory (time limits only; the verdict rules do not depend on
# them). The grader accepts up to MAX_STEPS rows, and a trajectory that never reaches the goal is replayed to its last row.
# Measured: Isaac start + scene build ~2 min, replays ~15-20 control steps/s; the allowance is
# REPLAY_STARTUP_S for the start plus half the nominal rate (REPLAY_MIN_RATE control steps/s), never below the old flat
# 1800 s. task.toml's [verifier] timeout_sec fits the task's N replays of a MAX_STEPS-row trajectory plus overhead, so a
# replay that is too slow ends here with a written reward (`replay_timed_out`), never with Harbor killing the verifier.
REPLAY_FLOOR_S, REPLAY_STARTUP_S, REPLAY_MIN_RATE = 1800.0, 900.0, 7.5
MAX_MEMBER_MARGIN = 1 << 20   # bytes an .npz entry may hold beyond MAX_STEPS x ACTION_DIM float64 numbers (the .npy header)


def replay_timeout(n_steps: int) -> float:
    return max(REPLAY_FLOOR_S, REPLAY_STARTUP_S + n_steps / REPLAY_MIN_RATE)


def load_trajectory(path: str, family: str, action_dim: int, max_steps: int):
    """(actions, None), or (None, reward fields) when the file is not a gradable trajectory of this family. Everything
    here is the agent's deliverable: a file that cannot be read is the agent's 0 (`bad_trajectory`), not a grader error."""
    try:
        if not zipfile.is_zipfile(path):                   # a bare .npy (or anything else) is not the tooling's .npz
            return None, {"bad_trajectory": 1}
        limit = max_steps * action_dim * 8 + MAX_MEMBER_MARGIN
        with zipfile.ZipFile(path) as z:                   # entry sizes before anything is unpacked: a small file that
            sizes = {i.filename: i.file_size for i in z.infolist()}   # inflates to gigabytes is the agent's 0, not an OOM
        if "task.npy" not in sizes or "actions.npy" not in sizes:
            return None, {"bad_trajectory": 1}
        if max(sizes.values()) > limit:                    # every entry: np.load reads an entry named `actions` (no
            return None, {"bad_trajectory": 1, "too_large": 1}   # .npy) before `actions.npy`
        d = np.load(path, allow_pickle=False)              # pickled content, a corrupt member: ValueError, OSError, ...
        task = str(d["task"])                              # no `task` entry: KeyError; an object array: ValueError
    except Exception as exc:  # noqa: BLE001
        print(f"[grade] unreadable trajectory: {exc!r}", file=sys.stderr, flush=True)
        return None, {"bad_trajectory": 1}
    if task != family:
        return None, {"wrong_family": 1}
    try:
        acts = np.asarray(d["actions"], dtype=np.float32)
    except Exception as exc:  # noqa: BLE001
        print(f"[grade] unreadable actions: {exc!r}", file=sys.stderr, flush=True)
        return None, {"bad_trajectory": 1}
    if acts.ndim != 2 or acts.shape[1] != action_dim or acts.shape[0] > max_steps or not np.all(np.isfinite(acts)):
        return None, {"bad_trajectory": 1, "n_actions": int(acts.shape[0]) if acts.ndim == 2 else 0}
    return acts, None


def write(ok: bool, out: dict) -> None:
    os.makedirs(LOG_DIR, exist_ok=True)
    open(os.path.join(LOG_DIR, "reward.txt"), "w").write("1\n" if ok else "0\n")
    json.dump(out, open(os.path.join(LOG_DIR, "reward.json"), "w"))
    print(json.dumps(out), flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--family", required=True); ap.add_argument("--instance", required=True)
    ap.add_argument("--traj", default="/app/output/trajectory.npz"); ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--no-video", action="store_true"); ap.add_argument("--video-fps", type=int, default=15)
    a = ap.parse_args()
    a.repeat = max(1, a.repeat)                            # at least the one replay that decides
    # Agent interaction cost from the tooling's append-only log (whole debugging history, not just the deliverable).
    # The log lives in the agent's container, so these fields are SELF-REPORTED cost accounting, not evidence
    # (agent_cost_self_reported = 1); the parser must survive any content the agent may have written there.
    cost = {"agent_sessions": 0, "agent_resets": 0, "agent_sim_steps": 0, "agent_records": 0, "agent_replays": 0, "agent_cost_self_reported": 1}
    try:
        with open("/app/output/rcb_session_log.jsonl") as f:
            for i, line in enumerate(f):
                if i > 200_000 or len(line) > 10_000: break
                try:
                    e = json.loads(line); ev = e.get("ev") if isinstance(e, dict) else None
                    if ev == "session_start": cost["agent_sessions"] += 1
                    elif ev == "reset": cost["agent_resets"] += 1
                    elif ev == "session_end": cost["agent_sim_steps"] += min(int(float(e.get("sim_steps", 0) or 0)), 10**9)
                    elif ev == "record": cost["agent_records"] += 1
                    elif ev == "replay": cost["agent_replays"] += 1
                except Exception:  # noqa: BLE001 — one bad line must not sink the verdict
                    continue
    except Exception:  # noqa: BLE001
        pass
    os.environ["RCB_SESSION_LOG"] = ""  # the verifier's own sessions must not be counted
    ZERO = {"success": 0, "deterministic": 0, "grader_error": 0, "infra_error": 0}     # an early exit: the agent's 0
    ERR = {"success": 0, "deterministic": 0, "grader_error": 1, "infra_error": 1}      # no verdict on the agent
    if not os.path.isfile(a.traj):
        write(False, {**ZERO, "missing_trajectory": 1, **cost}); return 0
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # the verifier's own copy of the tooling
        from rcb_robolab import MAX_STEPS, ACTION_DIM
        acts, bad = load_trajectory(a.traj, a.family, ACTION_DIM, MAX_STEPS)
        if bad is not None:
            write(False, {**ZERO, **bad, **cost}); return 0
        tool = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rcb_robolab.py")
        # the replays read only what was checked here (the tooling's replay unpacks every entry of the file it is given)
        traj = os.path.join(tempfile.mkdtemp(prefix="rcb_grade_"), "trajectory.npz")
        np.savez(traj, actions=acts, task=np.array(a.family))
        t0 = time.time(); runs = []; outs = []; limit = replay_timeout(int(acts.shape[0]))
        for i in range(a.repeat):                          # stop at the first replay that succeeds
            video = os.path.join(LOG_DIR, "replay.mp4") if not a.no_video else None   # never affects the verdict
            cmd = [sys.executable, tool, "replay", "--task", a.family, "--instance", a.instance, "--traj", traj,
                   "--joint-log", os.path.join(LOG_DIR, f"replay_joints_{i + 1}.npz")] + (["--video", video, "--fps", str(a.video_fps)] if video else [])
            try:
                p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=sys.stderr, text=True, timeout=limit, env={**os.environ, "RCB_SESSION_LOG": ""})
            except subprocess.TimeoutExpired:
                print(f"[grade] replay {i + 1} exceeded its {limit:.0f} s limit ({len(acts)} rows)", file=sys.stderr, flush=True)
                write(False, {**ERR, "replay_timed_out": 1, "replay_timeout_s": round(limit, 1), "n_actions": int(len(acts)),
                              "replays": len(outs), "replay_wall_s": round(time.time() - t0, 1), **cost}); return 0
            run = {"error": f"replay process rc={p.returncode}"}
            for line in p.stdout.splitlines():             # the last JSON object the CLI printed (Isaac writes to stdout too)
                if line.startswith("{"):
                    try:
                        v = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(v, dict): run = v
            o = (run.get("replays") or [{}])[0]
            if "error" in run or not o:
                print(f"[grade] replay {i + 1} gave no result: {run.get('error')}", file=sys.stderr, flush=True)
                write(False, {**ERR, "replay_failed": 1, "n_actions": int(len(acts)), "replays": len(outs),
                              "replay_wall_s": round(time.time() - t0, 1), **cost}); return 0
            rec = o.get("sim_record") if isinstance(o.get("sim_record"), dict) else {}   # the tooling's state-check record
            o = {**o, **rec, "diverged": bool(rec.get("diverged") or o.get("sim_error"))}
            o["success"] = bool(o.get("success")) and not o["diverged"]   # a diverged replay is never a success
            runs.append(run); outs.append(o)
            if not run.get("instance_matches") or o.get("success"):   # no verdict (instance_ok 0 below), or a success
                break
        all_success = all(o.get("success") for o in outs)
        diverged = sum(1 for o in outs if o.get("diverged"))
        deterministic = len({o.get("state_sha") for o in outs}) == 1   # evidence only; one replay: 1, nothing compared
        instance_ok = all(bool(r.get("instance_matches")) for r in runs)
        won = next((k + 1 for k, o in enumerate(outs) if o.get("success")), 0)
        ok = bool(won) and instance_ok
        sim_diverged = bool(diverged) and not ok              # no clean success, and the simulator diverged: no verdict
        div = next((o.get("divergence") for o in outs if o.get("diverged")), None)
        div = div if isinstance(div, dict) else {}
        dec = outs[won - 1] if won else outs[-1]            # the deciding replay: the successful one, else the last
        out = {"success": int(ok), "all_success": int(all_success), "deterministic": int(deterministic),
               "determinism_checked": int(len(outs) >= 2), "replays": len(outs), "replays_max": a.repeat,
               "replays_succeeded": int(bool(won)), "success_replay": won,
               "instance_ok": int(instance_ok), "instance_exact": int(all(bool(r.get("instance_exact")) for r in runs)), "n_actions": int(len(acts)),
               "sim_steps": int(dec.get("sim_steps") or 0), "final_reward": float(dec.get("progress") or 0.0),
               "replay_wall_s": round(time.time() - t0, 1), "replay_timeout_s": round(limit, 1),
               # the rebuilt frozen scene is not the recorded one: this host, not the trajectory (no verdict on the agent)
               "grader_error": int(not instance_ok), "infra_error": int(not instance_ok or sim_diverged),
               "sim_error": int(sim_diverged), "sim_diverged": int(sim_diverged), "replays_diverged": diverged,
               "divergence_count": diverged, "excursion_count": sum(1 for o in outs if o.get("sim_excursion")),
               "sim_excursion": int(any(o.get("sim_excursion") for o in outs)),
               "divergence_step": int(div.get("control_step") or 0) if isinstance(div.get("control_step"), int) else 0,
               "max_joint_excess_rad": round(max([float(o.get("max_joint_excess_rad") or 0.0) for o in outs] + [0.0]), 4),
               "video_rendered": int(os.path.isfile(os.path.join(LOG_DIR, "replay.mp4"))), **cost}
        write(ok, out)
    except Exception:  # noqa: BLE001
        traceback.print_exc(file=sys.stderr)
        write(False, {**ERR, **cost})
    return 0


if __name__ == "__main__":
    sys.exit(main())
