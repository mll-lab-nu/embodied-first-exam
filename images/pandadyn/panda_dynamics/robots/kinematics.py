"""Native SAPIEN Pinocchio IK with bounded numerical fallback; no scene writes.

The YAM has six joints, so a full TCP pose fixes the arm up to its discrete branches: several seeds (elbow up, wrist
flipped) are tried and the legal solution nearest to the current configuration wins.
"""

import numpy as np
import sapien
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation
from .yam_limits import LOWER, UPPER, N_ARM, TCP_LINK

SEEDS = (
    (0.0, 1.0, 1.0, 0.0, 0.0, 0.0),
    (0.0, 1.6, 1.2, 0.4, 0.0, 0.0),
    (0.0, 2.2, 1.6, 0.9, 0.0, 0.0),
    (0.0, 1.2, 0.5, -0.6, 0.0, 0.0),
    (0.0, 2.6, 2.4, 1.2, 0.0, 0.0),
    (0.0, 2.4, 2.3, -1.1, 0.0, 0.0),
    (0.0, 3.0, 2.6, -0.9, 0.0, 0.0),
    (0.0, 2.0, 1.4, -0.4, 0.0, 0.0),
)


class Kinematics:
    def __init__(self, articulation, tcp_name=TCP_LINK):
        self.robot = articulation
        self.pin = articulation.create_pinocchio_model()
        self.index = next(
            i for i, l in enumerate(articulation.links) if l.entity.name == tcp_name
        )

    def _wrap(self, result, q):
        for i in range(N_ARM):
            legal = [
                result[i] + 2 * np.pi * k
                for k in range(-2, 3)
                if LOWER[i] <= result[i] + 2 * np.pi * k <= UPPER[i]
            ]
            if legal:
                result[i] = min(legal, key=lambda a: abs(a - q[i]))
        return result

    def solve(self, target: sapien.Pose, initial=None) -> np.ndarray:
        q = self.robot.qpos.copy() if initial is None else np.asarray(initial).copy()
        local = self.robot.pose.inv() * target
        mask = np.array([1] * N_ARM + [0] * 2)
        seeds = [q] + [np.r_[np.array(s), q[N_ARM:]] for s in SEEDS]
        best = None
        for k, seed in enumerate(seeds):
            seed = seed.copy()
            seed[0] = q[0] if k else seed[0]
            result, success, error = self.pin.compute_inverse_kinematics(
                self.index, local, initial_qpos=seed, active_qmask=mask, max_iterations=500
            )
            result = self._wrap(result, q)
            if (
                np.linalg.norm(error) < 0.0015
                and np.all(result[:N_ARM] >= LOWER)
                and np.all(result[:N_ARM] <= UPPER)
            ):
                cost = np.linalg.norm(result[:N_ARM] - q[:N_ARM])
                if best is None or cost < best[0]:
                    best = (cost, result)
                if k == 0:
                    break
        if best is not None:
            return best[1]
        target_matrix = local.to_transformation_matrix()

        def residual(arm):
            candidate = np.r_[arm, q[N_ARM:]]
            self.pin.compute_forward_kinematics(candidate)
            current = self.pin.get_link_pose(self.index).to_transformation_matrix()
            rotation = Rotation.from_matrix(
                target_matrix[:3, :3] @ current[:3, :3].T
            ).as_rotvec()
            return np.r_[
                5 * (current[:3, 3] - target_matrix[:3, 3]),
                rotation,
                0.0002 * (arm - q[:N_ARM]),
            ]

        tries = [np.clip(q[:N_ARM], LOWER + 0.005, UPPER - 0.005)] + [
            np.clip(np.array(s), LOWER + 0.005, UPPER - 0.005) for s in SEEDS
        ]
        best = None
        for start in tries:
            result = least_squares(
                residual, start, bounds=(LOWER + 0.001, UPPER - 0.001), diff_step=1e-4, max_nfev=120
            )
            error = residual(result.x)
            score = np.linalg.norm(error[:3]) / 5 + np.linalg.norm(error[3:6])
            if best is None or score < best[0]:
                best = (score, result.x, error)
            if np.linalg.norm(error[:3]) / 5 <= 0.0015 and np.linalg.norm(error[3:6]) <= 0.005:
                break
        _, x, error = best
        if np.linalg.norm(error[:3]) / 5 > 0.0015 or np.linalg.norm(error[3:6]) > 0.005:
            raise ValueError(
                f"Unreachable constrained TCP pose {target.p}: position residual {np.linalg.norm(error[:3]) / 5:.6f} m, orientation {np.linalg.norm(error[3:6]):.6f} rad"
            )
        return np.r_[x, q[N_ARM:]]
