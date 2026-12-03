import numpy as np
import panda_dynamics.base_env as base_env_module
from panda_dynamics.base_env import PandaDynamicEnv
from panda_dynamics.props.primitives import ball, set_initial, position, velocity, add_box, material
from panda_dynamics.props.fixtures import single_axis
from panda_dynamics.robots.arm import ArmSetup
from panda_dynamics.robots.tooled_yam import TooledYAM
from panda_dynamics.tasks.predicates import cup_catch, free_interval, containment


class LongAdapterYAM(TooledYAM):
    """The stock tooled YAM, plus a straight extension of the cup's adapter bar back to the TCP.

    The shared adapter bar ends 0.142 m behind the cup centre; this task mounts the cup further out (MOUNT x), so a
    second bar of the same 12 x 12 mm section continues it to just behind the TCP. It is part of the same fixed tool
    link (one rigid assembly; density-integrated COM/inertia, then scaled to the declared tool mass)."""

    def _load_articulation(self, initial_pose=None):
        spec = self.tool_spec
        if spec:
            # Build exactly like the stock agent, but add the extension records before the link is finalised.
            import panda_dynamics.robots.tooled_yam as tooled
            stock_shapes = tooled.tool_shapes

            def shapes_with_extension(link, kind, half, mu, restitution, **kw):
                stock_shapes(link, kind, half, mu, restitution, **kw)
                mount = np.asarray(kw.get("mount"))
                start = -half - 0.082  # hand-side end of the stock bar
                end = -abs(float(mount[0])) - 0.022  # same overhang behind the TCP as the stock 0.12 m mount
                if end < start - 1e-6:
                    add_box(
                        link,
                        [(start - end) / 2, 0.006, 0.006],
                        [(start + end) / 2, 0, 0.035],
                        mat=material(mu, restitution),
                        color=[0.25, 0.27, 0.3, 1],
                    )

            tooled.tool_shapes = shapes_with_extension
            try:
                return super()._load_articulation(initial_pose)
            finally:
                tooled.tool_shapes = stock_shapes
        return super()._load_articulation(initial_pose)


class TossRecatchDelivery(PandaDynamicEnv):
    TASK = "S09-TossRecatchDelivery"
    NAMESPACE = "PandaMultiStage"
    TOOL = "toss_cup"  # Permanently open +x pouring lip; unchanged for all stages.
    # YAM layout: the arm stands on a 0.15 m riser clamped to the table. The tray sits 0.24 m out on a straight
    # adapter bar: the long lever lets the wrist add to the shoulder/elbow, so the tray floor can be decelerated
    # faster than gravity (about 13-14 m/s^2 at the launch pose) within the YAM's joint, torque and Cartesian limits.
    ARM_BASE = (-0.40, 0.0, 0.19)
    MOUNT = (0.24, 0, 0.04)
    TOOL_START = (0.02, 0.06, 0.20)
    ARM_SETUPS = (ArmSetup(TOOL, TOOL_START, base=ARM_BASE, mount=MOUNT),)
    CART_ORIGIN = (0.22, -0.25, 0.065)
    # The catch point announced at reset (the ball arrives above it) and the launch pose of the self toss.
    CATCH = (0.06, 0.15, 0.20)
    LAUNCH_REGION = (0.083, 0.178, 0.088)
    # A real self toss needs a sustained > g downward tray acceleration: the full acceleration fraction, and a jerk
    # fraction high enough that the reversal is short but the servo still tracks without overshoot.
    REFERENCE_ACCELERATION = 1.0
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

    def _load_agent(self, options):
        stock = base_env_module.TooledYAM
        base_env_module.TooledYAM = LongAdapterYAM
        try:
            super()._load_agent(options)
        finally:
            base_env_module.TooledYAM = stock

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
