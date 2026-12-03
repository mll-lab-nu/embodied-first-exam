"""I2RT YAM dual-arm joint groups, native finger rails, home positions and tool frame.

Model: MuJoCo Menagerie i2rt_yam/yam_linear_4310.xml (robots/i2rt_yam/yam_bimanual.xml: two prefixed copies).
Numbers come from config/profiles/robot_control_configs/yam.yaml, where each one cites its source.
"""

from topogym.robot.description import JointGroup, RobotDescription, GraspDescription

# The tool centre point in <side>/link_6 coordinates. link_6 +z is the gripper's approach axis (flange -> fingertips)
# and the fingers slide along link_6 x. 0.130 m along the approach axis: the pandadyn port's yam_tcp
# (images/pandadyn/panda_dynamics/robots/yam/yam.urdf, yam_tcp_joint), which in link_6 coordinates is
# (0, 0, 0.1303) with the orientation below (runs/sanity/fk_compare.json). The pad boxes span z 0.128 .. 0.1444
# (centres at 0.1362), so the TCP lies between the pads, 6.2 mm behind their centres.
TCP_POSITION_IN_HAND_M = (0., 0., 0.130)
# TCP +z = approach direction, TCP +y = finger closing axis (left pad at -y, right pad at +y): a +90 deg yaw of link_6.
TCP_ORIENTATION_IN_HAND_WXYZ = (0.7071067811865476, 0., 0., 0.7071067811865476)


def describe(config):
    groups = []
    for side in ("left", "right"):
        arm = tuple(f"{side}/{n}" for n in config.robot.arm_joint_names)
        fingers = tuple(f"{side}/{n}" for n in config.robot.finger_joint_names)
        groups.append(
            JointGroup(
                side,
                arm,
                fingers,
                # One drive on the left finger; the MJCF's joint equality makes the right finger follow.
                fingers[:1],
                f"{side}/{config.robot.ee_link}",
                tuple(map(tuple, config.robot.arm_joint_limits)),
                "gripper_position_m",
                (float(config.gripper.closed_qpos), float(config.gripper.open_qpos)),
                tuple(config.home[side]),
                tuple(config.controller.kp),
                tuple(config.controller.kv),
                tuple(config.controller.force_limit),
                tcp_position_in_hand_m=TCP_POSITION_IN_HAND_M,
                tcp_orientation_in_hand_wxyz=TCP_ORIENTATION_IN_HAND_WXYZ,
                # The two opposing links are the pad bodies (the gripping surfaces, as the Robotiq's pads): a grasp is
                # both pads on the same body, and the opening is the gap between the two pad faces. The finger bodies
                # (rails, struts) and the wrist camera count as gripper parts through contact_root_link.
                grasp=GraspDescription((f"{side}/left_pad", f"{side}/right_pad"),
                    float(config.gripper.open_qpos), float(config.gripper.closed_qpos),
                    contact_root_link=f"{side}/{config.robot.ee_link}"),
            )
        )
    return RobotDescription("yam", tuple(groups))
