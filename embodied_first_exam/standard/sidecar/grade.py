"""Standard-mode verifier (the sidecar layer): grades what the sim service -- which the agent could not touch -- wrote.

/data/final.json holds the verdict of the live episode (docs/protocol/invariants.md H.4; owner, 2026-10-17): the sim
service judged the episode it ran by the task's rule, after the agent's container was stopped; nothing is replayed.
success = final.json's success (the live episode's, "graded_by": "live"; a benchmark's live_rule, such as a settle
window on the live simulator, can only take it away) AND not infra.
Writes /logs/verifier/reward.txt (1/0) and a numeric-only reward.json, and copies the evidence (the episode's video,
rendered from the trajectory after the verdict, its last frame, the trajectory, the event log) next to them for humans;
the evidence never decides the verdict.
infra_error = 1: no verdict on the agent (no or an unreadable final.json, the service never finished or failed to
finalize, it gave up after crashes not all inside the agent's calls, or the scene did not start at the frozen instance:
instance_mismatch). Every branch writes success, live_success, graded_by_live = 1, replays = 0, infra_error and
grader_error (docs/protocol/tasks.md#grading); sim_error = 1 when the graded episode ended on a simulator error (reason "error").
A realtime service's final.json (/spec.timing.realtime) also says how well its clock was kept; reward.json repeats
it (REALTIME below; docs/protocol/tasks.md#modes), and none of it decides the verdict.
The first attempt (docs/protocol/tasks.md#grading, the no-reset performance), reported beside the verdict and never deciding it:
first_success = the verdict when no reset was made, else final.json's first_success (0 when the service does not write
it: a success ends the trial); first_reason_code = how the first episode ended (FIRST_REASON). With resets the first
episode's trajectory and video (trajectory.first.npz, replay.first.mp4, replay.first.last.png) are copied too.
Also beside the verdict, never deciding it (docs/protocol/eai-standard.md "Episodes", #realtime "Latency", "Practice
service"): success_any (1 when any episode of the trial succeeded by its own end judgement, the graded one by the
verdict); a realtime service's run times prep_s and live_s, the practice copy's practice_calls, practice_resets,
practice_control_steps, practice_perturbed and practice_seed (-1: none; with sim access; the perturbation's values
are in final.json's practice_perturbation and in practice_perturbation.json, copied here), and the latency figures
n_submits, decide_s_p50 / _p90 / _max, decide_steps_p50 / _p90 and queue_s_p90 (a figure final.json does not have is
-1). held_for_review = 1: the graded episode ended on an adapter's "infra" end after the agent's first command, the
agent's 0 until an offline replay of the same commands decides (final.json infra_suspect: the reason).
"""
import json
import math
import os
import shutil
import traceback

DATA = os.environ.get("RCB_DATA", "/data")
LOG = os.environ.get("RCB_VERIFIER_LOG_DIR", "/logs/verifier")
os.makedirs(LOG, exist_ok=True)


def write(ok: bool, out: dict) -> None:
    with open(os.path.join(LOG, "reward.txt"), "w") as f:
        f.write("1\n" if ok else "0\n")
    with open(os.path.join(LOG, "reward.json"), "w") as f:
        json.dump(out, f)
    print(json.dumps(out))


def num(x, default: float = 0.0) -> float:
    """A finite number, or the default (reward.json takes numbers only)."""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return default
    return x if math.isfinite(x) else default


# Realtime only: slowdown S; clock_s, the wall seconds the clock ran; max_lag_s, the furthest a control step ran
# behind its time; stalls, the times the service dropped more than 0.5 s of debt instead of fast-forwarding the robot;
# stalled_s, the wall time dropped that way (the robot stood still while its clock should have run); stalled_share =
# stalled_s / clock_s; held_steps and late_steps; requests_refused (answered 4xx) and request_busy_s (simulator-thread
# time spent on requests). A field final.json does not have is 0.
REALTIME = {"slowdown": float, "clock_s": float, "max_lag_s": float, "stalls": int, "stalled_s": float,
            "stalled_share": float, "held_steps": int, "late_steps": int, "requests_refused": int,
            "request_busy_s": float}


RUN_TIMES = {"prep_s": float, "live_s": float}
PRACTICE = {"practice_calls": int, "practice_resets": int, "practice_control_steps": int}
LATENCY = ("n_submits", "decide_s_p50", "decide_s_p90", "decide_s_max", "decide_steps_p50", "decide_steps_p90",
           "queue_s_p90")


def realtime_fields(d: dict) -> dict:
    if not d.get("realtime"):
        return {}
    out = {"realtime": 1, **{k: kind(num(d.get(k))) for k, kind in REALTIME.items()},
           **{k: kind(num(d.get(k))) for k, kind in RUN_TIMES.items()}}
    lat = d.get("latency") if isinstance(d.get("latency"), dict) else {}
    out.update({k: num(lat.get(k), -1.0) for k in LATENCY})
    if "practice_calls" in d:                         # with sim access
        out.update({k: kind(num(d.get(k))) for k, kind in PRACTICE.items()},
                   practice=1, practice_perturbed=int(bool(d.get("practice_perturbed"))),
                   practice_seed=int(num(d.get("practice_seed"), -1.0)))
    return out


