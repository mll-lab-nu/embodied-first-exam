import numpy as np
from panda_dynamics.base_env import PandaDynamicEnv
from panda_dynamics.robots.arm import ArmSetup
from panda_dynamics.props.primitives import box, set_initial, position, velocity, body, material, finish
from panda_dynamics.props.fixtures import single_axis, DrivenFixture
from panda_dynamics.props.mechanisms import gravity_channel, quat_xyz
from panda_dynamics.tasks.predicates import supported


def rolling_cylinder(scene, mass):
    """76 x 38 mm spherocylinder with physical hemispherical end caps.

    PhysX's finite-sided cylinder hull can rest on a facet on a shallow guide.
    This declared rounded-end prop uses an analytic capsule collision, matching
    its visual shape and integrated inertia; it is still a long-axis rigid body.
    """
    b=scene.create_actor_builder()
    b.add_capsule_collision(radius=.019,half_length=.019,material=material(.35,.05))
    b.add_capsule_visual(radius=.019,half_length=.019,material=[.94,.39,.10,1])
    return finish(b,"cylinder",[0,0,.2],mass=mass)


class ShortStrokeFixture(DrivenFixture):
    """The same driven slider, oscillating with a shorter stroke that fits a YAM workspace
    (a crank / linear-actuator table with +-AMPLITUDE travel; only the motor target changes)."""
    AMPLITUDE = 0.08

    def step(self, time, dt):
        if not self.enabled:
            return
        frequency = self.speed / self.AMPLITUDE
        self.target = self.phase + self.AMPLITUDE * np.sin(frequency * time)
        velocity_target = self.speed * np.cos(frequency * time)
        target = self.drive_target()
        self.joint.set_drive_target(target)
        self.joint.set_drive_velocity_target(velocity_target)
        effort = np.clip(
            self.kp * (target - self.q) + self.kd * (velocity_target - self.v),
            -self.force,
            self.force,
        )
        self.work += float(effort * self.v * dt)


# YAM layout: the arm stands on a 10 cm riser block clamped to the table; all stations lie within ~0.45 m of it.
ARM_BASE = (-0.30, -0.05, 0.15)
LANE_Y = 0.05            # source lane centre line (world y)
LANE_X = (-0.18, 0.02)   # source lane x extent; the cylinder rolls +x and drops off at LANE_X[1]
LANE_TOP = 0.10
GUIDE_Y = 0.25
GUIDE_X = (-0.18, 0.02)  # entry, exit
GUIDE_Z = 0.15           # entry surface height
GUIDE_HALF_WIDTH = 0.07  # inner half width: the 60 mm-half receiver fits between the rails
POCKET = (-0.04, -0.24, 0.09)


