#!/usr/bin/env python3
"""Offline review of a trial held for review (docs/protocol/eai-standard.md, "Service errors").

A standard or realtime trial whose adapter reported a simulator breakdown ({"infra": reason} from step()) after the
agent's first command of the episode ends as the agent's 0 with final.json `infra_suspect` + `held_for_review` (and
reward.json `held_for_review` = 1). A reset clears it, so the held episode is always the graded one: episode
final.json `resets` (0-based), whose last "end" in episode.jsonl carries the same `resets` and `infra_suspect`. This
script decides it: it replays that episode's executed control steps (the journal, trajectory_live.f64, from the
episode's first row `ep_start` through the step that broke down) in a fresh simulator of the same task, built from the
frozen instance exactly as a crash resume rebuilds it (rcb_service.Service._resume), and checks the episode's logged
state hashes on the way. A trial that is not held (final.json `held_for_review` not true), or whose graded episode has
no such end, is refused: exit 2, nothing written.

  verdict "agent"         the breakdown reproduced at the same control step: the agent's commands caused it, the 0
                          stands;
  verdict "infra"         all three hold (each recorded in `infra_conditions`): `hashes_checked` >= 1 (at least one
                          logged state hash inside the episode, after its first row, matched the replay; the start's
                          hash does not count) and none differed; `held_step_clean` (every row was replayed and the
                          held step itself, the episode's last row, the one that broke down live, ran with done false);
                          `digest_match` (the trial's digest, <trial>/lock.json `task.digest` or the runner's copy of
                          the task in <jobs>/<job>.copies.json, is the task dir's DIGEST). The breakdown was the
                          simulator's or the machine's: the trial is infrastructure (infra_error = 1, rerun it);
  verdict "undetermined"  anything else: a state hash differs, the scene did not start at the frozen instance, the
                          replay ended the episode another way or at another step (an ordinary end such as a part off
                          the table at the logged step included), no hash could be checked, the digest differs or is
                          unknown, the replay raised, did not finish or ran past --timeout: a person decides.

The result goes next to the trial: <trial>/held_replay.json (with --out, there instead). Nothing in the trial is
changed; the analysis reads held_replay.json (verdict "infra": count the trial as infra_error = 1).

    python3 scripts/replay_held.py <task dir> <trial dir> [--out PATH] [--timeout S] [--keep]

<trial dir> is a Harbor trial directory (its artifacts/data/ holds what the sim sidecar wrote: final.json,
episode.jsonl, trajectory_live.f64; lock.json holds its digest) or that data directory itself. The replay runs in the
task's own sim image: `docker compose run` of the task's `sim` service (its entrypoint, environment and GPU
reservation; build it first or let compose build it, within --timeout, default 7200 s), with the data mounted
read-only at /held and this script at /opt/replay_held.py, run with --inner. Use the task directory at the DIGEST the
trial ran (git checkout of that commit): another image may replay differently. Whatever happens (a hang past
--timeout, an exception, Ctrl-C), the compose project is taken down (`down -v --remove-orphans --rmi local`, unless
--keep) and the temporary compose file removed.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

RESULT = "held_replay.json"
MARK = "HELD_REPLAY_RESULT "
TIMEOUT_S = 7200


def events(data: Path) -> list[dict]:
    out = []
    with open(data / "episode.jsonl") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass                      # a line cut by a kill: the rest of the log stands
    return out


def final_of(data: Path) -> dict:
    try:
        return json.loads((data / "final.json").read_text())
    except (OSError, ValueError):
        return {}


def held_episode(ev: list[dict], fin: dict) -> dict:
    """The held episode: the graded one (final.json `resets`), refused unless final.json holds it for review and the
    episode's last end carries infra_suspect. Its first journal row (ep_start), its rows (journal_rows), and the state
    hashes logged inside it."""
    if fin.get("held_for_review") is not True or not fin.get("infra_suspect"):
        raise SystemExit("final.json has no held_for_review = true with infra_suspect: not held for review")
    try:
        idx = int(fin["resets"])
    except (KeyError, TypeError, ValueError):
        raise SystemExit("final.json has no resets: the held episode is unknown") from None
    at = [i for i, e in enumerate(ev) if e.get("ev") == "end" and int(e.get("resets", 0)) == idx]
    if not at:
        raise SystemExit(f"episode.jsonl has no end of episode {idx} (final.json resets): replay it by hand")
    end = ev[at[-1]]                          # the last end of the episode (a resume may log it again)
    if not end.get("infra_suspect"):
        raise SystemExit(f"the end of episode {idx} (the graded one) carries no infra_suspect: not held")
    if str(end["infra_suspect"]) != str(fin["infra_suspect"]):
        raise SystemExit(f"the end of episode {idx} and final.json name different breakdowns: replay it by hand")
    for k in ("ep_start", "journal_rows"):
        if k not in end:
            raise SystemExit(f"the held end has no {k} (written before 0.10.1): replay it by hand")
    ep_start, n = int(end["ep_start"]), int(end["journal_rows"])
    if "control_steps_total" in fin and int(fin["control_steps_total"]) != n:
        raise SystemExit(f"final.json control_steps_total {fin['control_steps_total']} is not the held end's {n}")
    sus = [e for e in ev[:at[-1]] if e.get("ev") == "infra_suspect"]
    shas = {}
    for e in ev:                              # checkpoints of this episode (start or reset, calls, resume points, end)
        if "state_sha" in e and "journal_rows" in e and int(e.get("ep_start", -1)) == ep_start \
                and ep_start <= int(e["journal_rows"]) <= n and int(e.get("resets", -1)) == idx:
            shas[int(e["journal_rows"]) - ep_start] = e["state_sha"]
    return {"reason": str(end["infra_suspect"]), "ep_start": ep_start, "journal_rows": n, "steps": n - ep_start,
            "logged_step": int(sus[-1]["control_steps"]) if sus and "control_steps" in sus[-1] else None,
            "resets": idx, "state_shas": shas}


def replay(data: Path, build) -> dict:
    """In the sim's own process: build the scene, run the held episode's journal rows, compare. Returns the result
    (verdict "agent", "infra" or "undetermined"; main() also requires the digest for "infra")."""
    import numpy as np

    ep = held_episode(events(data), final_of(data))
    out = {"reason_logged": ep["reason"], "ep_start": ep["ep_start"], "steps_logged": ep["steps"],
           "infra_step_logged": ep["logged_step"], "resets": ep["resets"]}
    checked = 0

    def res(verdict, why, clean=False, **kw):
        return {**out, "verdict": verdict, "why": why, "hashes_checked": checked, **kw,
                "infra_conditions": {"hashes_checked": checked >= 1, "held_step_clean": clean, "digest_match": None}}

    if ep["steps"] < 1:
        return res("undetermined", "the held episode has no journal row")
    sim = build()
    dim = int(sim.raw_dim)
    rows = np.fromfile(data / "trajectory_live.f64", dtype=np.float64)
    if rows.size < ep["journal_rows"] * dim:
        return res("undetermined", "the journal is shorter than the log")
    rows = rows[: ep["journal_rows"] * dim].reshape(-1, dim)[ep["ep_start"]:]
    start = getattr(sim, "start_sha", None)
    if start is not None and sim.state_sha() != start:
        return res("undetermined", "the rebuilt scene does not start at the frozen instance")
    t0 = time.time()
    if 0 in ep["state_shas"]:                 # the episode's own start (the start's or a reset's checkpoint)
        if sim.state_sha() != ep["state_shas"][0]:
            return res("undetermined", "the scene differs from the logged episode start")
        out["start_hash_checked"] = True
    for k, row in enumerate(rows, start=1):
        try:
            done, success, info = sim.step(row)
        except Exception as exc:  # noqa: BLE001 -- the live service would have ended "error" (the agent's call's 0)
            return res("undetermined", f"step {k} raised {exc!r}"[:300], replay_step=k)
        info = info or {}
        sha = ep["state_shas"].get(k)
        if sha is not None and k < ep["steps"]:     # the end's own hash is of the broken state: not compared
            try:
                ok = sim.state_sha() == sha
            except Exception:  # noqa: BLE001
                ok = False
            if not ok:
                return res("undetermined", f"state hash differs from the log at step {k}", replay_step=k)
            checked += 1
        if done and info.get("infra"):
            same = k == ep["steps"]
            return res("agent" if same else "undetermined",
                       "the breakdown reproduced at the same control step" if same
                       else f"a breakdown at step {k}, logged at step {ep['steps']}",
                       replay_step=k, reason_replay=str(info["infra"])[:300], replay_s=round(time.time() - t0, 1))
        if done:                              # an ordinary end (a failure rule, the step cap): not the logged breakdown
            why = json.dumps({kk: str(v)[:100] for kk, v in info.items()})[:200]
            return res("undetermined", f"the replayed episode ended at step {k} without a breakdown (success="
                       f"{bool(success)}, info {why}); the logged one broke down at step {ep['steps']}",
                       replay_step=k, replay_s=round(time.time() - t0, 1))
    # every row replayed, the held step (the last) included, with done false
    if checked < 1:
        return res("undetermined", "no logged state hash inside the episode matched the replay (none to check)",
                   clean=True, replay_step=len(rows), replay_s=round(time.time() - t0, 1))
    return res("infra", "every row replayed without a breakdown, the held step included", clean=True,
               replay_step=len(rows), replay_s=round(time.time() - t0, 1))


def inner(data: str) -> int:
    """--inner: run inside the task's sim image (/srv holds the adapter's server.py with build())."""
    sys.path.insert(0, "/srv")
    os.environ["RCB_DATA"] = os.environ.get("RCB_REPLAY_DATA", "/tmp/held-replay")   # never the trial's
    os.makedirs(os.environ["RCB_DATA"], exist_ok=True)
    import server  # noqa: E402 -- the task's adapter
    res = replay(Path(data), server.build)
    print(MARK + json.dumps(res), flush=True)
    return 0


def sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else ""


def data_dir(trial: Path) -> Path:
    for d in (trial / "artifacts" / "data", trial):
        if (d / "episode.jsonl").is_file() and (d / "trajectory_live.f64").is_file():
            return d
    raise SystemExit(f"{trial}: no episode.jsonl + trajectory_live.f64 (in artifacts/data/ or the directory itself)")


def trial_root(trial: Path, data: Path) -> Path:
    """The Harbor trial directory (lock.json), also when the data directory itself was given."""
    if data == trial and data.name == "data" and data.parent.name == "artifacts":
        return data.parents[1]
    return trial


def _sha(s) -> str:
    return str(s or "").strip().removeprefix("sha256:")


def digest_check(task: Path, root: Path) -> dict:
    """The trial's digest (lock.json `task.digest`, Harbor's) against the task dir's DIGEST; a trial of the runner's
    own copy of the task (<jobs>/<job>.copies.json: copy = the trial's, source = DIGEST) matches too (as
    write_task_results.py counts it). match None: either is unknown."""
    try:
        trial_dg = _sha(((json.loads((root / "lock.json").read_text()).get("task") or {}).get("digest")))
    except (OSError, ValueError, AttributeError):
        trial_dg = ""
    task_dg = _sha((task / "DIGEST").read_text()) if (task / "DIGEST").is_file() else ""
    match = (trial_dg == task_dg) if trial_dg and task_dg else None
    via = None
    if match is False:
        try:
            cp = json.loads((root.parent.parent / f"{root.parent.name}.copies.json").read_text()).get(task.name) or {}
        except (OSError, ValueError, AttributeError):
            cp = {}
        if _sha(cp.get("copy")) == trial_dg and _sha(cp.get("source")) == task_dg:
            match, via = True, "runner copy"
    return {"trial_digest": "sha256:" + trial_dg if trial_dg else "", "task_digest": "sha256:" + task_dg if task_dg
            else "", "digest_match": match, **({"digest_via": via} if via else {})}


def run_in_image(task: Path, data: Path, timeout: float, keep: bool) -> dict:
    """`docker compose run` of the task's sim service with --inner; the compose project always comes down."""
    compose = task / "environment" / "docker-compose.yaml"
    proj = "held-replay-" + uuid.uuid4().hex[:8]
    # the agent's service `main` is Harbor's (its image comes from Harbor's own compose file): a placeholder, never run
    tmp = Path(tempfile.mkdtemp(prefix="held-replay-"))
    stub = tmp / "main.yaml"
    files = ["-f", str(compose), "-f", str(stub)]
    try:
        stub.write_text("services:\n  main:\n    image: held-replay-placeholder\n")
        cmd = ["docker", "compose", "-p", proj, *files, "run", "--rm", "--no-deps", "-T",
               "-v", f"{data}:/held:ro", "-v", f"{Path(__file__).resolve()}:/opt/replay_held.py:ro",
               "sim", "python", "/opt/replay_held.py", "--inner", "/held"]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            tail = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            return {"verdict": "undetermined", "why": f"the replay did not finish within --timeout {timeout:g} s",
                    "stderr_tail": tail[-2000:]}
        line = next((ln for ln in p.stdout.splitlines() if ln.startswith(MARK)), None)
        if line is None:
            return {"verdict": "undetermined", "why": f"the replay did not finish (exit {p.returncode})",
                    "stderr_tail": p.stderr[-2000:]}
        return json.loads(line[len(MARK):])
    finally:
        if not keep:
            take_down(proj, files)
        shutil.rmtree(tmp, ignore_errors=True)