# How the first episode ended (final.json first_reason; the reason itself when no reset was made): 0 = not known.
FIRST_REASON = {"success": 1, "failed": 2, "reset": 3, "timeout": 4, "error": 5, "finished": 6,
                "step_limit": 7}   # any other reason: 9


def agent_end_fields(d: dict) -> dict:
    """An agent-ended episode's record (docs/protocol/tasks.md#modes: final.json success_signal / ended_by, step_limit / steps_used):
    evidence only; the runner reads ended_session_end."""
    if d.get("success_signal") != "hidden":
        return {}
    by = d.get("ended_by")
    out = {"ended_finish": int(by == "finish"), "ended_step_limit": int(by == "step_limit"),
           "ended_session_end": int(by == "session_end"), "hidden_success_seen": int(bool(d.get("hidden_success_seen")))}
    if d.get("step_limit"):
        out.update(step_limit=int(num(d.get("step_limit"))), steps_used=int(num(d.get("steps_used"))))
    return out


def first_attempt(d: dict, ok: bool, infra: bool) -> dict:
    resets = int(num(d.get("resets")))
    first = ok if resets == 0 else bool(d.get("first_success")) and not infra
    why = d.get("first_reason") if "first_reason" in d else (d.get("reason") if resets == 0 else None)
    return {"first_success": int(first), "first_reason_code": FIRST_REASON.get(str(why), 9) if why else 0}


# Every branch writes these keys (docs/protocol/tasks.md#grading): a missing or unreadable final.json as well as a graded one.
BASE = {"success": 0, "live_success": 0, "graded_by_live": 1, "replays": 0, "live_rule": 0, "live_verdict_error": 0,
        "finalized": 0, "missing_log": 0, "infra_error": 0, "grader_error": 0, "sim_error": 0, "sim_crashed_on_call": 0,
        "instance_mismatch": 0, "n_actions": 0, "sim_steps": 0, "calls": 0, "rows": 0, "resets": 0, "reset_budget": 0,
        "sim_startups": 0, "elapsed_s": 0.0, "video_rendered": 0, "first_success": 0, "first_reason_code": 0,
        "success_any": 0, "held_for_review": 0}


def main() -> None:
    path = os.path.join(DATA, "final.json")
    if not os.path.exists(path):
        write(False, {**BASE, "missing_log": 1, "infra_error": 1})
        return
    try:
        with open(path) as f:
            d = json.load(f)
        if not isinstance(d, dict):
            raise ValueError("final.json is not a JSON object")
        live = bool(d.get("live_success"))
        graded = d.get("graded_by") == "live"         # the service's verdict on the live episode is in
        failed_finalize = bool(d.get("finalize_error"))
        unfinished = not d.get("finalized")
        mismatch = bool(d.get("instance_mismatch")) or str(d.get("reason") or "").startswith("instance_mismatch")
        infra = bool(d.get("infra_error")) or failed_finalize or unfinished or mismatch
        ok = bool(d.get("success")) and live and graded and not infra and d.get("reason") != "error"   # docs/protocol/tasks.md#grading: a simulator error is the agent's 0
        out = {**BASE, "success": int(ok), "live_success": int(live), "graded_by_live": 1, "replays": 0,
               "live_rule": int(bool(d.get("live_rule", True))),
               "live_verdict_error": int(bool(d.get("live_verdict_error"))),
               "finalized": int(not unfinished), "missing_log": 0, "infra_error": int(infra),
               "grader_error": int(failed_finalize), "sim_error": int(d.get("reason") == "error"),
               "sim_crashed_on_call": int(d.get("reason") == "sim_crashed_on_call"), "instance_mismatch": int(mismatch),
               "n_actions": int(d.get("n_actions") or 0), "sim_steps": int(d.get("control_steps_total") or 0),
               "calls": int(d.get("calls") or 0), "rows": int(d.get("rows") or 0), "resets": int(d.get("resets") or 0),
               "reset_budget": int(d.get("reset_budget") or 0),
               "sim_startups": int(d.get("sim_startups") or 0), "elapsed_s": float(d.get("elapsed_s") or 0.0),
               "video_rendered": int(bool(d.get("video"))), **first_attempt(d, ok, infra), **realtime_fields(d),
               "success_any": int((ok or bool(d.get("success_any"))) and not infra),
               "held_for_review": int(bool(d.get("held_for_review")) and not infra),
               **agent_end_fields(d)}
    except Exception:  # noqa: BLE001 -- an unreadable final.json is the grader's failure, not the agent's
        traceback.print_exc()
        write(False, {**BASE, "infra_error": 1, "grader_error": 1})
        return
    for name in ("replay.mp4", "replay.last.png", "trajectory.npz", "episode.jsonl", "trajectory.first.npz",
                 "replay.first.mp4", "replay.first.last.png", "latency.jsonl"):
        try:
            if os.path.exists(os.path.join(DATA, name)):
                shutil.copy(os.path.join(DATA, name), os.path.join(LOG, name))
        except OSError:
            traceback.print_exc()
    try:                                             # the practice copy's perturbation (with sim access): evidence
        src = os.path.join(DATA, "practice", "perturbation.json")
        if os.path.exists(src):
            shutil.copy(src, os.path.join(LOG, "practice_perturbation.json"))
    except OSError:
        traceback.print_exc()
    write(ok, out)


if __name__ == "__main__":
    main()
