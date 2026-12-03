"""I2RT YAM (6 DOF, linear_4310 gripper) ceilings; SI units, arm joint order joint1..6.

Positions: the i2rt URDF (robots/yam/yam.urdf). Torque: the DM motors' MIT-mode torque range, as the i2rt driver and
YAMLab's actuator config use it (DM4340 on joints 1-3: 28 N m, DM4310 on joints 4-6: 10 N m). Speed: DM4340 no-load
speed 52.5 rpm (5.5 rad/s), DM4310 rated speed 120 rpm (12.5 rad/s). Acceleration / jerk / torque-rate ceilings are
engineering envelopes for the servo below those torques.
"""

import numpy as np

N_ARM = 6
LOWER = np.array([-2.61799, 0.0, 0.0, -1.69297, -1.5708, -2.0944])
UPPER = np.array([3.14159, 3.66519, 3.14159, 1.5708, 1.5708, 2.0944])
VELOCITY = np.array([5.5] * 3 + [12.5] * 3)
ACCELERATION = np.array([15.0] * 3 + [30.0] * 3)
JERK = np.array([5000.0] * 3 + [10000.0] * 3)
TORQUE = np.array([28.0] * 3 + [10.0] * 3)
TORQUE_RATE = np.array([600.0] * 3 + [300.0] * 3)
# linear_4310 gripper: each finger travels 0 (closed) .. 0.04695 m (open); aperture = sum of the two.
FINGER_TRAVEL = 0.04695
APERTURE_MAX = 2 * FINGER_TRAVEL
FINGER_SPEED = 0.1
FINGER_FORCE = 15.0
CART_SPEED, CART_OMEGA = 1.7, 2.5
CART_ACCELERATION, CART_ALPHA = 13.0, 25.0
# A folded, elbow-up start every reset begins from (IK then moves it to the task's start pose).
HOME = np.array([0.0, 1.0, 1.0, 0.0, 0.0, 0.0])
TCP_LINK = "yam_tcp"
HAND_LINK = "gripper"
FINGER_LINKS = ("yam_leftfinger", "yam_rightfinger")
