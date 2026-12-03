import numpy as np
from panda_dynamics.base_env import PandaDynamicEnv
from panda_dynamics.props.primitives import ball, box, set_initial, position, velocity
from panda_dynamics.props.fixtures import single_axis
from panda_dynamics.props.mechanisms import gravity_channel, quat_xyz
from panda_dynamics.tasks.predicates import cup_catch, containment
from panda_dynamics.robots.arm import ArmSetup


class CupRouteDelivery(PandaDynamicEnv):
    TASK = "S01-CupRouteDelivery"
    NAMESPACE = "PandaMultiStage"
    INSTRUCTION = (
        "用杯接住飞来的橙球，倒入本回合指定的那条轨道（碰到另一条即失败），"
        "球沿轨道滚出并撞上出口下方的反弹板后，在空中再用杯接住同一个球，"
        "最后放进往复移动中的小车盒，在小车持续移动时让球在盒中稳住。"
    )
    PHASES = (
        "incoming_catch",
        "selected_route_entry",
        "track_and_rebound",
        "downstream_catch",
        "moving_cart_delivery",
    )
    REFERENCE_ACCELERATION = 0.8
    REFERENCE_JERK = 0.08
    # YAM layout: the arm stands on a 0.25 m riser block clamped at the table's -x edge, so the level cup works
    # at the scene's heights (a level cup needs the YAM's TCP pointing down, which keeps it within ~0.15 m above
    # the shoulder base). The scene is pulled ~0.17 m closer to the arm than the Panda layout.
    ARM_BASE = (-0.55, 0.0, 0.30)
    TOOL_START = (-0.25, -0.32, .23)
    # Cup yawed along the arm's radial direction at the catch: the ball's impact then loads the stiff pitch joints
    # (j2-j4) instead of the light wrist yaw joint.
    TOOL_QUAT = (0.91512, 0.0, 0.0, -0.40319)
    ARM_SETUPS = (ArmSetup("cup", TOOL_START, base=ARM_BASE, half=0.07, quaternion=TOOL_QUAT),)
    ROUTE_X = (-0.30, -0.14)
    ROUTE_Y = (0.20, -0.10)       # entry (high end) and exit
    ROUTE_HALF_WIDTH = 0.05
    ROUTE_WALL = 0.045
    REBOUND_Y = -0.145
    CART_ORIGIN = (-0.25, -0.36, 0.08)
    CATCH_X = -0.25
    CATCH_Y = (-0.34, -0.30)

    def build_task(self):
        self.objects["ball"] = ball(
            self.scene,
            "ball",
            self.params["radius"],
            self.params["object_mass"],
            self.params["restitution"],
        )
        self.routes = []
        h = self.params["track_height"]
        y0, y1 = self.ROUTE_Y
        for i, x in enumerate(self.ROUTE_X):
            self.routes.append(
                gravity_channel(
                    self.scene,
                    f"route_{i}",
                    [x, y0, h],
                    [x, y1, h - self.params["track_drop"]],
                    wall=self.ROUTE_WALL, width=self.ROUTE_HALF_WIDTH,
                )
            )
            box(self.scene, f"route_entry_stop_{i}", [self.ROUTE_HALF_WIDTH + .004, .006, .035],
                [x, y0 + .014, h + .035], static=True, restitution=.05)
            box(
                self.scene,
                f"rebound_{i}",
                [0.055, 0.065, 0.008],
                [x, self.REBOUND_Y, self.params["rebound_height"]],
                q=quat_xyz([.35, 0, 0]),  # tilt about x; rebound heads -y into open space
                static=True,
                restitution=0.90,
            )
        self.fixtures["cart"] = single_axis(
            self.scene,
            "cart",
            list(self.CART_ORIGIN),
            speed=self.params["fixture_speed"],
            force=8.0,
            slider_axis="x",
        )
        self.fixtures["cart"].motion = "oscillate"

    def reset_task(self):
        route = int(self.rng.integers(2))
        y = float(self.rng.uniform(*self.CATCH_Y))
        self.events.flags.update(
            route_index=route,
            goal=[self.ROUTE_X[route], self.ROUTE_Y[0], self.params["track_height"]],
            target=[self.CATCH_X, y, .23],
        )
        t = self.params["preview"]
        v = self.params["incoming_speed"]
        set_initial(
            self.objects["ball"],
            [self.CATCH_X + v * t, y, .38],
            [-v, 0, (0.23 + self.params["tool_height"] + self.params["radius"] - 0.38 + 4.905 * t * t) / t],
        )
        self.fixtures["cart"].reset(
            self.rng.uniform(-0.05, 0), self.params["fixture_speed"]
        )
        self.events.emit("release", 0.0, object="ball")

    def update_task(self):
        f = self.events.flags
        route = f["route_index"]
        p = position(self.objects["ball"])
        exit_y = self.ROUTE_Y[1]
        if self.phase == 0 and cup_catch(self, "ball", "yam-0", "first"):
            self.advance(object="ball")
        elif self.phase == 1:
            if self.contact("ball", f"route_{1 - route}"):
                self.events.fail("wrong_route", self.time)
            if (
                self.contact("ball", f"route_{route}")
                and p[1] > exit_y + .22
                and not self.contact("ball", "tool")
            ):
                self.advance(
                    entry_speed=float(np.linalg.norm(velocity(self.objects["ball"])))
                )
        elif self.phase == 2:
            if self.contact("ball", "table"):
                self.events.fail("missed_gravity_route", self.time)
            if self.contact("ball", "tool"):
                self.events.fail("caught_before_required_rebound", self.time)
            if self.contact("ball", f"rebound_{route}") and p[1] < exit_y and p[2] > self.params["rebound_height"]-.005:
                self.advance(impulse=self.contact("ball", f"rebound_{route}"))
        elif self.phase == 3 and cup_catch(self, "ball", "yam-0", "second"):
            self.advance(object="ball")
        elif self.phase == 4:
            cart = self.fixtures["cart"]
            retained = containment(
                self, "ball", cart.link, 0.075, 0.06, self.params["radius"]
            )
            if self.phase_hold(
                retained
                and not self.contact("ball", "tool")
                and abs(cart.v) > 0.5 * self.params["fixture_speed"],
                0.7,
            ):
                self.events.physical_success = True
