import numpy as np
from panda_dynamics.base_env import PandaDynamicEnv
from panda_dynamics.props.primitives import ball, set_initial, position, velocity
from panda_dynamics.props.fixtures import single_axis
from panda_dynamics.robots.arm import ArmSetup
from panda_dynamics.tasks.predicates import cup_catch, free_interval, containment


class TossRecatchDelivery(PandaDynamicEnv):
    TASK = "S09-TossRecatchDelivery"
    NAMESPACE = "PandaMultiStage"
    TOOL = "toss_cup"  # Open +x pouring lip; the same tray for all stages.
    # YAM layout: the arm stands on a riser clamped to the table (base 0.19 m up). The tray hangs 0.40 m to the side
    # of the TCP on the stock side adapter bar (the open lip at right angles to the bar). The long lever lets the
    # wrist add to the shoulder and elbow, so the tray floor under the ball (resting in the far back corner) can be
    # decelerated faster than gravity (about 14 m/s^2 at the launch pose) with every joint at about 60 % of its
    # acceleration limit.
    ARM_BASE = (-0.40, 0.0, 0.19)
    MOUNT = (0.06, 0.40, 0.04)
    TOOL_START = (0.04, 0.12, 0.21)
    # The tray starts turned 60 deg (its bar points back towards the arm, clear of the riser) ready for the catch.
    TOOL_QUAT = (float(np.cos(np.radians(30))), 0.0, 0.0, float(np.sin(np.radians(30))))
    ARM_SETUPS = (ArmSetup(TOOL, TOOL_START, base=ARM_BASE, mount=MOUNT, quaternion=TOOL_QUAT),)
    CART_ORIGIN = (0.22, -0.25, 0.065)
    # The catch point announced at reset (the ball arrives above it) and the launch pose of the self toss.
    CATCH = (0.06, 0.15, 0.20)
    LAUNCH_REGION = (0.210, 0.211, 0.176)
    # A real self toss needs a sustained > g downward tray acceleration; 60 % of the joint acceleration limits is
    # enough on the long side bar, and the jerk fraction keeps the reversal short while the servo tracks cleanly.
    REFERENCE_ACCELERATION = 0.6
    REFERENCE_JERK = 0.1
    PHASES = (
        "initial_catch",
        "launch_region",
        "self_toss",
        "displaced_recatch",
        "moving_receiver_delivery",
    )
    INSTRUCTION = (
        "接住来球后到达发射区，用同一浅杯自然抛起、侧移并再接住，最后把球放入沿导轨往复移动的容器，"
        "并在容器移动中让球稳定留在其中。"
    )

    def build_task(self):
        self.objects["ball"] = ball(
            self.scene,
            "ball",
            self.params["radius"],
            self.params["object_mass"],
            self.params["restitution"],
        )
        self.fixtures["cart"] = single_axis(
            self.scene,
            "cart",
            list(self.CART_ORIGIN),
            speed=self.params["fixture_speed"],
            force=8.0,
        )

    def reset_task(self):
        t = self.params["preview"]
        cx, cy, cz = self.CATCH
        y = cy + self.rng.uniform(-0.02, 0.02)
        speed = self.params["incoming_speed"]
        arrival = cz + 0.028 + self.params["radius"]
        start = arrival + 0.05
        set_initial(
            self.objects["ball"],
            [cx + speed * t, y, start],
            [-speed, 0, (arrival - start + 4.905 * t * t) / t],
        )
        self.fixtures["cart"].reset(
            self.rng.uniform(-0.03, 0.03), self.params["fixture_speed"]
        )
        self.events.flags.update(
            target=[cx, y, cz], launch_region=list(self.LAUNCH_REGION)
        )
        self.events.emit("release", 0.0, object="ball")

    def update_task(self):
        if self.phase == 0 and cup_catch(self, "ball", "yam-0", "first"):
            self.advance()
        elif (
            self.phase == 1
            and np.linalg.norm(self.tool_pose.p - self.events.flags["launch_region"])
            < 0.025
        ):
            self.events.flags["launch_cup_position"] = self.tool_pose.p.tolist()
            self.advance()
        elif self.phase == 2:
            # A genuine self toss. The ball must leave the cup FLOOR while
            # the cup is near level, moving upward in the world (vz > 0.2 m/s)
            # and away from the floor relative to the cup (> 0.03 m/s along the
            # floor normal); it must then stay contact-free for >= 0.06 s and
            # rise more than lip + radius above the floor both in the cup frame
            # and in world height. Merely lifting the cup with the ball, or
            # pouring it over the open lip, cannot satisfy this. The original
            # active_upward_launch condition is still required as well.
            ball = self.objects["ball"]
            p, v = position(ball), velocity(ball)
            lip, radius = self.params["tool_height"], self.params["radius"]
            flags = self.events.flags
            # Original condition, kept as an additional conjunct (strict tightening).
            if v[2] > .2 and p[2] > flags["launch_cup_position"][2] + .06:
                self.events.once("active_upward_launch", self.time)
            local = self.local_position(ball)
            airborne = not any("ball" in pair for pair in self.contacts)
            if self.contact("ball", "tool") > 0:
                flags["toss_last_cup_contact"] = self.time
                flags.pop("toss_separation", None)
            elif (
                airborne
                and "toss_separation" not in flags
                and self.time - flags.get("toss_last_cup_contact", -1.0) <= 0.06
                and local[2] < radius + 0.012
            ):
                pose = self.tool_pose
                up = pose.to_transformation_matrix()[:3, 2]
                rb = self.tool_body
                com = (rb.entity_pose * rb.cmass_local_pose).p
                floor_v = rb.linear_velocity + np.cross(rb.angular_velocity, p - com)
                normal_speed = float((v - floor_v) @ up)
                if v[2] > 0.2 and normal_speed > 0.03 and up[2] > np.cos(0.35):
                    flags["toss_separation"] = dict(time=self.time, cup=pose.p.tolist())
                    self.events.emit("ball_separation", self.time, ball_vz=float(v[2]),
                                     relative_normal_speed=normal_speed)
            separation = flags.get("toss_separation")
            if separation is not None and not airborne and self.contact("ball", "tool") == 0:
                flags.pop("toss_separation", None)
            elif separation is not None and airborne:
                clearance = min(float(local[2]), float(p[2] - self.tool_pose.p[2]))
                if (
                    self.events.has("active_upward_launch")
                    and self.time - separation["time"] >= 0.06
                    and clearance > lip + radius
                ):
                    flags["release_cup_position"] = separation["cup"]
                    self.advance(clearance=clearance)
        elif self.phase == 3:
            if (
                cup_catch(self, "ball", "yam-0", "recatch")
                and np.linalg.norm(
                    self.tool_pose.p[:2]
                    - np.array(self.events.flags["release_cup_position"])[:2]
                )
                > 0.03
            ):
                self.advance()
        elif self.phase == 4:
            cart = self.fixtures["cart"]
            if self.phase_hold(
                containment(self, "ball", cart.link, 0.075, 0.06, self.params["radius"])
                and not self.contact("ball", "tool")
                and abs(cart.v) > 0.02,
                0.7,
            ):
                self.events.physical_success = True
