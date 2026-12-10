#!/usr/bin/env python3
"""A `-realtime-sim` task from its `-realtime` twin (docs/protocol/tasks.md#modes, docs/protocol/eai-standard.md
"Realtime with sim access"): the same live episode, and before it the practice copy of the scene.

    python3 scripts/realtime_sim_twin.py tasks/<benchmark>/<base>-realtime [...]   # writes <base>-realtime-sim beside it

What it changes in the copy (everything else is the realtime task's, and `normalize` then writes the generated parts:
the MCP manifest and its efe-practice server, Limits, README, caps, DIGEST):
- task.toml: the name, the description's mode words, the keyword, and the practice copy's record as artifacts;
- environment/docker-compose.yaml: the sim service starts the practice copy before the live service
  (`python /srv/rcb_practice.py --then python /srv/rcb_realtime.py`);
- environment/sim/Dockerfile: rcb_practice.py from standard-files, beside rcb_realtime.py;
- environment/Dockerfile: the practice client (/opt/tools/practice_client.py over the standard client at
  /opt/tools/practice/rcb_client.py);
- instruction.md: the title's mode, the mode line (task_conventions.V2_MODE_LINE "realtime-sim") and a `### Practice
  simulator` section before `### Client`;
- solution/: the oracle first checks the practice copy (solution/practice_probe.py: spec, a short submit, a reset), then
  runs the realtime oracle unchanged.
The benchmark's adapter must declare `perturb` (docs/protocol/eai-standard.md) and its readme.toml a
`[modes."realtime-sim"]` text. Also adds the latency record (/data/latency.jsonl) to the realtime task's artifacts.
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import task_conventions as tc  # noqa: E402

# The instruction's practice section: what it must say is in docs/protocol/tasks.md (Modes, the realtime-sim bullet);
# check-realtime.py checks only its heading. A benchmark whose practice copy perturbs other quantities words the first
# sentence for them.
PRACTICE_SECTION = """### Practice simulator
Before the live episode you get a practice simulator: a copy of this scene in which each object's start position (by a
few millimetres), its start heading (by a few degrees) and its mass and friction (within 10 %) differ slightly from
the live scene. It is pausable: time passes only inside `submit` and `hold`, which answer when their rows have run, and
`reset` starts a new practice episode as often as you like. It never shows whether you succeeded and is never graded.
Reach it with `from practice_client import Robot` (`/opt/tools/practice_client.py`: the standard client's calls, on
the practice copy only) or with the MCP server `efe-practice`. It closes for good when the live episode's clock first
starts (your first live `submit`); every practice call then fails with `practice_closed`. Practising counts against
your time limit.

"""
PROBE = '''"""Oracle, with sim access: checks the practice copy first (spec, a one-second hold, a reset), then the realtime
oracle runs the live episode unchanged (its first submit closes the practice copy)."""
import numpy as np
from practice_client import Robot

p = Robot()
spec = p.spec()
res = p.hold(1.0, cameras=[], video="none")
print("practice:", spec["protocol"], "control_steps", res.meta["control_steps"], flush=True)
p.reset()
print("practice reset ok", flush=True)
'''
ARTIFACTS_LAT = '  { source = "/data/latency.jsonl", service = "sim" },\n'
ARTIFACTS_PRACTICE = '  { source = "/data/practice/", service = "sim" },\n'


def sub1(s: str, old: str, new: str, what: str) -> str:
    if s.count(old) != 1:
        raise SystemExit(f"{what}: expected one `{old[:60]}`, found {s.count(old)}")
    return s.replace(old, new)


def add_latency(task: Path) -> None:
    """The realtime task's latency record (docs/protocol/eai-standard.md#realtime "Latency") as an artifact."""
    p = task / "task.toml"
    s = p.read_text()
    if "/data/latency.jsonl" not in s:
        s = sub1(s, '  { source = "/data/submitted.f64", service = "sim" },\n',
                 '  { source = "/data/submitted.f64", service = "sim" },\n' + ARTIFACTS_LAT, f"{p}")
        p.write_text(s)


