"""The I2RT YAM arm (robots/yam/yam.urdf) with a procedural fixed tool link appended at load time.

All stock links, masses and inertias and the linear_4310 gripper are kept. Tool mass/inertia are integrated into the
articulation, inverse dynamics and effort budget. No payload is ever made part of this articulation.
"""

from copy import deepcopy
from pathlib import Path
import numpy as np
import sapien
from mani_skill.agents.base_agent import BaseAgent, Keyframe
from mani_skill.agents.controllers import PDJointPosControllerConfig
from mani_skill.agents.registration import register_agent
from mani_skill.utils import sapien_utils
from panda_dynamics.props.primitives import tool_shapes
from .yam_limits import HOME, TCP_LINK, HAND_LINK, FINGER_LINKS

ASSET = Path(__file__).parent / "yam" / "yam.urdf"


@register_agent()
class YAM(BaseAgent):
    uid = "yam"
    urdf_path = str(ASSET)
    urdf_config = dict(
        _materials=dict(gripper=dict(static_friction=1.2, dynamic_friction=1.0, restitution=0.0)),
        link={n: dict(material="gripper", patch_radius=0.003, min_patch_radius=0.001) for n in FINGER_LINKS},
    )
    keyframes = dict(rest=Keyframe(qpos=np.r_[HOME, 0.04, 0.04], pose=sapien.Pose()))
    arm_joint_names = [f"joint{i}" for i in range(1, 7)]
    gripper_joint_names = ["joint7", "joint8"]
    ee_link_name = TCP_LINK

    @property
    def _controller_configs(self):
        # Only a placeholder for ManiSkill's bookkeeping: the environment disables every native drive and the
        # torque servo (constrained_controller.py) sets the joint efforts itself.
        return dict(pd_joint_pos=dict(
            arm=PDJointPosControllerConfig(self.arm_joint_names, None, None, 0.0, 0.0, 0.0, normalize_action=False),
            gripper=PDJointPosControllerConfig(self.gripper_joint_names, None, None, 0.0, 0.0, 0.0, normalize_action=False),
        ))

    def _after_init(self):
        self.tcp = sapien_utils.get_obj_by_name(self.robot.get_links(), TCP_LINK)


class TooledYAM(YAM):
    def __init__(self, *args, tool_spec=None, **kwargs):
        self.tool_spec = tool_spec
        super().__init__(*args, **kwargs)

    def _load_articulation(self, initial_pose=None):
        loader = self.scene.create_urdf_loader()
        loader.name = "yam" if self._agent_idx is None else f"yam-agent-{self._agent_idx}"
        loader.fix_root_link = True
        cfg = sapien_utils.parse_urdf_config(deepcopy(self.urdf_config))
        sapien_utils.apply_urdf_config(loader, cfg)
        builder = loader.parse(self.urdf_path)["articulation_builders"][0]
        builder.initial_pose = initial_pose
        if self.tool_spec:
            spec = self.tool_spec
            parent = next(b for b in builder.link_builders if b.name == TCP_LINK)
            link = builder.create_link_builder(parent)
            link.set_name("tool")
            link.set_joint_name("declared_tool_adapter_fixed_joint")
            link.set_joint_properties("fixed", [], spec["mount"], sapien.Pose())
            mount = spec["mount"].p
            vertical = mount[2] if abs(mount[0]) + abs(mount[1]) < 1e-8 else 0.0
            tool_shapes(link, spec["kind"], spec["half"], spec["mu"], spec["restitution"],
                        side_mount=spec["side_mount"], height=spec.get("height"), vertical_mount=vertical, mount=mount)
        self.robot = builder.build()
        self.robot_link_names = [l.name for l in self.robot.get_links()]
        if self.tool_spec:
            link = self.robot.links_map["tool"]._objs[0]
            scale = self.tool_spec["mass"] / link.mass
            link.inertia = link.inertia * scale
            link.mass = self.tool_spec["mass"]
            # The declared rigid adapter mates with the gripper housing. Exclude only this fixed assembly pair,
            # keeping fingers/object/fixture collisions enabled. Preserve every existing SRDF mask bit.
            hand = self.robot.links_map[HAND_LINK]._objs[0]
            for rb in (hand, link):
                for shape in rb.collision_shapes:
                    groups = list(shape.get_collision_groups())
                    groups[2] |= 1 << (28 + int(self._agent_idx or 0))
                    shape.set_collision_groups(groups)