def take_down(proj: str, files: list) -> None:
    """The compose project gone: its containers (a timed-out `compose run` leaves its one-off container running, and
    `down` alone then cannot drop the volumes it holds), then `down -v --rmi local`, then any volume still labelled
    with the project."""
    label = ["--filter", f"label=com.docker.compose.project={proj}"]

    def ids(*what) -> list:
        r = subprocess.run(["docker", *what, "-q", *label], capture_output=True, text=True, timeout=120)
        return r.stdout.split()

    try:
        cs = ids("ps", "-a")
        if cs:
            subprocess.run(["docker", "rm", "-f", "-v", *cs], capture_output=True, timeout=300)
        subprocess.run(["docker", "compose", "-p", proj, *files, "down", "-v", "--remove-orphans", "--rmi", "local"],
                       capture_output=True, timeout=600)
        vs = ids("volume", "ls")
        if vs:
            subprocess.run(["docker", "volume", "rm", *vs], capture_output=True, timeout=120)
        left = ids("ps", "-a") + ids("volume", "ls")
        if left:
            print(f"warning: compose project {proj} left {' '.join(left)}; remove them by hand", file=sys.stderr)
    except (subprocess.TimeoutExpired, OSError) as exc:
        print(f"warning: taking compose project {proj} down did not finish ({exc!r}); take it down by hand",
              file=sys.stderr)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("task", nargs="?")
    ap.add_argument("trial", nargs="?")
    ap.add_argument("--out")
    ap.add_argument("--timeout", type=float, default=TIMEOUT_S,
                    help=f"seconds for the whole replay, image build included (default {TIMEOUT_S}); past it: "
                         "undetermined")
    ap.add_argument("--inner", metavar="DATA", help=argparse.SUPPRESS)
    ap.add_argument("--keep", action="store_true", help="keep the compose project (its volumes and built image)")
    a = ap.parse_args(argv)
    if a.inner:
        return inner(a.inner)
    if not (a.task and a.trial):
        ap.error("give a task dir and a trial dir")
    task, trial = Path(a.task).resolve(), Path(a.trial).resolve()
    data = data_dir(trial)
    root = trial_root(trial, data)
    fin = final_of(data)
    try:                                      # refused before anything runs: not held, or no held graded episode
        held_episode(events(data), fin)
    except SystemExit as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    dg = digest_check(task, root)
    t0 = time.time()
    res = run_in_image(task, data, a.timeout, a.keep)
    cond = {"hashes_checked": False, "held_step_clean": False, **(res.get("infra_conditions") or {}),
            "digest_match": dg["digest_match"]}
    res["infra_conditions"] = cond
    if res["verdict"] == "infra" and not all(cond.values()):
        res.update(verdict="undetermined", why_replay=res.get("why"),
                   why="the replay ran clean, but the trial's digest is not the task dir's DIGEST" if
                   dg["digest_match"] is False else "the replay ran clean, but the trial's digest is unknown")
    res.update(task=task.name, **dg, trial=str(trial), journal_sha256=sha_file(data / "trajectory_live.f64"),
               infra_suspect=fin.get("infra_suspect"), wall_s=round(time.time() - t0, 1),
               replayed_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    out = Path(a.out) if a.out else root / RESULT
    out.write_text(json.dumps(res, indent=1) + "\n")
    print(f"{res['verdict']}: {res.get('why', '')} -> {out}")
    return 0 if res["verdict"] in ("agent", "infra") else 3


if __name__ == "__main__":
    sys.exit(main())
