#!/usr/bin/env python3
"""Seeds (docs/protocol/tasks.md): ci_checks/check-seeds.py and scripts/task_seed.py on a real task pair given a second
allowed seed (in a temporary copy of the repository's task directories), and the sim image every seed of a standard task
shares. Standard library only."""
import fnmatch
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAIR = "embodied-olympics-fun-sprint-i00"
PINNED = "metaworldplus-basketball-i00"         # a pair whose sidecar compose pins the instance's hashes, with a solution
CHECK = [sys.executable, str(ROOT / "ci_checks/check-seeds.py")]
SEED = [sys.executable, str(ROOT / "scripts/task_seed.py")]
sys.path.insert(0, str(ROOT / "scripts"))
import task_conventions as tc  # noqa: E402  (task_dir: the task tree)


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def with_seeds(toml: Path, allowed: str) -> None:
    """`[metadata.seeds] allowed = <allowed>` (the table appended when the task has none; its other keys kept)."""
    s = toml.read_text()
    if re.search(r"(?m)^\[metadata\.seeds\]$", s):
        s = re.sub(r"(?m)^allowed = .*$", f"allowed = {allowed}", s, count=1)
    else:
        s = s.rstrip("\n") + f"\n\n[metadata.seeds]\nallowed = {allowed}\n"
    toml.write_text(s)


def with_build(toml: Path, build: str | None) -> None:
    s = re.sub(r'(?m)^build = ".*"\n', "", toml.read_text())
    if build:
        s = re.sub(r"(?m)^(allowed = .*)$", rf'\1\nbuild = "{build}"', s, count=1)
    toml.write_text(s)


def image_inputs(task: Path) -> dict[str, bytes]:
    """What a build of environment/sim takes from the task: its Dockerfile and the build context's files that
    .dockerignore does not leave out (COPY . /srv/; the Dockerfile's other sources are pinned images). Read here without
    the repository's helpers: the plain patterns tasks use, the last one that matches a path or a parent deciding."""
    sim = task / "environment" / "sim"
    ign = sim / ".dockerignore"
    pats = [ln.strip() for ln in (ign.read_text().splitlines() if ign.is_file() else [])
            if ln.strip() and not ln.lstrip().startswith("#")]
    out = {"<Dockerfile>": (sim / "Dockerfile").read_bytes()}
    for f in sorted(p for p in sim.rglob("*") if p.is_file()):
        rel, left_out = f.relative_to(sim).as_posix(), False
        for pat in pats:
            neg, pat = pat.startswith("!"), pat.lstrip("!").strip("/")
            parts = rel.split("/")
            if any(fnmatch.fnmatchcase("/".join(parts[:i]), pat) for i in range(1, len(parts) + 1)):
                left_out = not neg
        if not left_out:
            out[rel] = f.read_bytes()
    return out


