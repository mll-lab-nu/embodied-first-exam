"""Unit tests for RoboCasa joint_effort proprioception and stateless MuJoCo /kinematics."""

from __future__ import annotations

import ast
import math
import os
import sys
from pathlib import Path

import mujoco
import numpy as np

BENCH = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH / "privileged/environment"))

import casa_tool  # noqa: E402

PANDA_OMRON_XML = """
<mujoco>
  <compiler angle="radian"/>
  <worldbody>
    <body name="mobilebase0_base" pos="1.0 -0.5 0.0">
      <geom type="box" size="0.2 0.2 0.1"/>
      <joint name="mobilebase0_joint_mobile_forward" type="slide" axis="1 0 0" range="-5 5"/>
      <joint name="mobilebase0_joint_mobile_side" type="slide" axis="0 1 0" range="-5 5"/>
      <joint name="mobilebase0_joint_mobile_yaw" type="hinge" axis="0 0 1" range="-3.14 3.14"/>
      <camera name="robot0_agentview_left" pos="0.1 0.45 1.35" quat="1 0 0 0"/>
      <camera name="robot0_agentview_right" pos="0.1 -0.45 1.35" quat="1 0 0 0"/>
      <body name="robot0_link0" pos="0.0 0.0 0.65">
        <body name="l1" pos="0 0 0.333">
          <joint name="robot0_joint1" axis="0 0 1" range="-2.9 2.9"/>
          <geom type="capsule" size="0.04" fromto="0 0 0 0 0 0.1"/>
          <body name="l2" pos="0 0 0">
            <joint name="robot0_joint2" axis="0 1 0" range="-1.76 1.76"/>
            <geom type="capsule" size="0.04" fromto="0 0 0 0 0 0.316"/>
            <body name="l3" pos="0 0 0.316">
              <joint name="robot0_joint3" axis="0 0 1" range="-2.9 2.9"/>
              <geom type="capsule" size="0.04" fromto="0 0 0 0.08 0 0"/>
              <body name="l4" pos="0.0825 0 0">
                <joint name="robot0_joint4" axis="0 -1 0" range="-3.07 -0.07"/>
                <geom type="capsule" size="0.04" fromto="0 0 0 -0.08 0 0.384"/>
                <body name="l5" pos="-0.0825 0.384 0">
                  <joint name="robot0_joint5" axis="0 0 1" range="-2.9 2.9"/>
                  <geom type="capsule" size="0.04" fromto="0 0 0 0 0 0.1"/>
                  <body name="l6" pos="0 0 0">
                    <joint name="robot0_joint6" axis="0 1 0" range="-0.02 3.75"/>
                    <geom type="capsule" size="0.04" fromto="0 0 0 0.088 0 0"/>
                    <body name="l7" pos="0.088 0 0">
                      <joint name="robot0_joint7" axis="0 0 1" range="-2.9 2.9"/>
                      <geom type="capsule" size="0.04" fromto="0 0 0 0 0 0.1"/>
                      <camera name="robot0_eye_in_hand" pos="0.04 0 0.06" quat="1 0 0 0"/>
                      <site name="gripper0_right_grip_site" pos="0 0 0.107" size="0.01"/>
                      <body name="fl" pos="0 0.02 0.1">
                        <joint name="gripper0_right_finger_joint1" type="slide" axis="0 1 0" range="0 0.04"/>
                        <geom size="0.01"/>
                      </body>
                      <body name="fr" pos="0 -0.02 0.1">
                        <joint name="gripper0_right_finger_joint2" type="slide" axis="0 1 0" range="-0.04 0"/>
                        <geom size="0.01"/>
                      </body>
                    </body>
                  </body>
                </body>
              </body>
            </body>
          </body>
        </body>
      </body>
    </body>
  </worldbody>
  <actuator>
    <motor name="m1" joint="robot0_joint1" ctrlrange="-87 87"/>
    <motor name="m2" joint="robot0_joint2" ctrlrange="-87 87"/>
    <motor name="m3" joint="robot0_joint3" ctrlrange="-87 87"/>
    <motor name="m4" joint="robot0_joint4" ctrlrange="-87 87"/>
    <motor name="m5" joint="robot0_joint5" ctrlrange="-12 12"/>
    <motor name="m6" joint="robot0_joint6" ctrlrange="-12 12"/>
    <motor name="m7" joint="robot0_joint7" ctrlrange="-12 12"/>
  </actuator>
</mujoco>
"""