class CylinderRescueRouteDeliver(PandaDynamicEnv):
    TASK = "S11-CylinderRescueRouteDeliver"
    NAMESPACE = "PandaMultiStage"
    TOOL = "receiver"
    TOOL_START = (0.10, 0.0, 0.09)
    TOOL_QUAT = (1, 0, 0, 0)
    MOUNT = (0.12, -0.12, 0.08)
    ARM_SETUPS = (ArmSetup(TOOL, TOOL_START, base=ARM_BASE, mount=MOUNT, quaternion=TOOL_QUAT),)
    REFERENCE_ACCELERATION = .55
    REFERENCE_JERK = .05
    WRIST_DAMPING = (5.0, 2.0, 0.8)
    PHASES = (
        "rolling_interception",
        "axial_alignment",
        "guide_rail_traverse",
        "exit_reception",
        "oriented_moving_delivery",
    )
    INSTRUCTION = (
        "拦截滚动圆柱，在托盘上制动并保持长轴沿 y 向，从入口端放入近乎水平的实体导轨，"
        "让它沿导轨滚过出口（越过出口时不碰托盘），在出口外接回后保持该轴向放入往复移动的口袋，"
        "并在口袋移动中稳定停留。"
    )

    def build_task(self):
        self.objects["cylinder"] = rolling_cylinder(self.scene, self.params["object_mass"])
        box(
            self.scene,
            "source_lane",
            [(LANE_X[1] - LANE_X[0]) / 2, 0.05, 0.008],
            [(LANE_X[0] + LANE_X[1]) / 2, LANE_Y, LANE_TOP - 0.008],
            static=True,
            mu=0.1,
        )
        gravity_channel(
            self.scene,
            "guide",
            [GUIDE_X[0], GUIDE_Y, GUIDE_Z],
            [GUIDE_X[1], GUIDE_Y, GUIDE_Z - self.params["guide_drop"]],
            width=GUIDE_HALF_WIDTH,
            mu=0.16,
        )
        box(self.scene, "guide_entry_backstop", [.008, GUIDE_HALF_WIDTH + .008, .02],
            [GUIDE_X[0] - .008, GUIDE_Y, GUIDE_Z + .01], static=True, mu=.16)
        pocket = single_axis(
            self.scene,
            "pocket",
            list(POCKET),
            speed=self.params["fixture_speed"],
            force=8.0,
            slider_axis="x",
        )
        pocket.__class__ = ShortStrokeFixture
        pocket.motion = "oscillate"
        self.fixtures["pocket"] = pocket

    def reset_task(self):
        v = self.params["incoming_speed"]
        set_initial(
            self.objects["cylinder"],
            [LANE_X[1] - v * self.params["preview"], LANE_Y + self.rng.uniform(-0.004, 0.004), LANE_TOP + 0.0195],
            [v, 0, 0],
            q=quat_xyz([0, 0, np.pi / 2]),
            angular=[0, v / 0.019, 0],
        )
        self.fixtures["pocket"].reset(
            self.rng.uniform(-0.01, 0.01), self.params["fixture_speed"]
        )
        self.events.flags.update(goal_axis=[0, 1, 0], target=[GUIDE_X[0], GUIDE_Y, GUIDE_Z])

    def update_task(self):
        obj = self.objects["cylinder"]
        p = position(obj)
        local = self.local_position(obj)
        held = (
            supported(self, "cylinder", "tool")
            and max(abs(local[:2])) < self.params["tool_half"]
            and 0.013 < local[2] < 0.07
        )
        axis = body(obj).entity_pose.to_transformation_matrix()[:3, 0]
        aligned = abs(axis[1]) > np.cos(0.2)
        if self.phase == 0 and held and not self.contact("cylinder", "source_lane"):
            self.advance(angular_velocity=body(obj).angular_velocity.tolist())
        elif self.phase == 1:
            self.phase_hold(held and aligned and self.relative_speed(obj) < 0.06, 0.3)
        elif self.phase == 2:
            if self.contact("cylinder", "guide") and p[0] < GUIDE_X[0] + 0.10:
                self.events.once("guide_entry", self.time)
            if (
                self.events.has("guide_entry")
                and p[0] > GUIDE_X[1]
                and not self.contact("cylinder", "tool")
            ):
                self.advance()
        elif self.phase == 3:
            self.phase_hold(held and aligned and not self.contact("cylinder","guide")
                            and self.relative_speed(obj)<.06,.2)
        elif self.phase == 4:
            f = self.fixtures["pocket"]
            relative = (body(f.link).entity_pose.inv() * body(obj).entity_pose).p
            condition = (
                self.contact("cylinder", "pocket") > 0
                and not held
                and np.all(abs(relative[:2]) + .019 + .019*abs(axis[:2]) < .075)
                and .016 < relative[2] and relative[2]+.019+.019*abs(axis[2]) < .063
                and aligned
                and abs(f.v) > .5*self.params["fixture_speed"]
                and self.relative_speed(obj, f.link) < 0.06
            )
            if self.phase_hold(condition, 0.7):
                self.events.physical_success = True

        if self.phase >= 1 and self.contact("cylinder","table"):
            self.events.fail("cylinder_left_route_or_receiver",self.time)
