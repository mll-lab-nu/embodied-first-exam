#!/usr/bin/env python3
"""Self-test of the blind rule (blind.py): what the standard and realtime service layers serve names no simulator, no
simulation parameter and no benchmark or task. Needs numpy + requests; no simulator, no GPU, no Docker. A few seconds.

  1. blind.public / text / error_text on their own;
  2. the sidecar layer (sidecar/rcb_service.py): a toy Sim whose spec() and step info name a simulator, a benchmark,
     physics parameters and a model path: GET /spec, /status, a /submit's meta, a 400 and a 500 through Service.handle;
  3. the shared layer (rcb_limited.py, with agent_end): toy_server.py under run.sh (selftest.Compose), whose /spec has a
     `simulator` and `physics_substeps`: GET /spec, /status, /submit and a simulator error (500) over HTTP.

    python3 embodied_first_exam/standard/blind_selftest.py
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "sidecar"))
import blind  # noqa: E402
import rcb1  # noqa: E402

fails: list[str] = []


def check(cond, what):
    if not cond:
        fails.append(what)
        print("FAIL", what)


def clean(obj, where: str) -> None:
    """No dropped key, no simulator / benchmark name, no path left in what was served."""
    bad = blind.leaks(obj)
    check(not bad, f"{where}: leaks {bad[:6]}")
    s = json.dumps(obj)
    for word in ("MuJoCo", "RoboTwin", "/opt/", "/srv/", "Traceback", "physics_substeps"):
        check(word.lower() not in s.lower(), f"{where}: {word!r} in {s[:300]}")


# ---------------------------------------------------------------------------------------------------------- 1. units
def units() -> None:
    spec = {"protocol": "eai-standard/3.0", "simulator": "RoboTwin 2.0 (SAPIEN / PhysX)", "physics_hz": 250,
            "physics_substeps": 4, "task_id": "stack_blocks_two", "benchmark": "robotwin-2", "seed": 1, "env_id": "x",
            "mujoco_version": "3.2", "robot": "aloha-agilex", "task_text": "Stack the green block on the red one.",
            "control_dt": 0.004, "max_chunk_s": 10.0, "gl_backend": "egl",
            "action_types": {"ee_pose": {"semantics": "planned by CuRobo against the table (RoboTwin's frame)",
                                         "layout": ["x", "y"], "lower": [0.0, 1.0]}},
            "robot_spec": {"controller": {"control_hz": 250, "physics_hz": 250, "note": "MuJoCo position actuators"},
                           "joints": [{"name": "fl_joint1"}]},
            "cameras": {"head_camera": {"rgb": True, "note": "model at /opt/RoboTwin/assets/embodiments/a.urdf"}},
            "timing": {"realtime": True, "slowdown": 1.0, "control_dt": 0.02}}
    pub = blind.public(spec)
    clean(pub, "public(spec)")
    for k in ("protocol", "robot", "task_text", "control_dt", "max_chunk_s"):
        check(pub.get(k) == spec[k], f"public keeps {k}")
    check(pub["robot_spec"]["controller"]["control_hz"] == 250, "the controller's control rate stays")
    check(pub["robot_spec"]["joints"] == [{"name": "fl_joint1"}], "joint names stay")
    check(pub["action_types"]["ee_pose"]["layout"] == ["x", "y"], "identifiers stay")
    check(pub["timing"] == spec["timing"], "the realtime timing stays")
    check(pub["action_types"]["ee_pose"]["semantics"] == "planned by the planner against the table (the robot's frame)",
          f"semantics made neutral: {pub['action_types']['ee_pose']['semantics']!r}")
    for k in ("gl_backend", "gl_platform", "pyopengl_platform", "rgb_renderer"):
        check(k not in blind.public({k: "egl", "status": {k: "osmesa"}})["status"] and
              k not in blind.public({k: "egl"}), f"the rendering stack ({k}) is dropped at any depth")
    check("gl_backend" not in pub, "public(spec) drops gl_backend")
    check("simulator" in spec and "physics_hz" in spec["robot_spec"]["controller"], "public() does not change its input")
    check(blind.text("the gripper's behavior") == "the gripper's behavior", "a plain word is no name")
    check(blind.text("BEHAVIOR-1K on OmniGibson") == "this setup on the simulator", "BEHAVIOR-1K")
    check(blind.public({"layout": ["MuJoCo", "j1"]}) == {"layout": ["MuJoCo", "j1"]},
          "an identifier is never changed")
    check(blind.leaks(["mujoco_link0"]) == [], "mujoco_link0: no word boundary, not a name")
    check(blind.leaks(["mujoco"]) == ["[0] (identifier names mujoco)"], "an identifier naming a simulator is reported")

    class FatalError(Exception):
        pass
    FatalError.__module__ = "mujoco"
    check(blind.error_text(FatalError("mjData at /opt/x.xml")) == blind.GENERIC_ERROR, "a simulator's exception: generic")
    check(blind.error_text(ValueError("/srv/server.py line 3")) == blind.GENERIC_ERROR + " (ValueError)",
          "a builtin exception: its class only")
    check("Traceback" not in blind.error_text(RuntimeError("Traceback (most recent call last)")), "no traceback")


def renames() -> None:
    """blind_names.json: identifiers that echo upstream get public names out, and back in."""
    d = tempfile.mkdtemp()
    saved = blind.RENAME, blind.UNRENAME, blind._RENAME_RE
    try:
        p = os.path.join(d, "names.json")
        json.dump({"benchmarks": {"a": {"robot_r1:zed_link:Camera:0": "head_camera", "h1hand": "humanoid"},
                                  "b": {"h1hand": "humanoid"}}}, open(p, "w"))
        blind.RENAME = blind._load_names(p)
        blind.UNRENAME = {v: k for k, v in blind.RENAME.items()}
        blind._RENAME_RE = blind.re.compile(r"(?<![\w:-])(" + "|".join(blind.re.escape(n) for n in sorted(
            blind.RENAME, key=len, reverse=True)) + r")(?![\w:-])")
        cam = "robot_r1:zed_link:Camera:0"
        spec = {"robot": "h1hand", "cameras": {cam: {"rgb": True}}, "default_cameras": [cam],
                "note": f"the head camera ({cam}) looks down"}
        pub = blind.public(spec)
        check(pub == {"robot": "humanoid", "cameras": {"head_camera": {"rgb": True}}, "default_cameras": ["head_camera"],
                      "note": "the head camera (head_camera) looks down"}, f"renamed out: {pub}")
        check(blind.private({"cameras": ["head_camera"], "targets": {"head_camera": [0.0]}}) ==
              {"cameras": [cam], "targets": {cam: [0.0]}}, "renamed back in")
        ps = blind.parts([(f"last/{cam}", "array", b"", {}), ("proprio", "array", b"", {})])
        check([x[0] for x in ps] == ["last/head_camera", "proprio"], f"part names: {ps}")
        saved_doc = blind.DOCUMENTED
        blind.DOCUMENTED = frozenset({"side_view"})
        try:
            added = blind.cameras([cam, "side_view", "zed_mini_upstream", "agent_rig_cam"])
            check(added == {"agent_rig_cam": "camera_0", "zed_mini_upstream": "camera_1"}, f"generic camera names: {added}")
            pub = blind.public({"cameras": {cam: {}, "side_view": {}, "zed_mini_upstream": {}}, "default_cameras": ["agent_rig_cam"]})
            check(pub == {"cameras": {"head_camera": {}, "side_view": {}, "camera_1": {}}, "default_cameras": ["camera_0"]},
                  f"undocumented cameras served generic: {pub}")
            check(blind.private({"cameras": ["camera_1", "side_view"]}) == {"cameras": ["zed_mini_upstream", "side_view"]},
                  "generic camera names mapped back")
            check(blind.cameras([cam, "zed_mini_upstream"]) == {}, "a second call adds nothing")
        finally:
            blind.DOCUMENTED = saved_doc
        json.dump({"benchmarks": {"a": {"x": "p"}, "b": {"x": "q"}}}, open(p, "w"))
        try:
            blind._load_names(p)
            check(False, "an internal name with two public names is refused")
        except ValueError:
            pass
    finally:
        blind.RENAME, blind.UNRENAME, blind._RENAME_RE = saved
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------------------------------------------------- 2. sidecar
class LeakySim:
    """A toy Sim (sidecar contract) whose spec() and step info name everything the blind rule removes."""
    raw_dim = 2
    control_dt = 0.01
    max_control_steps = 50
    proprio_layout = ["x"]
    cameras = ["c"]
    depth_cameras: list = []
    replay_free = True

    def __init__(self):
        self.x, self.n = 0.0, 0

    def spec(self):
        return {"simulator": "RoboTwin 2.0 on MuJoCo 3.2.6", "robot": "toy arm", "physics_substeps": 5,
                "task_text": "Push the block.", "model_path": "/opt/RoboTwin/assets/toy.xml", "cameras": {},
                "gl_backend": "egl",
                "action_types": {"joints": {"dim": 2, "semantics": "RoboTwin's own action, MuJoCo actuators"}}}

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
        if row[1] > 0.5:
            err = type("FatalError", (Exception,), {"__module__": "mujoco"})
            raise err("mj_step: /opt/RoboTwin/envs/robot.xml unstable")
        self.x += row[0]
        self.n += 1
        return False, False, {"physics_steps": 5, "simulator": "mujoco", "warning": "MuJoCo warning: contact buffer"}

    def reset(self):
        self.x, self.n = 0.0, 0

    def state_sha(self):
        return hashlib.sha256(np.array([self.x, self.n]).tobytes()).hexdigest()[:12]

    def save_trajectory(self, rows, path, meta):
        np.savez(path, actions=rows)

    def render_video(self, rows, path):
        open(path, "wb").write(b"mp4")


def sidecar() -> None:
    import rcb_service as S
    d = tempfile.mkdtemp()
    try:
        svc = S.Service(LeakySim(), data=d)
        svc.start()

        def get(path):
            code, ctype, body = svc.handle("GET", path)
            return code, json.loads(body)

        def post(path, meta, rows):
            code, ctype, out = svc.handle("POST", path, json.dumps({**meta, "actions": rows}).encode())
            return code, (rcb1.decode(out)[0] if ctype == "application/x-rcb1" else json.loads(out))

        code, spec = get("/spec")
        check(code == 200, "sidecar /spec 200")
        clean(spec, "sidecar /spec")
        check(spec.get("robot") == "toy arm" and spec.get("task_text") == "Push the block.", "sidecar /spec keeps the robot")
        check("gl_backend" not in spec, "sidecar /spec drops gl_backend (the renderer's name)")
        check("simulator" in svc.spec, "the service keeps its own record of the simulator (never served)")
        code, st = get("/status")
        clean(st, "sidecar /status")
        code, meta = post("/submit", {"type": "joints", "video": "none"}, [[0.1, 0.0]])
        check(code == 200, f"sidecar /submit 200 ({code} {meta})")
        clean(meta, "sidecar /submit meta")
        code, err = post("/submit", {"type": "joints", "video": "none", "dt": "x"}, [[0.1, 0.0]])
        check(code == 400, f"sidecar 400 ({code})")
        clean(err, "sidecar 400")
        code, err = post("/submit", {"type": "joints", "video": "none"}, [[0.1, 1.0]])
        check(code == 500, f"sidecar 500 ({code} {err})")
        clean(err, "sidecar 500")
        check(err.get("detail") == blind.GENERIC_ERROR, f"sidecar 500 detail is generic: {err}")
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------------------------------------------------- 3. shared
def shared() -> None:
    import importlib.util
    import requests
    spec = importlib.util.spec_from_file_location("standard_selftest", os.path.join(HERE, "selftest.py"))
    T = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(T)
    c = T.Compose("blind", RCB_AGENT_END="1")
    try:
        r = c.robot()
        spec = requests.get(c.url + "/spec", timeout=30).json()
        clean(spec, "shared /spec")
        check(spec.get("robot") == "toy-3dof" and "simulator" not in spec and "physics_substeps" not in spec,
              "shared /spec: robot kept, simulator and physics_substeps dropped")
        clean(requests.get(c.url + "/status", timeout=30).json(), "shared /status")
        res = r.submit("joint_position", T.chunk(2, 0.1), dt=0.05, video="none")
        clean(res.meta, "shared /submit meta")
        resp = requests.post(c.url + "/submit", json={"type": "joint_position", "note": "raise", "video": "none",
                                                      "actions": [[0.0, 0.0, 0.0]]}, timeout=60)
        check(resp.status_code == 500, f"shared 500 ({resp.status_code})")
        err = resp.json()
        clean(err, "shared 500")
        check(err.get("detail", "").startswith(blind.GENERIC_ERROR) and "toy simulator error" not in json.dumps(err),
              f"shared 500 detail is generic: {err}")
    finally:
        c.down()


def main() -> None:
    units()
    renames()
    sidecar()
    shared()
    if fails:
        print(f"{len(fails)} failure(s)")
        sys.exit(1)
    print("blind rule: units, sidecar and shared layer clean")


if __name__ == "__main__":
    main()