def _load_server_kin_helpers() -> dict:
    src = (BENCH / "sim/server_casa.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    wanted = {"_kin_vec", "_kin_pose", "_parse_kinematics"}
    ns: dict = {"np": np, "math": math}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in wanted:
            mod = ast.Module(body=[node], type_ignores=[])
            exec(compile(mod, "server_casa.py", "exec"), ns)
    assert wanted <= set(ns)
    return ns


def test_joint_effort_and_stateless_kinematics() -> None:
    m = mujoco.MjModel.from_xml_string(PANDA_OMRON_XML)
    d = mujoco.MjData(m)
    q0 = np.array([0.0, -0.35, 0.0, -2.1, 0.0, 1.85, 0.785], dtype=np.float64)
    d.qpos[0:3] = [0.25, -0.15, 0.4]
    d.qpos[3:10] = q0
    d.ctrl[:7] = [12.0, -18.0, 4.0, 28.0, -3.0, 2.5, -1.5]
    mujoco.mj_step(m, d)

    class _ModelWrap:
        _model = m

    class _DataWrap:
        _data = d

    class _SimWrap:
        model = _ModelWrap()
        data = _DataWrap()

    class _Robot:
        eef_site_id = {"right": int(m.site("gripper0_right_grip_site").id)}

    class _Env:
        sim = _SimWrap()
        robots = [_Robot()]

    sess = object.__new__(casa_tool.Session)
    sess.env = _Env()
    sess.action_dim = 12
    sess.action_names = [f"a{i}" for i in range(12)]
    sess.targets = np.zeros(12, dtype=np.float64)
    sess.camera_views = {
        c: {"camera": c} for c in ("robot0_agentview_left", "robot0_agentview_right", "robot0_eye_in_hand")
    }
    sess.proprio_layout = sess._proprio_layout()

    before = np.empty(mujoco.mj_stateSize(m, mujoco.mjtState.mjSTATE_INTEGRATION))
    mujoco.mj_getState(m, d, before, mujoco.mjtState.mjSTATE_INTEGRATION)

    eff = sess.joint_effort()
    assert eff.shape == (7,)
    assert np.allclose(eff, d.actuator_force[:7])
    assert sess.proprio_layout[-7:] == [f"joint{i}_effort" for i in range(1, 8)]
    prop = sess.proprio()
    assert len(prop) == len(sess.proprio_layout)
    assert np.allclose(prop[-7:], eff, atol=1e-4)

    kspec = sess.kinematics_spec()
    assert kspec is not None and kspec["endpoint"] == "/kinematics"
    assert kspec["ik_targets"] == ["tcp"]
    assert {"tcp", "base", "link0", "robot0_eye_in_hand"} <= set(kspec["links"])

    q_alt = np.array([0.2, -0.5, 0.1, -1.8, 0.15, 1.5, 0.3], dtype=np.float64)
    fk = sess.kinematics({
        "op": "fk",
        "q": q_alt.tolist(),
        "links": ["tcp", "base", "link0", "robot0_eye_in_hand"],
    })
    assert fk["ok"] is True and fk["frame"] == "world"
    assert set(fk["poses"]) == {"tcp", "base", "link0", "robot0_eye_in_hand"}

    ik = sess.kinematics({
        "op": "ik",
        "targets": {"tcp": fk["poses"]["tcp"]},
        "seed": q0.tolist(),
        "tol_pos_m": 0.005,
        "tol_rot_rad": 0.05,
        "max_iters": 400,
    })
    assert ik["ok"] is True, ik
    assert ik["error"]["tcp"]["pos_m"] <= 0.005
    assert ik["error"]["tcp"]["rot_rad"] <= 0.05

    after = np.empty_like(before)
    mujoco.mj_getState(m, d, after, mujoco.mjtState.mjSTATE_INTEGRATION)
    assert np.array_equal(before, after), "kinematics must be stateless"

    # Server request parser contract checks (identical to PR #616 rcb_service._parse_kinematics).
    helpers = _load_server_kin_helpers()
    parse_kin = helpers["_parse_kinematics"]
    req_fk = parse_kin({"op": "fk", "q": q0.tolist(), "links": ["tcp", "base"]}, kspec)
    assert req_fk["op"] == "fk" and req_fk["links"] == ["tcp", "base"]
    req_ik = parse_kin({"op": "ik", "targets": {"tcp": fk["poses"]["tcp"]}}, kspec)
    assert req_ik["op"] == "ik" and req_ik["seed"] is None

    for bad in (
        {"op": "bad"},
        {"op": "fk", "q": [0.0] * 6},
        {"op": "fk", "q": q0.tolist(), "links": ["unknown_link"]},
        {"op": "ik", "targets": {"tcp": [0, 0, 0, 0, 0, 0, 0]}},
        {"op": "ik", "targets": {"bad_frame": fk["poses"]["tcp"]}},
    ):
        try:
            parse_kin(bad, kspec)
        except ValueError:
            pass
        else:
            raise AssertionError(f"expected ValueError for {bad}")

    print("OK robocasa kinematics + joint_effort tests passed")


if __name__ == "__main__":
    os.environ.setdefault("MUJOCO_GL", "egl")
    test_joint_effort_and_stateless_kinematics()
