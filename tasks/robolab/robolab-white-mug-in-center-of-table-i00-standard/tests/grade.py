"""Standard-mode verifier: reads what the sim service (which the agent could not touch) wrote: /data/final.json (the
LIVE episode's result and the crash-recovery fields), /data/trajectory.npz, /data/live.mp4. The trial is graded by its
live episode (no grading replay): success = the live episode's success (RoboLab's
success term held at a control step of the episode the agent ran, the hold of the last command after the agent's phase
included) and no infrastructure failure. Numeric-only reward.json; a reward is written whatever final.json holds.

infra_error = 1 (no verdict on the agent, docs/protocol/tasks.md#grading): final.json is missing (the service never came up, or its
container was gone when the collect hook ran), unreadable, or not finalized (the collect hook did not finish); or the
service or the hook reported one: a give-up after crashes between calls (`sim_crashed`), a failed resume, the frozen
instance not rebuilt at the episode's start (`instance_mismatch`, before the agent was served), the episode never ended
for the hook, no record of the live episode (episode.json). A give-up after crashes inside the agent's calls
(`sim_crashed_on_call`) and a simulator error raised during the agent's calls (reason "error", `sim_error`) stay the
agent's 0. The video never decides anything (`video_rendered`).

A simulator divergence is an infrastructure failure too (infra_error = 1, sim_error = 1, sim_diverged = 1; issue #624: PhysX
can blow up the articulation): the service's own guard ended the episode on one (final.json `sim_diverged`, evidence in
`divergence`), or a checkpoint of episode.jsonl holds a robot proprio row that is not finite or has an arm joint more than
JOINT_EXCESS_TOL (1 rad) past ARM_ABS_LIMITS (the service guard's joint rule, checked here independently: `ckpt_diverged`,
`ckpt_first_step`). `divergence_count` = the diverged checkpoints, or 1 if only the service saw it (the service's flag and
the checkpoints after it are one event, never added). An excess of JOINT_EXCURSION_TOL (0.05 rad) up to 1 rad is an
excursion: a warning only (`sim_excursion`; `excursion_count` counted the same way), the result stands. `max_joint_excess_rad`: the largest excess seen."""
import json, math, os, shutil, traceback

ARM_ABS_LIMITS = (2.9, 1.77, 2.9, 3.08, 2.9, 3.76, 2.9)   # |q| bound of panda_joint1..7 (rad), rcb_robolab.ARM_ABS_LIMITS
JOINT_EXCESS_TOL = 1.0                                    # rcb_robolab.JOINT_EXCESS_TOL: a divergence (infra)
JOINT_EXCURSION_TOL = 0.05                                # rcb_robolab.JOINT_EXCURSION_TOL: an excursion (a warning)


def checkpoint_divergence(path):
    """(diverged checkpoints, the first one's step, excursion checkpoints, largest joint excess) over episode.jsonl's
    checkpoints' proprio rows (proprio[0:7] = panda_joint1..7). A missing or unreadable log, or a line that is not JSON, is
    no evidence either way."""
    first, worst, n_div, n_exc = None, 0.0, 0, 0
    try:
        with open(path) as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(e, dict) or e.get("ev") != "checkpoint" or not isinstance(e.get("proprio"), list):
                    continue
                pr = e["proprio"]
                try:
                    vals = [float(v) for v in pr if isinstance(v, (int, float)) and not isinstance(v, bool)]
                except (TypeError, ValueError):
                    continue
                bad = len(vals) != len(pr) or any(not math.isfinite(v) for v in vals)
                if not bad and len(vals) >= 7:
                    ex = max(abs(v) - l for v, l in zip(vals[:7], ARM_ABS_LIMITS))
                    worst = max(worst, ex)
                    bad = ex > JOINT_EXCESS_TOL
                    n_exc += int(JOINT_EXCURSION_TOL < ex <= JOINT_EXCESS_TOL)
                n_div += int(bad)
                if bad and first is None:
                    first = e.get("step") if isinstance(e.get("step"), int) else -1
    except OSError:
        pass
    return n_div, first, n_exc, worst

def agent_end_fields(d):
    """An agent-ended episode's record (docs/protocol/tasks.md#modes: final.json success_signal / ended_by, step_limit / steps_used):
    evidence only, never the verdict (numbers only: a bad value is 0); the runner reads ended_session_end."""
    if not isinstance(d, dict) or d.get("success_signal") != "hidden":
        return {}
    by = d.get("ended_by")
    out = {"ended_finish": int(by == "finish"), "ended_step_limit": int(by == "step_limit"),
           "ended_session_end": int(by == "session_end"), "hidden_success_seen": int(bool(d.get("hidden_success_seen")))}
    if d.get("step_limit"):
        def n(k):
            try:
                v = float(d.get(k) or 0)
            except (TypeError, ValueError):
                return 0
            return int(v) if abs(v) < 1e18 else 0      # NaN and inf too
        out.update(step_limit=n("step_limit"), steps_used=n("steps_used"))
    return out

