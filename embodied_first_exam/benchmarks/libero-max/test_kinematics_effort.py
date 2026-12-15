"""Unit tests for LIBERO-MAX joint_effort proprioception and stateless MuJoCo /kinematics."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import mujoco
import numpy as np

BENCH = Path(__file__).resolve().parent
sys.path.insert(0, str(BENCH / "privileged/environment"))
sys.path.insert(0, str(BENCH / "sim"))
sys.path.insert(0, str(BENCH.parents[1] / "standard"))
sys.path.insert(0, str(BENCH.parents[1] / "standard/sidecar"))

import lmx_tool  # noqa: E402
import server as lmx_server  # noqa: E402

PANDA_XML = """
<mujoco>
  <compiler angle="radian"/>
  <worldbody>
    <body name="robot0_base" pos="0 0 0">
      <camera name="agentview" pos="0.9 0 1.2" quat="1 0 0 0"/>
      <body name="l1" pos="0 0 0.333">
        <joint name="j1" axis="0 0 1" range="-2.9 2.9"/>
        <geom type="capsule" size="0.04" fromto="0 0 0 0 0 0.1"/>
        <body name="l2" pos="0 0 0">
          <joint name="j2" axis="0 1 0" range="-1.76 1.76"/>
          <geom type="capsule" size="0.04" fromto="0 0 0 0 0 0.316"/>
          <body name="l3" pos="0 0 0.316">
            <joint name="j3" axis="0 0 1" range="-2.9 2.9"/>
            <geom type="capsule" size="0.04" fromto="0 0 0 0.08 0 0"/>
            <body name="l4" pos="0.0825 0 0">
              <joint name="j4" axis="0 -1 0" range="-3.07 -0.07"/>
              <geom type="capsule" size="0.04" fromto="0 0 0 -0.08 0 0.384"/>
              <body name="l5" pos="-0.0825 0.384 0">
                <joint name="j5" axis="0 0 1" range="-2.9 2.9"/>
                <geom type="capsule" size="0.04" fromto="0 0 0 0 0 0.1"/>
                <body name="l6" pos="0 0 0">
                  <joint name="j6" axis="0 1 0" range="-0.02 3.75"/>
                  <geom type="capsule" size="0.04" fromto="0 0 0 0.088 0 0"/>
                  <body name="l7" pos="0.088 0 0">
                    <joint name="j7" axis="0 0 1" range="-2.9 2.9"/>
                    <geom type="capsule" size="0.04" fromto="0 0 0 0 0 0.1"/>
                    <camera name="robot0_eye_in_hand" pos="0.04 0 0.06" quat="1 0 0 0"/>
                    <site name="grip_site" pos="0 0 0.107" size="0.01"/>
                    <body name="fl" pos="0 0.02 0.1"><joint name="f1" type="slide" axis="0 1 0" range="0 0.04"/><geom size="0.01"/></body>
                    <body name="fr" pos="0 -0.02 0.1"><joint name="f2" type="slide" axis="0 1 0" range="-0.04 0"/><geom size="0.01"/></body>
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
    <motor name="m1" joint="j1" ctrlrange="-87 87"/>
    <motor name="m2" joint="j2" ctrlrange="-87 87"/>
    <motor name="m3" joint="j3" ctrlrange="-87 87"/>
    <motor name="m4" joint="j4" ctrlrange="-87 87"/>
    <motor name="m5" joint="j5" ctrlrange="-12 12"/>
    <motor name="m6" joint="j6" ctrlrange="-12 12"/>
    <motor name="m7" joint="j7" ctrlrange="-12 12"/>
  </actuator>
</mujoco>
"""


def test_joint_effort_and_stateless_kinematics() -> None:
    m = mujoco.MjModel.from_xml_string(PANDA_XML)
    d = mujoco.MjData(m)
    q0 = np.array([0.0, -0.35, 0.0, -2.1, 0.0, 1.85, 0.785], dtype=np.float64)
    d.qpos[:7] = q0
    d.ctrl[:7] = [10.0, -20.0, 5.0, 30.0, -4.0, 2.0, 1.0]
    mujoco.mj_step(m, d)

    class _ModelWrap:
        _model = m

    class _DataWrap:
        _data = d
        qpos = d.qpos
        qvel = d.qvel

    class _SimWrap:
        model = _ModelWrap()
        data = _DataWrap()

    class _Robot:
        _ref_joint_pos_indexes = list(range(7))
        _ref_joint_vel_indexes = list(range(7))
        _ref_joint_indexes = list(range(7))
        _ref_joint_actuator_indexes = list(range(7))
        _ref_gripper_joint_pos_indexes = [7, 8]
        eef_site_id = int(m.site("grip_site").id)

    class _Env:
        robots = [_Robot()]

        def _get_observations(self):
            mat9 = np.asarray(d.site_xmat[m.site("grip_site").id]).reshape(9)
            q = np.zeros(4)
            mujoco.mju_mat2Quat(q, mat9)
            return {
                "robot0_eef_pos": d.site_xpos[m.site("grip_site").id].copy(),
                "robot0_eef_quat": np.array([q[1], q[2], q[3], q[0]]),
            }

    sess = object.__new__(lmx_tool.Session)
    sess.sim = _SimWrap()
    sess.env = _Env()
    sess.targets = np.zeros(7, dtype=np.float64)

    before_sha = lmx_tool._integration_sha(sess.sim)
    eff = sess.joint_effort()
    assert eff.shape == (7,)
    assert np.allclose(eff, d.actuator_force[:7])
    prop = sess.proprio()
    assert prop.shape == (37,)
    assert np.allclose(prop[-7:], eff, atol=1e-4)

    kspec = sess.kinematics_spec()
    assert kspec["endpoint"] == "/kinematics"
    assert kspec["ik_targets"] == ["tcp"]

    q_alt = np.array([0.2, -0.5, 0.1, -1.8, 0.15, 1.5, 0.3], dtype=np.float64)
    fk = sess.kinematics({"op": "fk", "q": q_alt.tolist(), "links": ["tcp", "wrist", "agentview"]})
    assert fk["ok"] is True
    target_tcp = fk["poses"]["tcp"]
    ik = sess.kinematics({
        "op": "ik", "targets": {"tcp": target_tcp}, "seed": q0.tolist(),
        "tol_pos_m": 0.005, "tol_rot_rad": 0.05, "max_iters": 400,
    })
    assert ik["ok"] is True, ik
    assert ik["error"]["tcp"]["pos_m"] <= 0.005
    assert ik["error"]["tcp"]["rot_rad"] <= 0.05
    assert lmx_tool._integration_sha(sess.sim) == before_sha, "kinematics must be stateless"

    # Server layout alignment check
    adapter = object.__new__(lmx_server.LiberoMax)
    adapter.proprio_layout = (
        ["eef_x", "eef_y", "eef_z", "eef_qw", "eef_qx", "eef_qy", "eef_qz", "finger_left", "finger_right"]
        + [f"joint{i}_pos" for i in range(1, 8)]
        + [f"joint{i}_vel" for i in range(1, 8)]
        + [f"cmd_{a}" for a in lmx_tool.ACTION_NAMES]
        + [f"joint{i}_effort" for i in range(1, 8)]
    )
    adapter.s = sess
    assert len(adapter.proprio_layout) == 37
    assert len(adapter.proprio()) == len(adapter.proprio_layout)
    print("OK libero-max kinematics + joint_effort tests passed")


if __name__ == "__main__":
    os.environ.setdefault("MUJOCO_GL", "egl")
    test_joint_effort_and_stateless_kinematics()
