"""Pick up the glass envelope and tighten the cap with a series of wrist turns."""

import numpy as np
import torch
from scipy.spatial.transform import Rotation

UP = np.array([0.0, 0.0, 1.0])
OPEN = 0.04
HOLD = 0.004


def limit(vector, maximum):
    return vector * min(1.0, maximum / max(np.linalg.norm(vector), 1e-10))


def pose(state):
    values = state.detach().cpu().numpy()
    return values[:3], Rotation.from_quat(values[[4, 5, 6, 3]])


class Arm:
    def __init__(self, env):
        self.env = env
        self.robot = env.robot.articulation
        self.hand_index = self.robot.body_names.index("panda_hand")
        self.bulb = env.scene.bulbs[0]
        socket_position = env.scene.sockets[0].data.root_pos_w[0]
        self.device = socket_position.device
        self.socket = socket_position.cpu().numpy()
        self.bias = np.zeros(6)
        self.previous_delta = np.zeros(6)

    def bulb_pose(self):
        return pose(self.bulb.data.root_state_w[0])

    def hand_pose(self):
        return pose(self.robot.data.body_state_w[0, self.hand_index])

    def command(self, target, orientation, opening):
        hand, rotation = self.hand_pose()
        translation = target - hand
        turn = (orientation * rotation.inv()).as_rotvec()

        # Integral feedback compensates sustained tracking error under load.
        self.bias[:3] = limit(self.bias[:3] + limit(translation, 0.03) * 0.1, 0.22)
        self.bias[3:] = limit(self.bias[3:] + limit(turn, 0.12) * 0.06, 1.0)
        delta = np.r_[
            (limit(translation, 0.065) * 1.7 + self.bias[:3]) / 0.02,
            (limit(turn, 0.6) * 1.9 + self.bias[3:]) / 0.097,
        ]
        # Account for the controller's 0.2 EMA when latching a new pose delta.
        action = np.r_[5 * delta - 4 * self.previous_delta, opening, opening]
        self.previous_delta = delta
        self.env.step(torch.tensor(action, dtype=torch.float32, device=self.device).reshape(1, 8))
        return np.linalg.norm(translation), np.linalg.norm(turn)

    def move(self, target, orientation, opening, steps):
        settled = 0
        for _ in range(steps):
            distance, angle = self.command(target, orientation, opening)
            settled = settled + 1 if distance < 0.002 and angle < 0.035 else 0
            if settled >= 4:
                break

    def hold(self, target, orientation, opening, steps):
        for _ in range(steps):
            self.command(target, orientation, opening)

    def run(self):
        hand, rotation = self.hand_pose()
        self.hold(hand, rotation, OPEN, 15)

        # Match the incline of the resting bulb, with the pads at its widest point.
        bulb, orientation = self.bulb_pose()
        axis = orientation.apply(UP)
        jaw_axis = np.cross(UP, axis)
        jaw_axis /= np.linalg.norm(jaw_axis)
        approach = -axis
        grasp = Rotation.from_matrix(
            np.column_stack([np.cross(jaw_axis, approach), jaw_axis, approach])
        )
        glass_center = bulb + 0.059 * axis
        hand = glass_center - 0.102 * approach
        self.move(hand + 0.13 * UP, grasp, OPEN, 110)
        self.move(hand + 0.035 * UP, grasp, OPEN, 65)
        self.move(hand, grasp, OPEN, 65)
        self.hold(hand, grasp, HOLD, 24)
        self.move(hand + 0.16 * UP, grasp, HOLD, 90)

        _, orientation = self.bulb_pose()
        axis = orientation.apply(UP)
        cross = np.cross(axis, UP)
        angle = np.arccos(np.clip(axis @ UP, -1, 1))
        swing = Rotation.from_rotvec(cross / max(1e-8, np.linalg.norm(cross)) * angle)
        upright = swing * self.hand_pose()[1]
        self.move(self.socket + 0.30 * UP, upright, HOLD, 130)

        # Register the screw axis to the socket using the measured bulb pose.
        for height in (0.10, 0.055, 0.039, 0.032):
            for _ in range(75):
                bulb, orientation = self.bulb_pose()
                hand, rotation = self.hand_pose()
                axis = orientation.apply(UP)
                correction = Rotation.from_rotvec(np.cross(axis, UP))
                error = self.socket + height * UP - bulb
                self.command(hand + limit(error, 0.035), correction * rotation, HOLD)
                if np.linalg.norm(error) < 0.0018 and axis[2] > 0.998:
                    break
        self.thread()

    def thread(self):
        length = self.hand_pose()[0][2] - self.bulb_pose()[0][2]
        down = Rotation.from_euler("x", np.pi)
        for _ in range(12):
            hand, rotation = self.hand_pose()
            bulb, orientation = self.bulb_pose()
            offset = hand - bulb
            upright = Rotation.from_rotvec(np.cross(orientation.apply(UP), UP)) * rotation
            start_yaw = rotation.as_euler("ZYX")[0]

            for step in range(210):
                if self.env.scene.success().item():
                    return
                bulb, _ = self.bulb_pose()
                yaw = max(-2.15, start_yaw - 0.05 * step)
                goal = Rotation.from_rotvec((yaw - start_yaw) * UP) * upright

                # Orbit the wrist around the screw axis, allowing for an off-center
                # grasp. Follow the descending cap with 0.5 mm of preload.
                actual_yaw = self.hand_pose()[1].as_euler("ZYX")[0]
                orbit = Rotation.from_rotvec((actual_yaw - start_yaw) * UP)
                target = self.socket + orbit.apply(offset)
                target[2] += np.clip(bulb[2], 0.025, 0.034) - 0.0005
                self.bias[2] = 0.0
                self.command(target, goal, 0.003)
                if yaw <= -2.15 and abs(self.hand_pose()[1].as_euler("ZYX")[0] - yaw) < 0.10:
                    break

            if self.env.scene.success().item():
                return

            # The threads support the bulb while the open fingers lift and unwind.
            hand, rotation = self.hand_pose()
            self.hold(hand, rotation, OPEN, 18)
            bulb, _ = self.bulb_pose()
            hand = np.array([bulb[0], bulb[1], length + bulb[2] + 0.002], dtype=hand.dtype)
            clear = hand + 0.025 * UP
            self.move(clear, rotation, OPEN, 45)
            released_yaw = self.hand_pose()[1].as_euler("ZYX")[0]
            for step in range(85):
                yaw = min(1.8, released_yaw + 0.065 * step)
                goal = Rotation.from_rotvec(yaw * UP) * down
                self.command(clear, goal, OPEN)
            self.move(hand, goal, OPEN, 50)
            self.hold(hand, goal, 0.003, 25)


def solve(env) -> None:
    Arm(env).run()
