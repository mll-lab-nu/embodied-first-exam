#!/usr/bin/env python3
"""A `-realtime-sim` task from its `-realtime` twin (docs/protocol/tasks.md#modes, docs/protocol/eai-standard.md
"Realtime with sim access"): the same live episode, and before it the practice copy of the scene.

    python3 scripts/realtime_sim_twin.py [--perturbs position,heading,mass,friction] [--reset-tolerance F]
                                         tasks/<benchmark>/<base>-realtime [...]
                                                         # writes <base>-realtime-sim beside it; --perturbs: what the
                                                         # adapter's perturb() changes in that scene (default: all four);
                                                         # --reset-tolerance: the share of a camera's depth pixels the
                                                         # probe lets differ (> 1 mm) after a practice reset (default 0)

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
- solution/: the oracle first checks the practice copy (solution/practice_probe.py: a short hold, a reset back to the
  same practice start, and the practice start against the live start where positions or headings differ), then runs
  the realtime oracle unchanged.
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
# check-realtime.py checks only its heading. Its first sentence names what the adapter's perturb() changes (--perturbs:
# the categories perturbation.json records), and nothing else.
PERTURBS = ("position", "heading", "mass", "friction")   # the default (--perturbs absent)
CATEGORIES = PERTURBS + ("brush",)                        # every category --perturbs may name
# category -> its words where it stands alone in the section (position/heading/mass/friction are worded together below)
WORDS = {"brush": "the brush marks a little differently (the width, drag and trail of its marks within 10 %)"}


def practice_section(perturbs) -> str:
    pose = [w for w, k in (("start position (by a few millimetres)", "position"),
                           ("start heading (by up to a few degrees)", "heading")) if k in perturbs]
    dyn = "mass" in perturbs and "friction" in perturbs
    if pose:
        what = ("each object's " + " and its ".join(pose) if not dyn else
                "each object's " + ", its ".join(pose) + " and its mass and friction (within 10 %)")
        what += " differ slightly from the live scene"
        if "position" not in perturbs:
            what += " (its start position is the live scene's)"
    elif dyn:
        what = ("the mass and friction of its moving parts (within 10 %) differ slightly from the live scene; every "
                "start position is the live scene's")
    else:
        what = ""
    alone = [WORDS[k] for k in CATEGORIES if k in WORDS and k in perturbs]
    what = ", and ".join([w for w in [what] if w] + alone)
    if not what:
        raise SystemExit(f"--perturbs {','.join(perturbs)}: nothing the practice section can name")
    first = f"Before the live episode you get a practice simulator: a copy of this scene in which {what}."
    rest = ("It is pausable: time passes only inside `submit` and `hold`, which answer when their rows have run, and "
            "`reset` starts a new practice episode as often as you like. It never shows whether you succeeded and is "
            "never graded. Reach it with `from practice_client import Robot` (`/opt/tools/practice_client.py`: the "
            "standard client's calls, on the practice copy only) or with the MCP server `efe-practice`. It closes for "
            "good when the live episode's clock first starts (your first live `submit`); every practice call then fails "
            "with `practice_closed`. Practising counts against your time limit.")
    words, lines, cur = (first + " " + rest).split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > 120:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}" if cur else w
    return "### Practice simulator\n" + "\n".join(lines + [cur]) + "\n\n"


def probe(perturbs, reset_tol: float = 0.0) -> str:
    """The probe; reset_tol > 0 (--reset-tolerance): a reset may leave that share of a camera's depth pixels more than
    1 mm off (edge pixels of objects a reset puts back within a fraction of a millimetre, not bit for bit: a simulator
    whose resets are not bit-identical); 0, the default, leaves the probe as it is (no pixel may differ)."""
    s = PROBE.replace("PERTURBS = None", f"PERTURBS = {sorted(perturbs)!r}")
    if reset_tol:
        if not 0 < reset_tol < 0.01:
            raise SystemExit(f"--reset-tolerance {reset_tol}: a share of a camera's pixels, above 0 and under 0.01")
        s = sub1(s, "(depth of every camera), and the practice start\n",
                 "(depth of every camera,\nbut for at most RESET_TOL of each camera's pixels: resets here are not bit-identical), "
                 "and the practice start\n", "probe")
        s = sub1(s, "\n\n\ndef views(r)", f"\nRESET_TOL = {reset_tol!r}   # the share of a camera's depth pixels a reset may leave "
                 f"> 1 mm off (scripts/realtime_sim_twin.py --reset-tolerance)\n\n\ndef views(r)", "probe")
        s = sub1(s, 'if {"position", "heading"} & set(PERTURBS) and not any(diff.values()):',
                 'if {"position", "heading"} & set(PERTURBS) and not any(\n'
                 '        n > (int(RESET_TOL * live[k].size) if isinstance(live[k], np.ndarray) else 0) for k, n in diff.items()):',
                 "probe")   # a perturbed start must differ by more than a reset may
        s = sub1(s, "if not first or any(same.values()):",
                 "if not first or any(n > (int(RESET_TOL * first[k].size) if isinstance(first[k], np.ndarray) else 0)\n"
                 "                    for k, n in same.items()):", "probe")
    return s


PROBE = '''"""Oracle, with sim access: checks the practice copy first, then the realtime oracle runs the live episode unchanged
(its first submit closes the practice copy). The check, all before the live clock starts: the practice copy's start,
a one-second hold, a reset that brings back the same practice start (depth of every camera), and the practice start
against the live start: where the instruction says positions or headings differ, some depth pixel must differ. Before
that, what the practice copy's perturb() changed (its spec()'s practice.perturbs) must be what the instruction says."""
import sys

import numpy as np
from practice_client import Robot
from rcb_client import Robot as Live

PERTURBS = None   # what the instruction says differs in the practice copy (scripts/realtime_sim_twin.py --perturbs)


def views(r) -> dict:
    o = r.get_obs(include_depth=True)
    if o.depth:
        return {f"depth/{k}": np.nan_to_num(np.asarray(v, dtype=np.float64)) for k, v in o.depth.items()}
    return {f"frame/{k}": bytes(v) for k, v in (o.last or o.frames).items()}


def off(a, b) -> int:
    """Pixels more than 1 mm apart (depth), or 1 if two encoded frames differ at all."""
    if isinstance(a, bytes) or isinstance(b, bytes):
        return int(a != b)
    if a.shape != b.shape:
        return int(a.size)
    return int(np.count_nonzero(np.abs(a - b) > 1e-3))


p = Robot()
spec = p.spec()
told = sorted((spec.get("practice") or {}).get("perturbs") or [])
print("practice copy: perturb() changed", told, "; the instruction says", sorted(PERTURBS), flush=True)
if told != sorted(PERTURBS):
    sys.exit("practice probe: the practice copy's perturbation is not what the instruction says")
first = views(p)
res = p.hold(1.0, cameras=[], video="none")
print("practice:", spec["protocol"], "control_steps", res.meta["control_steps"], flush=True)
p.reset()
again = views(p)
same = {k: off(first[k], again.get(k, b"")) for k in first}
print("practice reset: the same practice start (pixels off):", same, flush=True)
if not first or any(same.values()):
    sys.exit("practice probe: a reset does not bring back the same practice start")
live = views(Live())
diff = {k: off(again[k], live[k]) for k in again if k in live}
print("practice start against the live start (pixels off):", diff, "perturbs", PERTURBS, flush=True)
if not diff:
    sys.exit("practice probe: no camera of the live start to compare")
if {"position", "heading"} & set(PERTURBS) and not any(diff.values()):
    sys.exit("practice probe: the practice start does not differ from the live start")
print("practice probe ok", flush=True)
'''
ARTIFACTS_LAT = '  { source = "/data/latency.jsonl", service = "sim" },\n'
ARTIFACTS_PRACTICE = '  { source = "/data/practice/", service = "sim" },\n'


# A benchmark whose realtime-sim sim service runs its adapter under a thin practice wrapper (shipped in a files image
# of its own, so the benchmark's other task dirs keep their files): the wrapper becomes /srv/server.py and imports the
# shared adapter as /srv/<module>.py.
PRACTICE_ADAPTER = {"pandadyn": ("pandadyn-files", "pandadyn-realtime-files", "pandadyn_server")}


def pinned(name: str) -> str:
    import json
    return json.loads((ROOT / "images" / name / "FILES.json").read_text())["image"]


def practice_adapter(s: str, bench: str, what: str) -> str:
    files, wrapper, module = PRACTICE_ADAPTER[bench]
    img = pinned(files)
    m = re.search(rf"(?m)^COPY --from={re.escape(img)} \\\n((?:     \S+ \\\n)+)     /srv/\n", s)
    if not m or "     /sim/server.py \\\n" not in m.group(1):
        raise SystemExit(f"{what}: no COPY of /sim/server.py from {img}")
    rest = m.group(1).replace("     /sim/server.py \\\n", "")
    block = (f"COPY --from={img} \\\n{rest}     /srv/\n" if rest else "")
    block += (f"# the shared adapter as /srv/{module}.py, under its practice wrapper (/srv/server.py, {wrapper})\n"
              f"COPY --from={img} /sim/server.py /srv/{module}.py\n"
              f"COPY --from={pinned(wrapper)} /sim/server.py /srv/server.py\n")
    return s[:m.start()] + block + s[m.end():]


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


def make(rt: Path, perturbs=PERTURBS, reset_tol: float = 0.0) -> Path:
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
    if rt.parent.name in PRACTICE_ADAPTER:
        s = practice_adapter(s, rt.parent.name, str(p))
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
        s = sub1(s, "\n### Client\n", "\n" + practice_section(perturbs) + "### Client\n", str(p))
    p.write_text(s)
    # the oracle: the practice copy first
    (out / "solution/practice_probe.py").write_text(probe(perturbs, reset_tol))
    p = out / "solution/solve.sh"
    s = p.read_text()
    s, n = re.subn(r"(?m)^(python /solution/oracle_\w+\.py)$", r"python /solution/practice_probe.py\n\1", s, count=1)
    if not n:   # the probe goes before the oracle's first line; without one it would never run
        raise SystemExit(f"{p}: no `python /solution/oracle_<name>.py` line to run the practice probe before")
    s = re.sub(r"\A(#![^\n]*\n)", r"\1# With sim access: solution/practice_probe.py checks the practice copy first; then the realtime oracle.\n",
               s, count=1)
    p.write_text(s)
    return out


if __name__ == "__main__":
    args, perturbs, reset_tol = sys.argv[1:], PERTURBS, 0.0
    while args[:1] in (["--perturbs"], ["--reset-tolerance"]):
        if args[0] == "--perturbs":
            perturbs = tuple(args[1].split(","))
            if set(perturbs) - set(CATEGORIES):
                raise SystemExit(f"--perturbs: one of {', '.join(CATEGORIES)}")
        else:
            reset_tol = float(args[1])
        args = args[2:]
    for a in args:
        print(make(Path(a).resolve(), perturbs, reset_tol))