def shared_sim() -> None:
    """One sim image per task (docs/protocol/tasks.md#seeds): the per-seed files of environment/sim/ are left out of
    the sim build and mounted read-only at /srv/<file>, so the copies of every seed build from the same inputs.
    check-seeds.py fails a per-seed file that is built, one that is not mounted, and a seed that changes another file of
    environment/sim/; normalize writes the layout."""
    with tempfile.TemporaryDirectory() as td:
        tasks = Path(td) / "tasks"
        tasks.mkdir()
        priv, std = tasks / f"{PINNED}-privileged", tasks / f"{PINNED}-standard"
        for t in (priv, std):                          # the pair with its committed seeds
            shutil.copytree(tc.task_dir(t.name), t, symlinks=True)
        seeds = sorted(int(d.name) for d in (priv / "tests" / "seeds").iterdir())
        assert seeds, "the pair has committed seeds"
        rc, out = run(CHECK + [str(priv), str(std)])
        assert rc == 0, out
        compose_p, ign_p = std / "environment" / "docker-compose.yaml", std / "environment" / "sim" / ".dockerignore"
        compose, ign = compose_p.read_text(), ign_p.read_text()
        mount = "./sim/instance.npz:/srv/instance.npz:ro"
        assert f"      - {mount}" in compose, "the sim service mounts the instance"
        assert "instance.npz" in ign.split(), "the instance is left out of the sim build"
        copies = {}
        for s in [0] + seeds:
            rc, out = run(SEED + ["materialize", str(std), "--seed", str(s), "--out", str(Path(td) / f"run{s}")])
            assert rc == 0, out
            copies[s] = Path(td) / f"run{s}" / std.name
        inputs = {s: image_inputs(m) for s, m in copies.items()}
        assert all(v == inputs[0] for v in inputs.values()), "every seed builds the same sim image"
        assert "instance.npz" not in inputs[0]
        npz = {(m / "environment" / "sim" / "instance.npz").read_bytes() for m in copies.values()}
        assert len(npz) == len(copies), "each copy mounts its own seed's instance"
        # the per-seed file built into the image, or not mounted
        ign_p.write_text(ign.replace("instance.npz\n", ""))
        rc, out = run(CHECK + [str(std)])
        assert rc != 0 and "built into the sim image" in out, out
        ign_p.write_text(ign)
        compose_p.write_text(compose.replace(f"      - {mount}", "      - rcb_x_trusted:/x"))
        rc, out = run(CHECK + [str(std)])
        assert rc != 0 and f"does not mount {mount}" in out, out
        compose_p.write_text(compose)
        # a seed that changes another file of environment/sim/: that seed would build its own image
        note = std / "environment" / "sim" / "scene.txt"
        note.write_text("the scene of seed zero\n")
        st = priv / "tests" / "seeds" / str(seeds[0]) / "seed.toml"
        good = st.read_text() if st.is_file() else ""
        st.write_text(good + '\n[[replace]]\nold = "the scene of seed zero"\nnew = "another scene"\n')
        rc, out = run(CHECK + [str(priv), str(std)])
        assert rc != 0 and "changes environment/sim/scene.txt, which is not a per-seed file" in out, out
        st.write_text(good) if good else st.unlink()
        note.unlink()
        # normalize writes the layout: the .dockerignore entry and the mount, once
        ign_p.write_text(ign.replace("instance.npz\n", ""))
        compose_p.write_text(compose.replace(next(ln for ln in compose.splitlines(keepends=True) if mount in ln), ""))
        for _ in range(2):
            rc, out = run([sys.executable, str(ROOT / "scripts/task_conventions.py"), str(std)])
            assert rc == 0, out
            assert ign_p.read_text() == ign and compose_p.read_text() == compose, "normalize restores the layout"
        rc, out = run(CHECK + [str(priv), str(std)])
        assert rc == 0, out