def make(rt: Path) -> Path:
    if not rt.name.endswith("-realtime"):
        raise SystemExit(f"{rt}: not a -realtime task")
    add_latency(rt)
    out = rt.with_name(rt.name + "-sim")
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(rt, out)
    # task.toml
    p = out / "task.toml"
    s = p.read_text()
    s = sub1(s, f'name = "embodied-first-exam/{rt.name}"', f'name = "embodied-first-exam/{out.name}"', str(p))
    s = re.sub(r'description = "REALTIME MODE \(', 'description = "REALTIME MODE WITH SIM ACCESS (a perturbed, '
               'pausable practice simulator of the same scene first, closed when the live clock starts; then ', s, count=1)
    s = s.replace('"realtime-mode"', '"realtime-sim-mode"')
    s = sub1(s, ARTIFACTS_LAT, ARTIFACTS_LAT + ARTIFACTS_PRACTICE, str(p))
    p.write_text(s)
    # compose: the practice copy, then the live service
    p = out / "environment/docker-compose.yaml"
    s = p.read_text()
    s = sub1(s, "command: python /srv/rcb_realtime.py",
             "command: python /srv/rcb_practice.py --then python /srv/rcb_realtime.py   # the practice copy on :8001 "
             "until the live clock starts (docs/protocol/eai-standard.md \"Realtime with sim access\")", str(p))
    p.write_text(s)
    # the sim sidecar: rcb_practice.py beside rcb_realtime.py
    p = out / "environment/sim/Dockerfile"
    s = p.read_text()
    s = sub1(s, "     /realtime/rcb_realtime.py \\\n", "     /realtime/rcb_realtime.py \\\n     /practice/rcb_practice.py \\\n",
             str(p))
    p.write_text(s)
    # the agent: the practice client
    p = out / "environment/Dockerfile"
    s = p.read_text()
    m = re.search(r"(?m)^COPY --from=(\S*standard-files-\S+) /rcb1\.py /realtime/rcb_client\.py /opt/tools/\n", s)
    if not m:
        raise SystemExit(f"{p}: no realtime client COPY line")
    sf = m.group(1)
    s = s[:m.end()] + (f"# the practice simulator's client (docs/protocol/eai-standard.md \"Realtime with sim access\")\n"
                       f"COPY --from={sf} /practice/practice_client.py /opt/tools/\n"
                       f"COPY --from={sf} /sidecar/rcb_client.py /opt/tools/practice/\n") + s[m.end():]
    p.write_text(s)
    # instruction.md
    p = out / "instruction.md"
    s = p.read_text()
    s = re.sub(r"(?m)^(# .*)\(realtime\)$", r"\1(realtime-sim)", s, count=1)
    for pick in (tc.V2_MODE_LINE, tc.V2_MODE_LINE_RESETS):
        for k in ("realtime+mcp", "realtime"):
            old, new = pick[k], pick[k.replace("realtime", "realtime-sim")]
            s = tc._sub_prose(s, re.compile(r"\s+".join(re.escape(w) for w in old.split()) + r"(?!\S)"), new)
    if "### Practice simulator" not in s:
        s = sub1(s, "\n### Client\n", "\n" + PRACTICE_SECTION + "### Client\n", str(p))
    p.write_text(s)
    # the oracle: the practice copy first
    (out / "solution/practice_probe.py").write_text(PROBE)
    p = out / "solution/solve.sh"
    s = p.read_text()
    s = re.sub(r"(?m)^(python /solution/oracle_\w+\.py)$", r"python /solution/practice_probe.py\n\1", s, count=1)
    s = re.sub(r"\A(#![^\n]*\n)", r"\1# With sim access: solution/practice_probe.py checks the practice copy first; then the realtime oracle.\n",
               s, count=1)
    p.write_text(s)
    return out


if __name__ == "__main__":
    for a in sys.argv[1:]:
        print(make(Path(a).resolve()))
