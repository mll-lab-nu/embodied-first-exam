"""Unit tests for RoboTwin-2 stateless bimanual /kinematics over SAPIEN PinocchioModel."""

from __future__ import annotations

import ast
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

BENCH = Path(__file__).resolve().parent


def _load_kinematics_symbols() -> dict:
    src = (BENCH / "sim/server.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    wanted = {
        "_quat_to_mat",
        "_mat_to_quat",
        "_mat_to_rotvec",
        "_pose7_to_mat",
        "_sapien_pose_to_mat",
        "_mat_to_pose7",
        "_kin_vec",
        "_kin_pose",
        "_parse_kinematics",
        "_BimanualKinematics",
    }
    ns: dict = {"np": np, "math": math}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name in wanted:
            mod = ast.Module(body=[node], type_ignores=[])
            exec(compile(mod, "server.py", "exec"), ns)
    assert wanted <= set(ns)
    return ns


@dataclass
class _Pose:
    p: np.ndarray
    q: np.ndarray


def _rot_axis(axis: np.ndarray, theta: float) -> np.ndarray:
    a = np.asarray(axis, dtype=np.float64)
    a = a / np.linalg.norm(a)
    c, s, ic = math.cos(theta), math.sin(theta), 1.0 - math.cos(theta)
    kx, ky, kz = a
    return np.array([
        [c + kx * kx * ic, kx * ky * ic - kz * s, kx * kz * ic + ky * s],
        [ky * kx * ic + kz * s, c + ky * ky * ic, ky * kz * ic - kx * s],
        [kz * kx * ic - ky * s, kz * ky * ic + kx * s, c + kz * kz * ic],
    ], dtype=np.float64)


class _FakePinocchioArm:
    """Analytical 6-DoF serial arm implementing SAPIEN's PinocchioModel FK + spatial Jacobian interface."""

    JOINTS = (
        (np.array([0.0, 0.0, 0.08]), np.array([0.0, 0.0, 1.0])),
        (np.array([0.0, 0.0, 0.06]), np.array([0.0, 1.0, 0.0])),
        (np.array([0.26, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])),
        (np.array([0.26, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])),
        (np.array([0.06, 0.0, 0.0]), np.array([0.0, 0.0, 1.0])),
        (np.array([0.05, 0.0, 0.0]), np.array([1.0, 0.0, 0.0])),
    )

    def __init__(self, mat_to_quat) -> None:
        self._mat_to_quat = mat_to_quat
        self._frames: list[np.ndarray] = []
        self._jac = np.zeros((6, 7), dtype=np.float64)

    def compute_forward_kinematics(self, qpos: np.ndarray) -> None:
        cur = np.eye(4, dtype=np.float64)
        frames = [cur.copy()]
        for j, (xyz, axis) in enumerate(self.JOINTS):
            step = np.eye(4, dtype=np.float64)
            step[:3, 3] = xyz
            step[:3, :3] = _rot_axis(axis, float(qpos[j]))
            cur = cur @ step
            frames.append(cur.copy())
        self._frames = frames

    def get_link_pose(self, link_idx: int) -> _Pose:
        m = self._frames[link_idx]
        return _Pose(p=m[:3, 3].copy(), q=self._mat_to_quat(m[:3, :3]).copy())

    def compute_full_jacobian(self, qpos: np.ndarray) -> None:
        self.compute_forward_kinematics(qpos)
        tip = self._frames[-1][:3, 3]
        jac = np.zeros((6, 7), dtype=np.float64)
        for j, (_, axis) in enumerate(self.JOINTS):
            fj = self._frames[j + 1]
            ax_w = fj[:3, :3] @ axis
            jac[:3, j] = np.cross(ax_w, tip - fj[:3, 3])
            jac[3:, j] = ax_w
        self._jac = jac

    def get_link_jacobian(self, link_idx: int, local: bool = False) -> np.ndarray:
        assert not local and link_idx == 6
        return self._jac.copy()


class _FakeLink:
    def __init__(self, name: str) -> None:
        self._name = name

    def get_name(self) -> str:
        return self._name


class _FakeJoint:
    def __init__(self, name: str) -> None:
        self._name = name


class _FakeEntity:
    def __init__(self, pref: str, root_pose: _Pose, q_init: np.ndarray, mat_to_quat) -> None:
        self._pref = pref
        self._root_pose = root_pose
        self._qpos = np.asarray(q_init, dtype=np.float64).copy()
        self._mat_to_quat = mat_to_quat
        self._joints = [_FakeJoint(f"{pref}_joint{i}") for i in range(1, 7)] + [_FakeJoint(f"{pref}_finger")]
        self._links = [_FakeLink(f"{pref}_base")] + [_FakeLink(f"{pref}_link{i}") for i in range(1, 7)]

    def create_pinocchio_model(self) -> _FakePinocchioArm:
        return _FakePinocchioArm(self._mat_to_quat)

    def get_active_joints(self) -> list[_FakeJoint]:
        return self._joints

    def get_links(self) -> list[_FakeLink]:
        return self._links

    def get_qpos(self) -> np.ndarray:
        return self._qpos.copy()

    def get_pose(self) -> _Pose:
        return self._root_pose


