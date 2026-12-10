#!/usr/bin/env python3
"""Offline review of a trial held for review (docs/protocol/eai-standard.md, "Service errors").

A standard or realtime trial whose adapter reported a simulator breakdown ({"infra": reason} from step()) after the
agent's first command of the episode ends as the agent's 0 with final.json `infra_suspect` + `held_for_review` (and
reward.json `held_for_review` = 1). This script decides it: it replays the held episode's executed control steps (the
journal, trajectory_live.f64, from that episode's first row up to the step that broke down) in a fresh simulator of the
same task, built from the frozen instance exactly as a crash resume rebuilds it (rcb_service.Service._resume), and
checks the episode's logged state hashes on the way.

  verdict "agent"         the breakdown reproduced at the same control step: the agent's commands caused it, the 0
                          stands;
  verdict "infra"         the replay ran every row of the episode with no breakdown and every logged state hash
                          matched: the breakdown was the simulator's or the machine's, the trial is infrastructure
                          (infra_error = 1, rerun it);
  verdict "undetermined"  the replay left the logged trajectory (a state hash differs, the scene did not start at the
                          frozen instance, the episode ended otherwise or the breakdown came at another step): a person
                          decides.

The result goes next to the trial: <trial>/held_replay.json (with --out, there instead). Nothing in the trial is
changed; the analysis reads held_replay.json (verdict "infra": count the trial as infra_error = 1).

    python3 scripts/replay_held.py <task dir> <trial dir> [--out PATH] [--keep]

<trial dir> is a Harbor trial directory (its artifacts/data/ holds what the sim sidecar wrote: final.json,
episode.jsonl, trajectory_live.f64) or that data directory itself. The replay runs in the task's own sim image: `docker
compose run` of the task's `sim` service (its entrypoint, environment and GPU reservation; build it first or let compose
build it), with the data mounted read-only at /held and this script at /opt/replay_held.py, run with --inner. Use the
task directory at the DIGEST the trial ran (git checkout of that commit): another image may replay differently.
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


def held_episode(ev: list[dict]) -> dict:
    """The held episode: the last end event that carries infra_suspect, its first journal row (ep_start), its rows
    (journal_rows), and the state hashes logged inside it."""
    ends = [e for e in ev if e.get("ev") == "end" and e.get("infra_suspect")]
    if not ends:
        raise SystemExit("no end with infra_suspect in episode.jsonl: this trial is not held for review")
    end = ends[-1]
    for k in ("ep_start", "journal_rows"):
        if k not in end:
            raise SystemExit(f"the held end has no {k} (written before 0.10.1): replay it by hand")
    ep_start, n = int(end["ep_start"]), int(end["journal_rows"])
    sus = [e for e in ev if e.get("ev") == "infra_suspect"]
    shas = {}
    for e in ev:                              # checkpoints of this episode (resume points, the end itself)
        if "state_sha" in e and "journal_rows" in e and int(e.get("ep_start", -1)) == ep_start \
                and ep_start <= int(e["journal_rows"]) <= n and int(e.get("resets", -1)) == int(end.get("resets", -2)):
            shas[int(e["journal_rows"]) - ep_start] = e["state_sha"]
    return {"reason": str(end["infra_suspect"]), "ep_start": ep_start, "journal_rows": n, "steps": n - ep_start,
            "logged_step": int(sus[-1]["control_steps"]) if sus and "control_steps" in sus[-1] else None,
            "resets": end.get("resets"), "state_shas": shas}


def replay(data: Path, build) -> dict:
    """In the sim's own process: build the scene, run the held episode's journal rows, compare. Returns the result."""
    import numpy as np

    ev = events(data)
    ep = held_episode(ev)
    out = {"reason_logged": ep["reason"], "ep_start": ep["ep_start"], "steps_logged": ep["steps"],
           "infra_step_logged": ep["logged_step"], "resets": ep["resets"]}
    sim = build()
    dim = int(sim.raw_dim)
    rows = np.fromfile(data / "trajectory_live.f64", dtype=np.float64)
    if rows.size < ep["journal_rows"] * dim:
        return {**out, "verdict": "undetermined", "why": "the journal is shorter than the log"}
    rows = rows[: ep["journal_rows"] * dim].reshape(-1, dim)[ep["ep_start"]:]
    start = getattr(sim, "start_sha", None)
    if start is not None and sim.state_sha() != start:
        return {**out, "verdict": "undetermined", "why": "the rebuilt scene does not start at the frozen instance"}
    checked, t0 = 0, time.time()
    if 0 in ep["state_shas"]:                 # the episode's own start (a reset's checkpoint)
        if sim.state_sha() != ep["state_shas"][0]:
            return {**out, "verdict": "undetermined", "why": "the scene differs from the logged episode start"}
        checked += 1
    for k, row in enumerate(rows, start=1):
        try:
            done, success, info = sim.step(row)
        except Exception as exc:  # noqa: BLE001 -- the live service would have ended "error" (the agent's call's 0)
            return {**out, "verdict": "undetermined", "why": f"step {k} raised {exc!r}"[:300], "replay_step": k}
        info = info or {}
        sha = ep["state_shas"].get(k)
        if sha is not None and k < ep["steps"]:     # the end's own hash is of the broken state: not compared
            try:
                ok = sim.state_sha() == sha
            except Exception:  # noqa: BLE001
                ok = False
            if not ok:
                return {**out, "verdict": "undetermined", "why": f"state hash differs from the log at step {k}",
                        "replay_step": k, "hashes_checked": checked}
            checked += 1
        if done and info.get("infra"):
            same = k == ep["steps"]
            return {**out, "verdict": "agent" if same else "undetermined", "replay_step": k,
                    "reason_replay": str(info["infra"])[:300], "hashes_checked": checked,
                    "why": "the breakdown reproduced at the same control step" if same
                    else f"a breakdown at step {k}, logged at step {ep['steps']}",
                    "replay_s": round(time.time() - t0, 1)}
        if done and k < ep["steps"]:
            return {**out, "verdict": "undetermined", "replay_step": k, "hashes_checked": checked,
                    "why": f"the replayed episode ended at step {k} (success={bool(success)}), before the logged end"}
    return {**out, "verdict": "infra", "replay_step": len(rows), "hashes_checked": checked,
            "why": "every row replayed without a breakdown", "replay_s": round(time.time() - t0, 1)}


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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("task", nargs="?")
    ap.add_argument("trial", nargs="?")
    ap.add_argument("--out")
    ap.add_argument("--inner", metavar="DATA", help=argparse.SUPPRESS)
    ap.add_argument("--keep", action="store_true", help="keep the compose project (its volumes and built image)")
    a = ap.parse_args()
    if a.inner:
        return inner(a.inner)
    if not (a.task and a.trial):
        ap.error("give a task dir and a trial dir")
    task, trial = Path(a.task).resolve(), Path(a.trial).resolve()
    data = data_dir(trial)
    fin = json.loads((data / "final.json").read_text()) if (data / "final.json").is_file() else {}
    if not fin.get("held_for_review"):
        print("note: final.json has no held_for_review (replaying the last infra_suspect end anyway)", file=sys.stderr)
    compose = task / "environment" / "docker-compose.yaml"
    proj = "held-replay-" + uuid.uuid4().hex[:8]
    # the agent's service `main` is Harbor's (its image comes from Harbor's own compose file): a placeholder, never run
    stub = Path(tempfile.mkdtemp(prefix="held-replay-")) / "main.yaml"
    stub.write_text("services:\n  main:\n    image: held-replay-placeholder\n")
    files = ["-f", str(compose), "-f", str(stub)]
    cmd = ["docker", "compose", "-p", proj, *files, "run", "--rm", "--no-deps", "-T",
           "-v", f"{data}:/held:ro", "-v", f"{Path(__file__).resolve()}:/opt/replay_held.py:ro",
           "sim", "python", "/opt/replay_held.py", "--inner", "/held"]
    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True)
    if not a.keep:
        subprocess.run(["docker", "compose", "-p", proj, *files, "down", "-v", "--remove-orphans", "--rmi", "local"],
                       capture_output=True)
    shutil.rmtree(stub.parent, ignore_errors=True)
    line = next((ln for ln in p.stdout.splitlines() if ln.startswith(MARK)), None)
    if line is None:
        res = {"verdict": "undetermined", "why": f"the replay did not finish (exit {p.returncode})",
               "stderr_tail": p.stderr[-2000:]}
    else:
        res = json.loads(line[len(MARK):])
    res.update(task=task.name, task_digest=(task / "DIGEST").read_text().strip() if (task / "DIGEST").is_file() else "",
               trial=str(trial), journal_sha256=sha_file(data / "trajectory_live.f64"),
               infra_suspect=fin.get("infra_suspect"), wall_s=round(time.time() - t0, 1),
               replayed_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    out = Path(a.out) if a.out else trial / RESULT
    out.write_text(json.dumps(res, indent=1) + "\n")
    print(f"{res['verdict']}: {res.get('why', '')} -> {out}")
    return 0 if res["verdict"] in ("agent", "infra") else 3


if __name__ == "__main__":
    sys.exit(main())