def pinned_pair() -> None:
    """A seed's other files: a per-instance file in every instance place, a file further down at its path (the seed's
    solution), and seed.toml's text replacements (the hashes compose pins, a sentence of the instruction)."""
    with tempfile.TemporaryDirectory() as td:
        tasks = Path(td) / "tasks"
        tasks.mkdir()
        priv, std = tasks / f"{PINNED}-privileged", tasks / f"{PINNED}-standard"
        for t in (priv, std):                          # the pair as if it had its default seed only
            shutil.copytree(tc.task_dir(t.name), t, symlinks=True)
            shutil.rmtree(t / "tests" / "seeds", ignore_errors=True)
            toml = t / "task.toml"
            toml.write_text(re.sub(r"(?ms)^\[metadata\.seeds\]\n.*?(?=^\[|\Z)", "", toml.read_text()))
            with_seeds(toml, "[0, 5]")
        compose = (std / "environment" / "docker-compose.yaml").read_text()
        start = re.search(r'RCB_START_SHA: "([0-9a-f]+)"', compose).group(1)
        line = "Do not let it drop through."   # in both instructions
        d = priv / "tests" / "seeds" / "5"
        (d / "solution").mkdir(parents=True)
        (d / "instance.npz").write_bytes(b"seed 5 instance")
        (d / "solution" / "oracle.npz").write_bytes(b"seed 5 oracle")
        (d / "seed.toml").write_text(f'[[replace]]\nold = "{start}"\nnew = "{"5" * 64}"\n\n'
                                     f'[[replace]]\nold = {line!r}\nnew = "seed five"\n'.replace("'", '"'))
        rc, out = run(CHECK + [str(priv), str(std)])
        assert rc == 0, out
        out_dir = Path(td) / "run"
        for t, places in ((priv, ["environment", "tests"]), (std, ["environment/sim"])):
            rc, out = run(SEED + ["materialize", str(t), "--seed", "5", "--out", str(out_dir)])
            assert rc == 0, out
            m = out_dir / t.name
            for p in places:
                assert (m / p / "instance.npz").read_bytes() == b"seed 5 instance", (t.name, p)
            assert (m / "solution" / "oracle.npz").read_bytes() == b"seed 5 oracle", t.name
            text = (m / "instruction.md").read_text()
            assert "seed five" in text and line not in text, t.name
            assert start not in "".join(f.read_text(errors="replace") for f in m.rglob("*.yaml")), t.name
        assert f'RCB_START_SHA: "{"5" * 64}"' in (out_dir / std.name / "environment" / "docker-compose.yaml").read_text()
        # a per-instance file only the privileged task has: the standard copy still gets the seed's text
        (d / "goal.json").write_text("seed 5 goal")
        (priv / "environment" / "goal.json").write_text("seed 0 goal")
        (priv / "tests" / "goal.json").write_text("seed 0 goal")
        rc, out = run(CHECK + [str(priv), str(std)])
        assert rc == 0, out
        for t in (priv, std):
            rc, out = run(SEED + ["materialize", str(t), "--seed", "5", "--out", str(Path(td) / "run-goal")])
            assert rc == 0, out
        assert (Path(td) / "run-goal" / priv.name / "tests" / "goal.json").read_text() == "seed 5 goal"
        for f in (d / "goal.json", priv / "environment" / "goal.json", priv / "tests" / "goal.json"):
            f.unlink()
        rc, out = run(SEED + ["materialize", str(std), "--seed", "0", "--out", str(Path(td) / "run0")])
        assert rc == 0 and start in (Path(td) / "run0" / std.name / "environment" / "docker-compose.yaml").read_text(), out
        # files that would land nowhere, text that is in no file, a seed.toml with anything but replacements
        for rel, body, msg in (("goal.png", b"x", "in an instance place"),
                               ("solution/other.npz", b"x", "has solution/other.npz to replace"),
                               ("tests/seeds/1/x", b"x", "not a per-seed file")):
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            (d / rel).write_bytes(body)
            rc, out = run(CHECK + [str(priv)])
            assert rc != 0 and msg in out, (rel, out)
            (d / rel).unlink()
        shutil.rmtree(d / "tests", ignore_errors=True)
        good = (d / "seed.toml").read_text()
        for bad, msg in (('[[replace]]\nold = "no such text anywhere"\nnew = "x"\n', "is in no text file of the pair"),
                         ('[[replace]]\nold = "a"\nnew = "a"\n', "only [[replace]] tables"),
                         ('build = "runtime"\n', "only [[replace]] tables")):
            (d / "seed.toml").write_text(bad)
            rc, out = run(CHECK + [str(priv)])
            assert rc != 0 and msg in out, (bad, out)
        (d / "seed.toml").write_text(good)
        (d / "instance.npz").unlink()
        rc, out = run(CHECK + [str(priv)])
        assert rc != 0 and "allowed seed 5 has no frozen instance" in out, out


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        tasks = Path(td) / "tasks"
        tasks.mkdir()
        priv, std = tasks / f"{PAIR}-privileged", tasks / f"{PAIR}-standard"
        for t in (priv, std):
            shutil.copytree(tc.task_dir(t.name), t, symlinks=True)
        rc, out = run(CHECK + [str(priv), str(std)])
        assert rc == 0, out
        # a second seed: its frozen instance under the privileged task's tests/seeds/7/
        d = priv / "tests" / "seeds" / "7"
        d.mkdir(parents=True)
        inst = (priv / "tests" / "instance.json").read_text()
        (d / "instance.json").write_text(inst.replace('"seed": 0', '"seed": 7', 1))
        for t in (priv, std):                          # fewer than three seeds: a note, not a failure (docs/protocol/tasks.md)
            with_seeds(t / "task.toml", "[0, 7]")
        rc, out = run(CHECK + [str(priv), str(std)])
        assert rc == 0 and "NOTE 2 task(s) allow fewer than three distinct seeds" in out, out
        rc, out = run(SEED + ["pick", str(std), "--rng", "1"])
        assert rc == 0 and out.strip() in ("0", "7"), out
        more = [8, 9, 10]                              # as many seeds as a task has: no upper limit (docs/protocol/tasks.md)
        for s in more:
            (priv / "tests" / "seeds" / str(s)).mkdir(parents=True)
            (priv / "tests" / "seeds" / str(s) / "instance.json").write_text(inst.replace('"seed": 0', f'"seed": {s}', 1))
        for t in (priv, std):
            with_seeds(t / "task.toml", "[0, 7, 8, 9, 10]")
        rc, out = run(CHECK + [str(priv), str(std)])
        assert rc == 0 and "NOTE" not in out, out
        for s in more:
            shutil.rmtree(priv / "tests" / "seeds" / str(s))
        for t in (priv, std):
            with_seeds(t / "task.toml", "[0, 7]")
        # materialize: the seed's instance in every place the task runs and grades from, the seed recorded
        out_dir = Path(td) / "run"
        for t, places in ((priv, ["environment", "tests"]), (std, ["environment/sim"])):
            rc, out = run(SEED + ["materialize", str(t), "--seed", "7", "--out", str(out_dir)])
            assert rc == 0, out
            m = out_dir / t.name
            for p in places:
                assert (m / p / "instance.json").read_text() == (d / "instance.json").read_text(), (t.name, p)
            assert not (m / "tests" / "seeds").exists()
            assert re.search(r"(?m)^instance_seed = 7$", (m / "task.toml").read_text()), t.name
        rc, out = run(SEED + ["materialize", str(priv), "--seed", "3", "--out", str(Path(td) / "run3")])
        assert rc != 0 and "not allowed" in out, out
        # the rules: a missing instance, a stale one, a seeds directory in the agent's build context, default not allowed
        with_seeds(priv / "task.toml", "[0, 7, 9]")
        with_seeds(std / "task.toml", "[0, 7, 9]")
        rc, out = run(CHECK + [str(std)])
        assert rc != 0 and "allowed seed 9 has no frozen instance" in out, out
        with_seeds(priv / "task.toml", "[0]")
        rc, out = run(CHECK + [str(priv)])
        assert rc != 0 and "is not the instance of an allowed non-default seed" in out, out
        with_seeds(priv / "task.toml", "[0, 7]")
        (priv / "environment" / "seeds").mkdir()
        rc, out = run(CHECK + [str(priv)])
        assert rc != 0 and "a `seeds` directory where the agent's image is built from" in out, out
        (priv / "environment" / "seeds").rmdir()
        with_seeds(priv / "task.toml", "[7]")
        rc, out = run(CHECK + [str(priv)])
        assert rc != 0 and "(instance_seed) 0 is not in seeds.allowed" in out, out
        # a range and "any": only for a task that builds a seed's instance itself (build = "runtime")
        shutil.rmtree(priv / "tests" / "seeds")
        for allowed in ("{ from = 0, to = 100 }", '"any"'):
            for t in (priv, std):
                with_seeds(t / "task.toml", allowed)
            rc, out = run(CHECK + [str(priv), str(std)])
            assert rc != 0 and 'build = "runtime"' in out, (allowed, out)
            for t in (priv, std):
                with_build(t / "task.toml", "runtime")
            rc, out = run(CHECK + [str(priv), str(std)])
            assert rc == 0, (allowed, out)
            rc, out = run(SEED + ["pick", str(priv), "--rng", "3"])
            seed = int(out)
            assert rc == 0 and (allowed.startswith('"any"') or 0 <= seed <= 100), out
            o = Path(td) / f"run-{seed}-{len(allowed)}"
            for t, places in ((priv, ["environment", "tests"]), (std, ["environment/sim"])):
                rc, out = run(SEED + ["materialize", str(t), "--seed", str(seed), "--out", str(o)])
                assert rc == 0, out
                for p in places:                            # the seed where the task builds its instance from
                    assert (o / t.name / p / "seed").read_text() == f"{seed}\n", (t.name, p)
            rc, out = run(SEED + ["materialize", str(std), "--seed", "0", "--out", str(o / "default")])
            assert rc == 0, out
            assert image_inputs(o / std.name) == image_inputs(o / "default" / std.name), "a runtime seed's sim image"
            compose = (o / std.name / "environment" / "docker-compose.yaml").read_text()
            assert "      - ./sim/seed:/srv/seed:ro" in compose
            for t in (priv, std):                           # back to frozen for the next form
                with_build(t / "task.toml", None)
        with_seeds(priv / "task.toml", "{ from = 5, to = 100 }")
        with_build(priv / "task.toml", "runtime")
        rc, out = run(CHECK + [str(priv)])
        assert rc != 0 and "is not in seeds.allowed" in out, out
    pinned_pair()
    shared_sim()
    print("task seeds: check-seeds.py and task_seed.py hold on a pair with two seeds, a range and \"any\"; every seed "
          "of a standard task builds the same sim image")
    return 0


if __name__ == "__main__":
    sys.exit(main())