def test_bimanual_stateless_kinematics_and_parser() -> None:
    sym = _load_kinematics_symbols()
    mat_to_quat = sym["_mat_to_quat"]
    mat_to_pose7 = sym["_mat_to_pose7"]
    sapien_pose_to_mat = sym["_sapien_pose_to_mat"]
    parse_kin = sym["_parse_kinematics"]
    BimanualKinematics = sym["_BimanualKinematics"]

    q_l0 = np.array([0.1, 0.5, 0.7, -0.6, 0.2, 0.0, 0.03], dtype=np.float64)
    q_r0 = np.array([-0.1, 0.5, 0.7, -0.6, -0.2, 0.0, 0.03], dtype=np.float64)
    yaw_q = mat_to_quat(_rot_axis(np.array([0.0, 0.0, 1.0]), math.pi / 2.0))
    left_ent = _FakeEntity("fl", _Pose(np.array([-0.30, -0.42, 0.78]), yaw_q), q_l0, mat_to_quat)
    right_ent = _FakeEntity("fr", _Pose(np.array([0.30, -0.42, 0.78]), yaw_q), q_r0, mat_to_quat)

    def _live_ee_and_tcp(ent: _FakeEntity) -> tuple[list[float], list[float]]:
        pm = ent.create_pinocchio_model()
        pm.compute_forward_kinematics(ent.get_qpos())
        l6_w = sapien_pose_to_mat(ent.get_pose()) @ sapien_pose_to_mat(pm.get_link_pose(6))
        tcp_off = np.eye(4, dtype=np.float64)
        tcp_off[0, 3] = 0.12
        return mat_to_pose7(l6_w), mat_to_pose7(l6_w @ tcp_off)

    l_ee0, l_tcp0 = _live_ee_and_tcp(left_ent)
    r_ee0, r_tcp0 = _live_ee_and_tcp(right_ent)

    class _FakeRobot:
        left_entity = left_ent
        right_entity = right_ent
        left_arm_joints = left_ent.get_active_joints()[:6]
        right_arm_joints = right_ent.get_active_joints()[:6]
        left_ee = left_ent.get_links()[-1]
        right_ee = right_ent.get_links()[-1]

        def get_left_tcp_pose(self) -> list[float]:
            return l_tcp0

        def get_right_tcp_pose(self) -> list[float]:
            return r_tcp0

    class _FakeEnv:
        def get_arm_pose(self, side: str) -> list[float]:
            return l_ee0 if side == "left" else r_ee0

    arm_io = {
        "left": (left_ent, list(range(6)), 6, None, (0.0, 0.045)),
        "right": (right_ent, list(range(6)), 6, None, (0.0, 0.045)),
    }
    lim_arr = np.tile(np.array([[-3.1, 3.1], [-0.2, 3.1], [0.0, 3.1], [-1.75, 1.75], [-1.52, 1.52], [-3.1, 3.1]]), (2, 1))
    joint_names = [f"fl_joint{i}" for i in range(1, 7)] + [f"fr_joint{i}" for i in range(1, 7)]

    kin = BimanualKinematics.from_robot(_FakeRobot(), _FakeEnv(), arm_io, lim_arr, joint_names)
    kspec = kin.spec()
    assert kspec["endpoint"] == "/kinematics"
    assert len(kspec["joint_names"]) == 12
    assert kspec["ik_targets"] == ["left_link6", "right_link6", "left_tcp", "right_tcp"]

    # FK at perturbed joints for both link6 and tcp frames.
    q_target = np.array([0.25, 0.65, 0.85, -0.75, 0.35, 0.2, -0.2, 0.6, 0.8, -0.7, -0.3, -0.15], dtype=np.float64)
    fk = kin.run(parse_kin({"op": "fk", "q": q_target.tolist()}, kspec))
    assert fk["ok"] is True and fk["frame"] == "world"
    assert set(fk["poses"]) == {"left_link6", "right_link6", "left_tcp", "right_tcp"}

    # Dual-arm IK targeting left_link6 and right_tcp simultaneously.
    ik_req = parse_kin(
        {
            "op": "ik",
            "targets": {"left_link6": fk["poses"]["left_link6"], "right_tcp": fk["poses"]["right_tcp"]},
            "tol_pos_m": 0.005,
            "tol_rot_rad": 0.05,
            "max_iters": 400,
        },
        kspec,
    )
    ik = kin.run(ik_req)
    assert ik["ok"] is True, ik
    assert ik["error"]["left_link6"]["pos_m"] <= 0.005
    assert ik["error"]["left_link6"]["rot_rad"] <= 0.05
    assert ik["error"]["right_tcp"]["pos_m"] <= 0.005
    assert ik["error"]["right_tcp"]["rot_rad"] <= 0.05

    # Live articulations must remain untouched (100% stateless).
    assert np.array_equal(left_ent.get_qpos(), q_l0)
    assert np.array_equal(right_ent.get_qpos(), q_r0)

    # Parser validation checks.
    for bad in (
        {"op": "bad"},
        {"op": "fk", "q": [0.0] * 7},
        {"op": "fk", "q": q_target.tolist(), "links": ["unknown"]},
        {"op": "ik", "targets": {"left_link6": [0, 0, 0, 0, 0, 0, 0]}},
        {"op": "ik", "targets": {"bad_arm": fk["poses"]["left_link6"]}},
    ):
        try:
            parse_kin(bad, kspec)
        except ValueError:
            pass
        else:
            raise AssertionError(f"expected ValueError for {bad}")

    print("OK robotwin-2 kinematics tests passed")


if __name__ == "__main__":
    test_bimanual_stateless_kinematics_and_parser()
