import numpy as np
from panda_dynamics.base_env import PandaDynamicEnv
from panda_dynamics.robots.arm import ArmSetup
from panda_dynamics.props.primitives import ball, set_initial, position
from panda_dynamics.props.fixtures import single_axis, DrivenFixture
from panda_dynamics.tasks.predicates import cup_catch, free_interval, containment

# YAM layout: both arms stand on 0.20 m risers clamped to the worktop, facing each other.
BASE_HEIGHT = 0.20
# Second transfer region (carry target); the throw-back must also start above it.
SECOND_REGION = np.array([0.055, 0.135, 0.22])
# Height of the left cup's floor at the first catch.
CATCH_HEIGHT = 0.25
# Sliding cart: rail origin and stroke (the cart oscillates about the origin along y).
CART_ORIGIN = (-0.14, -0.36, 0.04)
CART_AMPLITUDE = 0.10


class StrokeSlider(DrivenFixture):
    """The shared oscillating slider with this task's shorter stroke (same drive law)."""

    amplitude = CART_AMPLITUDE

    def step(self, time, dt):
        if not self.enabled:
            return
        frequency = self.speed / self.amplitude
        self.target = self.phase + self.amplitude * np.sin(frequency * time)
        velocity_target = self.speed * np.cos(frequency * time)
        self.joint.set_drive_target(self.target)
        self.joint.set_drive_velocity_target(velocity_target)
        effort = np.clip(
            self.kp * (self.target - self.q) + self.kd * (velocity_target - self.v),
            -self.force,
            self.force,
        )
        self.work += float(effort * self.v * dt)


class ReciprocalCupRelay(PandaDynamicEnv):
    TASK = "D01-ReciprocalCupRelay"
    NAMESPACE = "PandaMultiStage"
    LAYOUT = "facing_offset"
    REFERENCE_ACCELERATION = 0.9
    REFERENCE_JERK = 0.1
    ROLE_LABELS = (
        ("catcher", "preparing_receiver"),
        ("donor", "moving_receiver"),
        ("clearing_donor", "catcher"),
        ("preparing_receiver", "loaded_carrier"),
        ("moving_receiver", "donor"),
        ("catcher_deliverer", "cleared_partner"),
    )
    ARM_SETUPS = (
        ArmSetup("cup", (0.02, -0.16, CATCH_HEIGHT), base=(-0.35, -0.12, BASE_HEIGHT)),
        ArmSetup(
            "cup",
            (0.10, 0.30, 0.16),
            base=(0.35, 0.30, BASE_HEIGHT),
            yaw=np.pi,
            quaternion=(0, 0, 0, 1),
        ),
    )
    PHASES = (
        "left_initial_catch",
        "left_to_right_flight",
        "right_catch",
        "second_region",
        "right_to_left_flight",
        "left_catch_and_deliver",
    )
    INSTRUCTION = (
        "左杯接住来球后把球抛向右杯，右杯须在水平移动中接住，再把球带到第二转移区并从该区正上方抛回，"
        "左杯再次接住后把球送入运动中的容器。"
    )

    def build_task(self):
        self.objects["ball"] = ball(
            self.scene,
            "ball",
            self.params["radius"],
            self.params["object_mass"],
            self.params["restitution"],
        )
        cart = single_axis(
            self.scene,
            "cart",
            list(CART_ORIGIN),
            speed=self.params["fixture_speed"],
            force=8.0,
            slider_axis="x",
        )
        cart.__class__ = StrokeSlider
        self.fixtures["cart"] = cart

    def reset_task(self):
        t = self.params["preview"]
        speed = self.params["incoming_speed"]
        y = self.rng.uniform(-0.09, -0.05)
        z0 = CATCH_HEIGHT + 0.17
        set_initial(
            self.objects["ball"],
            [0.03 + speed * t, y, z0],
            [
                -speed,
                0,
                (CATCH_HEIGHT + 0.028 + self.params["radius"] - z0 + 4.905 * t * t) / t,
            ],
        )
        self.events.flags.update(
            target=[0.03, y, CATCH_HEIGHT],
            left_start=self.arms["yam-0"].tool_pose.p.tolist(),
            right_start=self.arms["yam-1"].tool_pose.p.tolist(),
        )
        self.fixtures["cart"].reset(
            self.rng.uniform(-0.02, 0.02), self.params["fixture_speed"]
        )
        self.events.emit("release", 0.0, object="ball")

    def update_task(self):
        left, right = self.arms.values()
        obj = self.objects["ball"]
        if self.phase == 0 and cup_catch(self, "ball", "yam-0", "initial"):
            self.advance()
        elif self.phase == 1:
            if (
                free_interval(self, "ball", "first_transfer_air") > 0.045
                and position(obj)[2] > self.params["flight_height"]
            ):
                self.advance(launch_position=position(obj).tolist())
        elif self.phase == 2:
            caught = cup_catch(self, "ball", "yam-1", "right_receive")
            flags = self.events.flags
            if self.events.has("right_receive:entry") and "right_entry_speed" not in flags:
                # Receiver motion at the instant the ball enters the right cup.
                speed = float(np.linalg.norm(right.tool_body.linear_velocity[:2]))
                flags["right_entry_speed"] = speed
                self.events.emit("right_receive:motion", self.time, horizontal_speed=speed)
            if caught:
                displacement = float(
                    np.linalg.norm(right.tool_pose.p - flags["right_start"])
                )
                if flags["right_entry_speed"] < self.params["receiver_min_speed"]:
                    self.events.fail("right_cup_not_moving_at_catch", self.time)
                elif displacement > 0.04:
                    self.advance(
                        receiver_relocation=displacement,
                        receiver_entry_speed=flags["right_entry_speed"],
                    )
        elif self.phase == 3:
            if np.linalg.norm(
                right.tool_pose.p - SECOND_REGION
            ) < 0.035 and containment(
                self, "ball", right.tool, 0.06, 0.028, self.params["radius"]
            ):
                self.advance()
        elif self.phase == 4:
            touching = [pair for pair in self.contacts if "ball" in pair]
            if touching:
                # Ball position at its last contact; kept only if that contact
                # was the right cup alone (the throw-back starts from it).
                self.events.flags["reverse_release"] = (
                    position(obj).tolist()
                    if all(right.contact_name in pair for pair in touching)
                    else None
                )
            if (
                free_interval(self, "ball", "reverse_transfer_air") > 0.045
                and position(obj)[2] > self.params["return_flight_height"]
            ):
                release = self.events.flags.get("reverse_release")
                offset = (
                    float(np.linalg.norm(np.asarray(release)[:2] - SECOND_REGION[:2]))
                    if release is not None
                    else float("inf")
                )
                if offset > self.params["release_radius"]:
                    self.events.fail("throw_back_outside_second_region", self.time)
                else:
                    self.advance(release_position=release, release_offset=offset)
        elif self.phase == 5:
            if cup_catch(self, "ball", "yam-0", "left_receive"):
                self.events.once("reverse_catch", self.time)
            cart = self.fixtures["cart"]
            if self.events.has("reverse_catch") and self.events.hold(
                "final",
                containment(self, "ball", cart.link, 0.075, 0.06, self.params["radius"])
                and abs(cart.v) > 0.02
                and not self.contact("ball", left.contact_name),
                self.time,
                0.7,
            ):
                self.advance()
                self.events.physical_success = True