LOG = os.environ.get("RCB_VERIFIER_LOG_DIR", "/logs/verifier"); DATA = os.environ.get("RCB_DATA", "/data")
os.makedirs(LOG, exist_ok=True)
def write(ok, out):
    open(f"{LOG}/reward.txt", "w").write("1\n" if ok else "0\n"); json.dump(out, open(f"{LOG}/reward.json", "w")); print(out)
NONE = {"success": 0, "live_success": 0, "graded_by_live": 1, "replays": 0, "finalized": 0, "sim_error": 0}   # no verdict could be read
p = f"{DATA}/final.json"
if not os.path.exists(p):
    write(False, {**NONE, "missing_log": 1, "grader_error": 0, "infra_error": 1}); raise SystemExit
try:
    d = json.load(open(p))
    if not isinstance(d, dict): raise ValueError(f"final.json holds a {type(d).__name__}, not an object")
except Exception:  # noqa: BLE001 -- a truncated or corrupt final.json is the infrastructure's failure, not the agent's
    traceback.print_exc()
    write(False, {**NONE, "missing_log": 0, "grader_error": 1, "infra_error": 1}); raise SystemExit
for f in ("live.mp4", "live.last.png", "trajectory.npz", "episode.jsonl"):
    try:
        if os.path.exists(f"{DATA}/{f}"): shutil.copy(f"{DATA}/{f}", f"{LOG}/{f}")
    except OSError:
        traceback.print_exc()                              # the evidence never decides the verdict
def div_step(v):
    """The control step of the service's divergence evidence (0 if none or not a number)."""
    try:
        s = float(v.get("control_step") or 0) if isinstance(v, dict) else 0.0
    except (TypeError, ValueError):
        return 0
    return int(s) if math.isfinite(s) else 0
def num(k):
    try: v = float(d.get(k) or 0)
    except (TypeError, ValueError): return 0.0
    return v if math.isfinite(v) else 0.0                  # reward.json takes finite numbers only
unfinished = not d.get("finalized")                        # the collect hook never completed final.json
ckpt_div, ckpt_step, ckpt_exc, ckpt_excess = checkpoint_divergence(f"{DATA}/episode.jsonl")
diverged = bool(d.get("sim_diverged")) or bool(ckpt_div)   # a simulator failure (docstring)
infra = bool(d.get("infra_error")) or unfinished or diverged
ok = bool(d.get("success")) and not infra and d.get("reason") != "error"   # docs/protocol/tasks.md#grading: a simulator error is the agent's 0
write(ok, {"success": int(ok), "live_success": int(bool(d.get("success"))), "graded_by_live": 1, "replays": 0,
           "finalized": int(not unfinished), "missing_log": 0, "n_actions": int(num("n_actions")), "sim_steps": int(num("control_steps")),
           "physics_steps": int(num("physics_steps")), "steps": int(num("steps")), "elapsed_s": num("elapsed_s"),
           "settle_steps": int(num("settle_steps")), "settle_error": int(bool(d.get("settle_error"))), "video_rendered": int(bool(d.get("video"))), "video_frames": int(num("video_frames")),
           "sim_error": int(d.get("reason") == "error" or diverged),   # a simulator error during the agent's calls: the agent's 0, unless it diverged (infra)
           "sim_diverged": int(diverged), "ckpt_diverged": int(bool(ckpt_div)), "ckpt_first_step": int(ckpt_step if ckpt_div else 0),
           "divergence_count": max(int(bool(d.get("sim_diverged"))), ckpt_div),   # the same event: never added (docstring)
           "sim_excursion": int(bool(d.get("sim_excursion")) or ckpt_exc > 0), "excursion_count": max(int(bool(d.get("sim_excursion"))), ckpt_exc),
           "max_joint_excess_rad": round(max(ckpt_excess, num("max_joint_excess_rad")), 4),
           "divergence_step": div_step(d.get("divergence")),
           "instance_mismatch": int(bool(d.get("instance_mismatch"))), "instance_exact": int(bool(d.get("instance_exact"))),
           "grader_error": 0,
           # an infrastructure failure, not the agent's (docs/protocol/tasks.md#grading): see the module docstring
           "infra_error": int(infra), "gave_up": int(bool(d.get("gave_up"))),
           "sim_crashed_on_call": int(d.get("reason") == "sim_crashed_on_call"),
           "sim_startups": int(num("sim_startups")), "resumes": int(num("resumes")),
           "resume_state_mismatch": int(num("resume_state_mismatch")), "resume_max_tcp_dev_m": num("resume_max_tcp_dev_m"),
           "resume_max_joint_dev": num("resume_max_joint_dev"), **agent_end_fields(d)})
