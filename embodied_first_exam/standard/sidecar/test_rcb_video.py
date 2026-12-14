#!/usr/bin/env python3
"""Unit tests for the RCB_VIDEO post-episode rendering switch (default "1"; 0/false/off/no skips rendering)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "embodied_first_exam/standard"))  # rcb1.py


class RecordingToy:
    """Minimal Sim adapter tracking render_video() invocations while exercising live grading and trajectory saving."""

    raw_dim = 2
    control_dt = 0.01
    max_control_steps = 50
    proprio_layout = ["x"]
    cameras = ["c"]
    depth_cameras: list[str] = []

    def __init__(self, *, refuse_render: bool = False):
        self.refuse_render = refuse_render
        self.render_calls: list[tuple[str, int]] = []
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
        self.x += row[0]
        self.n += 1
        if self.x >= 1:
            return True, True, {}
        if row[1] > 0:
            return True, False, {}
        return False, False, {}

    def reset(self):
        self.x, self.n = 0.0, 0

    def state_sha(self):
        return hashlib.sha256(np.array([self.x, self.n]).tobytes()).hexdigest()[:12]

    def save_trajectory(self, rows, path, meta):
        np.savez(path, actions=rows, **{k: str(v) for k, v in meta.items()})

    def render_video(self, rows, path):
        if self.refuse_render:
            raise AssertionError(
                f"render_video must not be called when RCB_VIDEO disables rendering ({path})"
            )
        self.render_calls.append((os.path.basename(path), len(rows)))
        with open(path, "wb") as f:
            f.write(b"mp4 %d" % len(rows))


def _load_rcb_service(path: Path):
    name = f"rcb_service_video_{hashlib.sha1(str(path).encode()).hexdigest()[:8]}"
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_service(mod, *, rcb_video: str | None, with_reset: bool, refuse_render: bool):
    prev = os.environ.get("RCB_VIDEO")
    if rcb_video is None:
        os.environ.pop("RCB_VIDEO", None)
    else:
        os.environ["RCB_VIDEO"] = rcb_video
    d = tempfile.mkdtemp(prefix="rcb-video-svc-")
    try:
        toy = RecordingToy(refuse_render=refuse_render)
        svc = mod.Service(toy, data=d, reset_budget=2)
        svc.start()
        if with_reset:
            for r in ([0.2, 0.0], [0.1, 1.0]):
                svc._step("joints", np.array(r, float))
            svc._checkpoint("submit")
            svc._reset({"cameras": []}, {})
        for r in ([0.5, 0.0], [0.6, 0.0]):
            svc._step("joints", np.array(r, float))
        svc._checkpoint("submit")
        svc._agent_finish()
        svc.stopping = True
        svc.poll()
        fin = json.loads((Path(d) / "final.json").read_text())
        traj = np.load(Path(d) / "trajectory.npz")["actions"].tolist()
        first_traj = (
            np.load(Path(d) / "trajectory.first.npz")["actions"].tolist()
            if (Path(d) / "trajectory.first.npz").exists()
            else None
        )
        return fin, traj, first_traj, toy.render_calls, sorted(os.listdir(d))
    finally:
        if prev is None:
            os.environ.pop("RCB_VIDEO", None)
        else:
            os.environ["RCB_VIDEO"] = prev
        shutil.rmtree(d)


def test_want_video_helpers():
    prev = os.environ.get("RCB_VIDEO")
    paths = [
        ROOT / "embodied_first_exam/standard/rcb_limited.py",
        ROOT / "embodied_first_exam/standard/operations/rcb_limited.py",
    ]
    try:
        for mod_path in paths:
            mod = _load_rcb_service(mod_path)
            for val, want, code in (
                (None, True, 0),
                ("", True, 0),
                ("1", True, 0),
                (" 1 ", True, 0),
                ("0", False, 1),
                (" 0 ", False, 1),
            ):
                if val is None:
                    os.environ.pop("RCB_VIDEO", None)
                else:
                    os.environ["RCB_VIDEO"] = val
                assert mod.want_video() is want, (mod_path, val, want)
                r = subprocess.run(
                    [sys.executable, str(mod_path), "want-video"],
                    env={
                        **os.environ,
                        "PYTHONPATH": str(ROOT / "embodied_first_exam/standard"),
                    },
                    capture_output=True,
                    text=True,
                )
                assert r.returncode == code, (mod_path, val, r.returncode, r.stderr)

            for bad in ("disable", "false", "off", "no", "true", "2"):
                os.environ["RCB_VIDEO"] = bad
                try:
                    mod.want_video()
                except ValueError:
                    pass
                else:
                    raise AssertionError(
                        f"{mod_path}.want_video() accepted invalid RCB_VIDEO={bad!r}"
                    )
                with tempfile.TemporaryDirectory(prefix="rcb-video-ep-") as td:
                    ep = mod.Episode(td, dim=2)
                    try:
                        ep.startup()
                    except ValueError:
                        pass
                    else:
                        raise AssertionError(
                            f"{mod_path}.Episode.startup() accepted invalid RCB_VIDEO={bad!r}"
                        )
                r = subprocess.run(
                    [sys.executable, str(mod_path), "want-video"],
                    env={
                        **os.environ,
                        "PYTHONPATH": str(ROOT / "embodied_first_exam/standard"),
                    },
                    capture_output=True,
                    text=True,
                )
                assert r.returncode == 3 and "RCB_VIDEO=" in r.stderr, (
                    mod_path,
                    bad,
                    r.returncode,
                    r.stderr,
                )
    finally:
        if prev is None:
            os.environ.pop("RCB_VIDEO", None)
        else:
            os.environ["RCB_VIDEO"] = prev


def test_rcb_service():
    copies = [
        ROOT / "embodied_first_exam/standard/sidecar/rcb_service.py",
        ROOT / "images/abc-sim/tools/realtime/rcb_service.py",
    ]
    for path in copies:
        mod = _load_rcb_service(path)
        for val in (None, "1", "", " 1 "):
            fin, traj, first_traj, calls, files = _run_service(
                mod, rcb_video=val, with_reset=True, refuse_render=False
            )
            assert fin["finalized"] is True and fin["graded_by"] == "live", (
                path,
                val,
                fin,
            )
            assert (
                fin["success"] is True
                and fin["video"] is True
                and fin["video_pending"] is False
            ), (path, val, fin)
            assert fin["first_video"] is True and len(calls) == 2, (
                path,
                val,
                calls,
                fin,
            )
            assert "replay.mp4" in files and "replay.first.mp4" in files, (
                path,
                val,
                files,
            )
            assert traj == [[0.5, 0.0], [0.6, 0.0]] and first_traj == [
                [0.2, 0.0],
                [0.1, 1.0],
            ], (traj, first_traj)

        for val in ("0", " 0 "):
            fin, traj, first_traj, calls, files = _run_service(
                mod, rcb_video=val, with_reset=True, refuse_render=True
            )
            assert fin["finalized"] is True and fin["graded_by"] == "live", (
                path,
                val,
                fin,
            )
            assert (
                fin["success"] is True
                and fin["video"] is False
                and fin["video_pending"] is False
            ), (path, val, fin)
            assert fin.get("first_video") is False and calls == [], (
                path,
                val,
                calls,
                fin,
            )
            assert "replay.mp4" not in files and "replay.first.mp4" not in files, (
                path,
                val,
                files,
            )
            assert "trajectory.npz" in files and "trajectory.first.npz" in files, (
                path,
                val,
                files,
            )
            assert traj == [[0.5, 0.0], [0.6, 0.0]] and first_traj == [
                [0.2, 0.0],
                [0.1, 1.0],
            ], (traj, first_traj)

        with tempfile.TemporaryDirectory(prefix="rcb-video-badsvc-") as td:
            prev = os.environ.get("RCB_VIDEO")
            os.environ["RCB_VIDEO"] = "disable"
            try:
                mod.Service(RecordingToy(refuse_render=True), data=td, reset_budget=0)
            except ValueError:
                pass
            else:
                raise AssertionError(
                    f"{path} Service() must fail loudly on RCB_VIDEO='disable'"
                )
            finally:
                if prev is None:
                    os.environ.pop("RCB_VIDEO", None)
                else:
                    os.environ["RCB_VIDEO"] = prev


def test_dexhand_finalize_py():
    script = ROOT / "embodied_first_exam/benchmarks/dexhand/sim/finalize.py"
    with tempfile.TemporaryDirectory(prefix="rcb-video-dexhand-on-") as td:
        d = Path(td)
        np.savez(d / "trajectory.npz", actions=np.zeros((2, 4)))
        (d / "episode.json").write_text(
            json.dumps({"success": True, "live_sha": "abc", "n_actions": 2})
        )
        ok_replay = d / "ok_replay.py"
        ok_replay.write_text(
            "import argparse, json\n"
            "ap = argparse.ArgumentParser()\n"
            "ap.add_argument('--task'); ap.add_argument('--traj'); ap.add_argument('--trusted-service', action='store_true')\n"
            "ap.add_argument('--out'); ap.add_argument('--video')\n"
            "a = ap.parse_args()\n"
            "open(a.video, 'wb').write(b'mp4')\n"
            "open(a.out, 'w').write(json.dumps({'video': True}))\n"
        )
        env = {
            **os.environ,
            "RCB_DATA": str(d),
            "RCB_END_RC": "0",
            "RCB_TASK": "t",
            "RCB_REPLAY_SCRIPT": str(ok_replay),
            "RCB_COLLECT_T0": str(int(1e12)),
            "RCB_VIDEO": "1",
            "PYTHONPATH": str(ROOT / "embodied_first_exam/standard"),
        }
        subprocess.run([sys.executable, str(script)], check=True, env=env)
        fin = json.loads((d / "final.json").read_text())
        assert fin["finalized"] is True and fin["success"] is True, fin
        assert fin["video"] is True and fin["video_pending"] is False, fin
        assert (d / "replay.mp4").is_file() and (d / "trajectory.npz").is_file()

    with tempfile.TemporaryDirectory(prefix="rcb-video-dexhand-") as td:
        d = Path(td)
        np.savez(d / "trajectory.npz", actions=np.zeros((2, 4)))
        (d / "episode.json").write_text(
            json.dumps({"success": True, "live_sha": "abc", "n_actions": 2})
        )
        bad_replay = d / "fail_replay.py"
        bad_replay.write_text(
            "raise SystemExit('replay must not run when RCB_VIDEO=0')\n"
        )
        env = {
            **os.environ,
            "RCB_DATA": str(d),
            "RCB_END_RC": "0",
            "RCB_TASK": "t",
            "RCB_REPLAY_SCRIPT": str(bad_replay),
            "RCB_COLLECT_T0": str(int(1e12)),
            "RCB_VIDEO": "0",
            "PYTHONPATH": str(ROOT / "embodied_first_exam/standard"),
        }
        subprocess.run([sys.executable, str(script)], check=True, env=env)
        fin = json.loads((d / "final.json").read_text())
        assert fin["finalized"] is True and fin["success"] is True, fin
        assert fin["video"] is False and fin["video_pending"] is False, fin
        assert (d / "trajectory.npz").is_file()


def _write_python_srv_shim(bindir: Path, srv: Path) -> None:
    """Test helper redirecting `/srv/<file>` script calls in unchanged scripts to `srv/<file>`."""
    bindir.mkdir(exist_ok=True)
    py = bindir / "python"
    py.write_text(
        f"#!{sys.executable}\n"
        "import os, sys\n"
        f"srv = {str(srv)!r}\n"
        "args = sys.argv[1:]\n"
        "if args and args[0].startswith('/srv/'):\n"
        "    args[0] = os.path.join(srv, args[0][5:])\n"
        "os.environ['PYTHONPATH'] = srv + (os.pathsep + os.environ['PYTHONPATH'] if os.environ.get('PYTHONPATH') else '')\n"
        "os.execv(sys.executable, [sys.executable, *args])\n"
    )
    py.chmod(0o755)


def _write_stub_env(d: Path, srv: Path, *, with_live_video: bool = False, old_limited: bool = False) -> Path:
    real_limited = str(ROOT / "embodied_first_exam/standard/rcb_limited.py")
    np.savez(d / "trajectory.npz", actions=np.zeros((2, 2)))
    ep = {
        "success": True,
        "live_sha": "sha1",
        "n_actions": 2,
        "reason": "finished",
        "pid": os.getpid(),
    }
    (d / "episode.json").write_text(json.dumps(ep))
    (d / "startups.jsonl").write_text(json.dumps({"pid": os.getpid()}) + "\n")
    (srv / "rcb_limited.py").write_text(
        "import importlib.util, json, os, sys\n"
        f"sys.path.insert(0, {str(ROOT / 'embodied_first_exam/standard')!r})\n"
        f"_spec = importlib.util.spec_from_file_location('_real_rcb_limited', {real_limited!r})\n"
        "_mod = importlib.util.module_from_spec(_spec)\n"
        "_spec.loader.exec_module(_mod)\n"
        "want_video = _mod.want_video\n"
        "def _read_json(p):\n"
        "    try: return json.load(open(p))\n"
        "    except Exception: return {}\n"
        "def _write_json(p, o):\n"
        "    tmp = p + '.tmp'; json.dump(o, open(tmp, 'w')); os.replace(tmp, p)\n"
        "def final_verdict(d):\n"
        "    v = _read_json(os.path.join(d, 'final.json'))\n"
        "    return v if v.get('finalized') and (v.get('graded_by') == 'live' or v.get('gave_up')) else None\n"
        "if __name__ == '__main__':\n"
        "    if sys.argv[1:] == ['want-video']:\n"
        "        try:\n"
        "            sys.exit(0 if want_video() else 1)\n"
        "        except ValueError as exc:\n"
        "            sys.stderr.write(f'error: {exc}\\n')\n"
        "            sys.exit(3)\n"
        "    sys.exit(0)\n"
    )
    if old_limited:
        # an rcb_limited.py from before RCB_VIDEO (standard-files 0.9.0): no want_video(), and `want-video` is an
        # unknown command (its usage, exit 2)
        src = (srv / "rcb_limited.py").read_text()
        src = src.replace("want_video = _mod.want_video\n", "").replace(
            "    if sys.argv[1:] == ['want-video']:\n", "    if sys.argv[1:] == ['want-video'] and False:\n"
        ).replace("    sys.exit(0)\n", "    sys.exit(2 if sys.argv[1:] == ['want-video'] else 0)\n")
        (srv / "rcb_limited.py").write_text(src)
    (srv / "rcb_topogym.py").write_text(
        "import json, os\n"
        "def atomic_json(p, o):\n"
        "    tmp = p + '.tmp'; json.dump(o, open(tmp, 'w')); os.replace(tmp, p)\n"
        "def breakdown_words(ev): return 'instability'\n"
    )
    for helper in ("video.py", "replay.py", "live_video.py"):
        (srv / helper).write_text(
            "import sys; sys.stderr.write('must not run video pass\\n'); sys.exit(99)\n"
        )
    tool = d / "tool.py"
    tool.write_text(
        "import sys\n"
        "def count_gpu_faults(line):\n"
        "    return 0\n"
        "if __name__ == '__main__':\n"
        "    sys.stderr.write('must not run RCB_TOOL\\n')\n"
        "    sys.exit(99)\n"
    )
    if with_live_video:
        (d / "live_video").mkdir(exist_ok=True)
    return tool


def test_finalize_scripts_skip_video():
    scripts = [
        "embodied_first_exam/benchmarks/ambench/sim/finalize.sh",
        "embodied_first_exam/benchmarks/behavior-1k/sim/finalize.sh",
        "embodied_first_exam/benchmarks/dexjoco/sim/finalize.sh",
        "embodied_first_exam/benchmarks/embodiedswe/sim/finalize.sh",
        "embodied_first_exam/benchmarks/ispatialgym/sim/finalize.sh",
        "embodied_first_exam/benchmarks/maniguard/sim/finalize.sh",
        "embodied_first_exam/benchmarks/molmospaces/sim/finalize.sh",
        "embodied_first_exam/benchmarks/mujoco-playground/sim/finalize.sh",
        "embodied_first_exam/benchmarks/myosuite/sim/finalize.sh",
        "embodied_first_exam/benchmarks/roboarc/standard/sim/finalize.sh",
        "embodied_first_exam/benchmarks/robodojo/sim/finalize.sh",
        "embodied_first_exam/benchmarks/robolab/sim/finalize.sh",
        "embodied_first_exam/benchmarks/yamlab/sim/finalize.sh",
        "images/abc-sim/tools/standard/finalize.sh",
        "tasks/autobio/autobio-insert-centrifuge-5430-i00-standard/environment/sim/finalize.sh",
        "tasks/labutopia/labutopia-heat-liquid-i00-standard/environment/sim/finalize.sh",
    ]
    for rel in scripts:
        with tempfile.TemporaryDirectory(prefix="rcb-video-sh-") as td:
            root = Path(td)
            d, srv, bindir = root / "data", root / "srv", root / "bin"
            d.mkdir(), srv.mkdir()
            tool = _write_stub_env(d, srv)
            _write_python_srv_shim(bindir, srv)
            if "roboarc" in rel:
                # Verify direct assignment clears any stale video_pending=True / video=True in episode.json
                ep = json.loads((d / "episode.json").read_text())
                ep.update(
                    {"video": True, "video_pending": True, "media_status": "pending"}
                )
                (d / "episode.json").write_text(json.dumps(ep))
            env = {
                **os.environ,
                "PATH": f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}",
                "RCB_DATA": str(d),
                "RCB_SRV": str(srv),
                "SRV": str(srv),
                "RCB_TOOL": str(tool),
                "RCB_TASK": "t",
                "RCB_INSTANCE": "inst.json",
                "RCB_VIDEO": "0",
            }
            r = subprocess.run(
                ["sh", str(ROOT / rel)],
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert r.returncode == 0, f"{rel} rc={r.returncode}: {r.stdout}\n{r.stderr}"
            fin = json.loads((d / "final.json").read_text())
            assert (
                fin["finalized"] is True
                and fin["video"] is False
                and fin["video_pending"] is False
            ), (rel, fin)
            if "roboarc" in rel:
                assert fin["media_status"] == "none", fin
            assert (d / "trajectory.npz").is_file(), rel

    # Invalid RCB_VIDEO="disable" must fail loudly instead of silently rendering
    with tempfile.TemporaryDirectory(prefix="rcb-video-bad-") as td:
        root = Path(td)
        d, srv = root / "data", root / "srv"
        d.mkdir(), srv.mkdir()
        tool = _write_stub_env(d, srv)
        env = {
            **os.environ,
            "RCB_DATA": str(d),
            "RCB_SRV": str(srv),
            "SRV": str(srv),
            "RCB_TOOL": str(tool),
            "RCB_TASK": "t",
            "RCB_VIDEO": "disable",
        }
        r = subprocess.run(
            [
                "sh",
                str(ROOT / "embodied_first_exam/benchmarks/myosuite/sim/finalize.sh"),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert r.returncode != 0, (
            "finalize.sh must fail loudly on invalid RCB_VIDEO=disable"
        )

    # Default/explicit RCB_VIDEO=1 on myosuite finalize.sh still invokes video.py and sets video=True
    with tempfile.TemporaryDirectory(prefix="rcb-video-on-") as td:
        root = Path(td)
        d, srv = root / "data", root / "srv"
        d.mkdir(), srv.mkdir()
        tool = _write_stub_env(d, srv)
        (srv / "video.py").write_text(
            "import argparse, json\n"
            "ap = argparse.ArgumentParser()\n"
            "ap.add_argument('--instance'); ap.add_argument('--traj'); ap.add_argument('--out')\n"
            "ap.add_argument('--result'); ap.add_argument('--deadline-s')\n"
            "a = ap.parse_args()\n"
            "open(a.out, 'wb').write(b'mp4')\n"
            "open(a.result, 'w').write(json.dumps({'video': True}))\n"
        )
        env = {
            **os.environ,
            "RCB_DATA": str(d),
            "RCB_SRV": str(srv),
            "SRV": str(srv),
            "RCB_TOOL": str(tool),
            "RCB_TASK": "t",
            "RCB_VIDEO": "1",
        }
        r = subprocess.run(
            [
                "sh",
                str(ROOT / "embodied_first_exam/benchmarks/myosuite/sim/finalize.sh"),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert r.returncode == 0, f"myosuite on rc={r.returncode}: {r.stderr}"
        fin = json.loads((d / "final.json").read_text())
        assert (
            fin["finalized"] is True
            and fin["video"] is True
            and fin["video_pending"] is False
        ), fin

    # Service-authored verdict contract on libero-max, robocasa, and robocasa365 finalize.sh: exits immediately when video_pending=False / no video.pending
    for rel, extra in (
        (
            "embodied_first_exam/benchmarks/libero-max/sim/finalize.sh",
            {"video_pending": False},
        ),
        (
            "embodied_first_exam/benchmarks/robocasa/sim/finalize.sh",
            {"video_pending": False},
        ),
        (
            "embodied_first_exam/benchmarks/robocasa365/sim/finalize.sh",
            {"video_pending": False},
        ),
    ):
        with tempfile.TemporaryDirectory(prefix="rcb-video-fb-") as td:
            d = Path(td)
            (d / "server.pid").write_text("1")
            (d / "final.json").write_text(
                json.dumps(
                    {"finalized": True, "success": True, "video": False, **extra}
                )
            )
            env = {
                **os.environ,
                "RCB_DATA": str(d),
                "RCB_COLLECT_WAIT_S": "30",
                "RCB_COLLECT_POLL_S": "1",
            }
            r = subprocess.run(
                ["sh", str(ROOT / rel)],
                env=env,
                capture_output=True,
                text=True,
                timeout=5,
            )
            assert r.returncode == 0, f"{rel} rc={r.returncode}: {r.stderr}"


def test_finalize_scripts_with_older_standard_files():
    """A hook from a rebuilt benchmark -files image next to an older standard-files (rcb_limited.py without the
    switch) still writes the verdict, and takes the render path as before."""
    scripts = [
        "embodied_first_exam/benchmarks/ambench/sim/finalize.sh",
        "embodied_first_exam/benchmarks/behavior-1k/sim/finalize.sh",
        "embodied_first_exam/benchmarks/dexjoco/sim/finalize.sh",
        "embodied_first_exam/benchmarks/embodiedswe/sim/finalize.sh",
        "embodied_first_exam/benchmarks/ispatialgym/sim/finalize.sh",
        "embodied_first_exam/benchmarks/maniguard/sim/finalize.sh",
        "embodied_first_exam/benchmarks/molmospaces/sim/finalize.sh",
        "embodied_first_exam/benchmarks/mujoco-playground/sim/finalize.sh",
        "embodied_first_exam/benchmarks/myosuite/sim/finalize.sh",
        "embodied_first_exam/benchmarks/roboarc/standard/sim/finalize.sh",
        "embodied_first_exam/benchmarks/robodojo/sim/finalize.sh",
        "embodied_first_exam/benchmarks/robolab/sim/finalize.sh",
        "embodied_first_exam/benchmarks/yamlab/sim/finalize.sh",
        "images/abc-sim/tools/standard/finalize.sh",
        "tasks/autobio/autobio-insert-centrifuge-5430-i00-standard/environment/sim/finalize.sh",
        "tasks/labutopia/labutopia-heat-liquid-i00-standard/environment/sim/finalize.sh",
    ]
    for rel in scripts:
        with tempfile.TemporaryDirectory(prefix="rcb-video-old-") as td:
            root = Path(td)
            d, srv, bindir = root / "data", root / "srv", root / "bin"
            d.mkdir(), srv.mkdir()
            tool = _write_stub_env(d, srv, old_limited=True)
            _write_python_srv_shim(bindir, srv)
            env = {
                **os.environ,
                "PATH": f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}",
                "RCB_DATA": str(d),
                "RCB_SRV": str(srv),
                "SRV": str(srv),
                "RCB_TOOL": str(tool),
                "RCB_TASK": "t",
                "RCB_INSTANCE": "inst.json",
            }
            env.pop("RCB_VIDEO", None)
            subprocess.run(["sh", str(ROOT / rel)], env=env, capture_output=True, text=True, timeout=60)
            fin = json.loads((d / "final.json").read_text())
            assert fin["finalized"] is True and fin.get("graded_by") == "live", (rel, fin)


def test_standalone_servers_use_shared_or_strict_want_video():
    import ast

    for rel in (
        "embodied_first_exam/benchmarks/robowits/sim/server.py",
        "embodied_first_exam/benchmarks/robopaint/sim/server.py",
    ):
        tree = ast.parse((ROOT / rel).read_text(), filename=rel)
        assert not any(
            isinstance(n, ast.FunctionDef) and n.name == "_want_video"
            for n in tree.body
        ), f"{rel} must use shared L.want_video()"
        calls = [
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Call)
            and (
                # L.want_video(), or getattr(L, "want_video", <render>)() (an older standard-files copy)
                (isinstance(n.func, ast.Attribute) and n.func.attr == "want_video"
                 and isinstance(n.func.value, ast.Name) and n.func.value.id == "L")
                or (isinstance(n.func, ast.Call) and isinstance(n.func.func, ast.Name) and n.func.func.id == "getattr"
                    and len(n.func.args) >= 2 and isinstance(n.func.args[0], ast.Name) and n.func.args[0].id == "L"
                    and isinstance(n.func.args[1], ast.Constant) and n.func.args[1].value == "want_video")
            )
        ]
        assert len(calls) >= 2, (rel, len(calls))

    servers = [
        "embodied_first_exam/benchmarks/dextoolbench/sim/server_mj.py",
        "embodied_first_exam/benchmarks/mujoco-playground/sim/server_mj.py",
        "embodied_first_exam/benchmarks/metaworldplus/sim/server_mw.py",
        "embodied_first_exam/benchmarks/robocasa/sim/server_casa.py",
        "embodied_first_exam/benchmarks/robocasa365/sim/server_casa.py",
        "embodied_first_exam/benchmarks/robotwin-2/sim/server.py",
    ]
    prev = os.environ.get("RCB_VIDEO")
    try:
        for rel in servers:
            tree = ast.parse((ROOT / rel).read_text(), filename=rel)
            fn_node = next(
                (
                    n
                    for n in tree.body
                    if isinstance(n, ast.FunctionDef) and n.name == "_want_video"
                ),
                None,
            )
            assert fn_node is not None, f"{rel} missing top-level _want_video()"
            top_calls = [
                n
                for n in tree.body
                if isinstance(n, ast.Expr)
                and isinstance(n.value, ast.Call)
                and isinstance(n.value.func, ast.Name)
                and n.value.func.id == "_want_video"
            ]
            assert top_calls, f"{rel} missing module-startup _want_video() validation"
            ns = {"os": os}
            exec(compile(ast.Module(body=[fn_node], type_ignores=[]), rel, "exec"), ns)
            want_video = ns["_want_video"]
            for on_val in (None, "", "1", " 1 "):
                if on_val is None:
                    os.environ.pop("RCB_VIDEO", None)
                else:
                    os.environ["RCB_VIDEO"] = on_val
                assert want_video() is True, (rel, on_val)
            for off_val in ("0", " 0 "):
                os.environ["RCB_VIDEO"] = off_val
                assert want_video() is False, (rel, off_val)
            for bad_val in ("disable", "false", "off", "no", "true", "2"):
                os.environ["RCB_VIDEO"] = bad_val
                try:
                    want_video()
                except ValueError:
                    pass
                else:
                    raise AssertionError(f"{rel} _want_video() accepted {bad_val!r}")
    finally:
        if prev is None:
            os.environ.pop("RCB_VIDEO", None)
        else:
            os.environ["RCB_VIDEO"] = prev


def test_task_conventions_and_compose_forward_rcb_video():
    sys.path.insert(0, str(ROOT / "scripts"))
    import task_conventions as tc

    sample = 'services:\n  sim:\n    environment:\n      RCB_AGENT_END: "1"\n      RCB_WALL_CLOCK_S: "3600"\n'
    out = tc.set_video_env(sample, "sample-standard")
    assert "RCB_VIDEO: ${RCB_VIDEO:-1}" in out, out
    assert tc.set_video_env(out, "sample-standard") == out

    comp = (
        ROOT
        / "tasks/robocasa-gr1/robocasa-gr1-cuttingboard-to-cardboardbox-i00-standard/environment/docker-compose.yaml"
    )
    assert "RCB_VIDEO: ${RCB_VIDEO:-1}" in tc.service_block(comp.read_text(), "sim")


if __name__ == "__main__":
    test_want_video_helpers()
    test_rcb_service()
    test_dexhand_finalize_py()
    test_finalize_scripts_skip_video()
    test_finalize_scripts_with_older_standard_files()
    test_standalone_servers_use_shared_or_strict_want_video()
    test_task_conventions_and_compose_forward_rcb_video()
    print(
        "ok test_rcb_video: strict RCB_VIDEO=0/1, compose forwarding, and rcb_limited.want_video() tested across sidecar, servers, and finalize hooks"
    )
