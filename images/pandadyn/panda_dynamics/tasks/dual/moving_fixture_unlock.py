import numpy as np
import sapien
from ruckig import Synchronization
from panda_dynamics.base_env import PandaDynamicEnv
from panda_dynamics.robots.arm import ArmSetup
from panda_dynamics.props.primitives import (
    box,
    ball,
    container,
    set_initial,
    position,
    body,
)
from panda_dynamics.props.primitives import add_box
from panda_dynamics.props.fixtures import DrivenFixture
from panda_dynamics.props.mechanisms import quat_xyz
from panda_dynamics.props.free_mechanisms import scale_mass


def unlock_fixture(scene, name, origin):
    """Task-local copy of props.free_mechanisms.unlock_fixture (v5, agent a6).

    Identical except for the latch's connecting bar. In the shared builder that
    bar (half 8x35x5 mm at latch z=0.026) crosses the channel exit for
    y in [0, 0.07]; at the latch joint limit (fully open, -26 mm) its top is
    still 5 mm above the plate, so a 32 mm ball centred in the 56 mm channel
    cannot roll out unless the fixture is tilted nose-down by more than ~47 deg.
    The bar is lowered to latch z=0.005: closed, it still sits behind the gate;
    open (q <= -0.01) it is below the plate top and no longer blocks delivery.
    Masses (0.14 kg root, 0.025 kg latch), joint, limits, spring and friction
    are unchanged. YAM port: the handle moved back on a stem (see below).
    """
    builder = scene.create_articulation_builder()
    root = builder.create_link_builder()
    root.set_name(name)
    # Channel with a real exit gap and separate handle for the left hand.
    add_box(root, [0.045, 0.028, 0.005], [-0.025, 0, -0.005], density=450)
    for y in (-0.034, 0.034):
        add_box(root, [0.068, 0.006, 0.025], [0, y, 0.02], density=450)
    # YAM port: the handle sits 29 mm further back (x = -0.112) on a stem that
    # continues the floor plate, and reaches down to the stem (z 0..0.039).
    # The YAM fingertips are 56 mm wide and up to 17 mm thick and stick out
    # 17 mm beyond the TCP: gripping the old handle (x = -0.083, 9 mm behind
    # the side walls) put the front finger into the walls.
    add_box(root, [0.008, 0.017, 0.0195], [-0.112, 0, 0.0195], density=450)
    add_box(root, [0.025, 0.008, 0.005], [-0.095, 0, -0.005], density=450)
    # Square socket: 28 mm empty opening, finite 7 mm walls.
    for x, y, hx, hy in (
        (-0.022, 0, 0.008, 0.03),
        (0.022, 0, 0.008, 0.03),
        (0, -0.022, 0.014, 0.008),
        (0, 0.022, 0.014, 0.008),
    ):
        add_box(root, [hx, hy, 0.015], [x + 0.02, y + 0.065, 0.075], density=450)
    latch = builder.create_link_builder(root)
    latch.set_name(name + "_latch")
    latch.set_joint_name(name + "_pin_driven_latch")
    axis = quat_xyz([0, -np.pi / 2, 0])
    latch.set_joint_properties(
        "prismatic",
        [[-0.026, 0]],
        sapien.Pose(q=axis),
        sapien.Pose(q=axis),
        friction=0.04,
        damping=0.08,
    )
    add_box(latch, [0.005, 0.03, 0.010], [0.025, 0, 0.010], density=500,
            color=[0.89, 0.58, 0.18, 1])
    # v5: connecting bar lowered from z=0.026 to z=0.005 (see docstring).
    add_box(latch, [0.008, 0.035, 0.005], [0.025, 0.035, 0.005], density=500,
            color=[0.89, 0.58, 0.18, 1])
    add_box(latch, [0.011, 0.011, 0.008], [0.020, 0.065, 0.049], density=500,
            color=[0.89, 0.58, 0.18, 1])
    builder.initial_pose = sapien.Pose(origin)
    art = builder.build(name=name + "_assembly", fix_root_link=False)
    scale_mass(art.links[0], 0.14)
    scale_mass(art.links[1], 0.025)
    f = DrivenFixture(art, art.links[1], force=0, kp=0, kd=0)
    f.enabled = False
    f.joint.set_friction(0.04)
    return f
from panda_dynamics.props.mechanisms import gravity_channel
from panda_dynamics.tasks.predicates import bilateral_grip, containment

# v6: chute end points (world) and the outlet-alignment check. The fixture's
# outlet is the downstream face of the latch gate on the channel floor
# (fixture-local (0.03, 0, 0)). The ball counts as having left through the
# outlet when its centre passes fixture-local x = 0.035. At that instant the
# outlet must be lined up with the upper end of the chute (all difficulties):
# |lateral offset from the chute centre line| <= 8 mm, along-chute position of
# the outlet within the first 60 mm of the chute floor, outlet at most 70 mm
# above the chute floor plane, and the channel axis within 15 deg of the chute
# direction (horizontal projection). Any other exit (over a side wall, the top
# or the back) also fails as outlet_misaligned.
#
# YAM port: the scene is lowered and drawn in. A YAM with its TCP pointing
# straight down reaches only tcp z <= ~0.20 m (joint4 limit), and the peg must
# stay vertical to enter the vertical socket, so the fixture now starts at
# z = 0.12 m on a 0.11 m post (was 0.26 m on a floating plate), the chute runs
# from z = 0.062 to 0.045 m into a 28 mm deep basin standing on the table, and
# the right (peg) arm stands on a 0.15 m riser block. The left arm is clamped
# to the table top. Fixture, latch, spring, ball and all thresholds of the
# outlet check are unchanged.
FIXTURE_START = np.array([-0.06, -0.05, 0.12])
CHUTE_START = np.array([0.065, 0.05, 0.062])
CHUTE_END = np.array([0.225, 0.05, 0.045])
BASIN_CENTER = np.array([0.27, 0.05, 0.005])
BASIN_HEIGHT = 0.028
DROP_Z = FIXTURE_START[2] - 0.08
OUTLET_LOCAL = np.array([0.03, 0.0, 0.0])
EXIT_X = 0.035
OUTLET_LATERAL = 0.008
OUTLET_ALONG = (0.0, 0.06)
OUTLET_HEIGHT = 0.07
OUTLET_HEADING_DEG = 15.0
RIGHT_BASE = (0.36, 0.30, 0.15)
PEG_MOUNT = (0.12, 0.0, 0.02)
PEG_QUAT = (np.sqrt(0.5), 0.0, 0.0, -np.sqrt(0.5))


class MovingFixtureUnlock(PandaDynamicEnv):
    TASK = "D11-MovingFixtureUnlock"
    NAMESPACE = "PandaMultiStage"
    LAYOUT = "facing_offset"
    ROLE_LABELS = (
        ("fixture_support", "tracking_pin"),
        ("moving_fixture_support", "pin_inserter"),
        ("fixture_support", "latch_operator"),
        ("outlet_operator", "withdrawing_pin"),
        ("outlet_support", "cleared_pin"),
    )
    # YAM port: left TCP starts pointing down 30 mm above the handle; the peg
    # (tool z up, hanging 0.07 m below its frame, 0.12 m beside the TCP) starts
    # above the place where the socket will be met.
    ARM_SETUPS = (
        ArmSetup(None, tuple(FIXTURE_START + [-0.112, 0, 0.065]), base=(-0.40, -0.02, 0)),
        ArmSetup(
            "peg",
            (0.08, 0.13, 0.30),
            base=RIGHT_BASE,
            yaw=np.pi,
            mount=PEG_MOUNT,
            quaternion=PEG_QUAT,
        ),
    )
    ALLOW_FINGER_CONTACTS = True
    ALLOWED_FINGER_FIXTURES = ("fixture",)
    ALLOWED_TOOL_FIXTURES = ("fixture", "fixture_latch")
    PHASES = (
        "moving_fixture_presentation",
        "relative_pin_insertion",
        "mechanical_latch_open",
        "follow_and_withdraw",
        "gravity_delivery",
    )
    INSTRUCTION = "左手夹住夹具并移动，右手插销在夹具运动中插入插孔并压开弹簧闩锁；球从出口滚出时出口须对准滑道上端，插销须在球滚离滑道前退出，最后球沿滑道滚入收集盆并停稳。"

    def build_task(self):
        self.fixtures["fixture"] = unlock_fixture(
            self.scene, "fixture", FIXTURE_START.tolist()
        )
        latch = self.fixtures["fixture"]
        latch.kp, latch.kd, latch.force = 35.0, .2, .6
        latch.motion = "spring"
        latch.joint.set_drive_properties(latch.kp,latch.kd,latch.force,mode="force")
        self.objects["fixture"] = self.fixtures["fixture"].articulation.links[0]
        # v5: the reset stand spans the loaded fixture's centre of mass
        # (root+latch+ball COM at local x ~ -0.003 m). YAM port: the stand is a
        # post from the table top up to the fixture's floor (top at z = F - 0.01).
        top = FIXTURE_START[2] - 0.010
        box(
            self.scene,
            "reset_fixture_stand",
            [0.030, 0.024, top / 2],
            [FIXTURE_START[0] + 0.0, FIXTURE_START[1], top / 2],
            static=True,
        )
        # v6: ball size/mass/restitution come from the config (values unchanged:
        # 0.016 m, 0.025 kg, 0.05).
        self.objects["ball"] = ball(
            self.scene,
            "ball",
            self.params["radius"],
            self.params["object_mass"],
            self.params["restitution"],
        )
        gravity_channel(
            self.scene, "chute", CHUTE_START.tolist(), CHUTE_END.tolist(), width=0.033
        )
        d = CHUTE_END - CHUTE_START
        self.chute_axis = d / np.linalg.norm(d)
        horizontal = np.array([d[0], d[1], 0.0]) / np.linalg.norm(d[:2])
        self.chute_heading = horizontal
        self.chute_lateral = np.array([-horizontal[1], horizontal[0], 0.0])
        self.chute_normal = np.cross(self.chute_axis, self.chute_lateral)
        # v5: interior x half 0.065 m (the delivery predicate accepts
        # |local x| < 0.0528 m). YAM port: the basin stands on the table and is
        # 28 mm deep (was 40 mm, floating at z = 0.02) so the lowered chute end
        # still clears its rim.
        self.basin = container(
            self.scene,
            "basin",
            BASIN_CENTER.tolist(),
            half=(0.065, 0.06),
            height=BASIN_HEIGHT,
            static=True,
        )

    def reset_task(self):
        f = self.fixtures["fixture"]
        f.raw.pose = sapien.Pose(FIXTURE_START.tolist())
        f.reset()
        # v5: seeded ball start on the fixture floor (+-6 mm along the channel,
        # +-4 mm across), so seeds give physically distinct instances.
        # v6: half-ranges read from the config (same values, all difficulties;
        # a larger along-channel spread would put the ball under the regrasping
        # fingers at the handle).
        sx, sy = self.params["ball_spread_x"], self.params["ball_spread_y"]
        set_initial(
            self.objects["ball"],
            FIXTURE_START + [-0.008 + self.rng.uniform(-sx, sx), self.rng.uniform(-sy, sy), 0.017],
        )
        left = self.arms["yam-0"]
        q = left.robot.qpos.copy()
        # YAM port: fingers preset 16 mm from the centre each (the handle is
        # gripped across its 16 mm thickness, as on the Panda).
        q[6:] = 0.016
        left.robot.set_qpos(q)
        left.servo.reset()
        # Firmer finite-force grip for the cantilevered fixture. Motor force and
        # slew remain unchanged (15 N per finger, 150 N/s). v5: 800 -> 1875 N/m so
        # a fully closed command on the 16 mm handle thickness reaches the 15 N
        # cap (1875 * 0.008 m).
        left.servo.kp[6:] = 1875.0
        left.servo.kd[6:] = 8.0
        left.servo.input.per_dof_synchronization = [Synchronization.TimeIfNecessary]*6 + [Synchronization.No]*2
        self.events.flags.update(
            initial_fixture_position=FIXTURE_START.tolist(),
            target=(FIXTURE_START + [0.04, 0.065, 0.075]).tolist(),
        )

    def update_task(self):
        root = body(self.objects["fixture"])
        f = self.fixtures["fixture"]
        right = self.arms["yam-1"]
        pin_tip = (right.tool_pose * sapien.Pose([0, 0, -0.07])).p
        local = (root.entity_pose.inv() * sapien.Pose(pin_tip)).p
        depth = 0.09 - local[2]
        aligned = np.linalg.norm(local[:2] - [0.020, 0.065]) < 0.005
        grip = bilateral_grip(self, "fixture", "yam-0")
        if self.phase == 0:
            if (
                grip
                and np.linalg.norm(
                    root.entity_pose.p - self.events.flags["initial_fixture_position"]
                )
                > 0.018
                and np.linalg.norm(root.linear_velocity) > 0.005
            ):
                self.advance()
        elif self.phase == 1:
            self.phase_hold(
                grip
                and aligned
                and 0.01 < depth < 0.035
                # v6: config insert_min_speed (nominal 0.003 as before, hard 0.06)
                and np.linalg.norm(root.linear_velocity) > self.params["insert_min_speed"],
                0.06,
                insertion_depth=depth,
            )
        elif self.phase == 2:
            # v6: config latch_min_speed (nominal 0 as before, hard 0.06): the
            # latch must be pressed open while the fixture is moving.
            speed = float(np.linalg.norm(root.linear_velocity))
            if (
                f.q < -0.017
                and self.contact("right_tool", "fixture_latch") > 0
                and speed >= self.params["latch_min_speed"]
            ):
                self.advance(latch_displacement=f.q)
        elif self.phase == 3:
            if (
                depth < -0.015
                and not self.contact("right_tool", "fixture_latch")
                and grip
            ):
                self.advance()
        elif self.phase == 4:
            if self.contact("ball", "chute") and "outlet_exit" in self.events.flags:
                self.events.once("released_ball_chute", self.time)
            if self.events.has("released_ball_chute") and self.phase_hold(
                containment(self, "ball", self.basin, 0.06, BASIN_HEIGHT, self.params["radius"]), 0.7
            ):
                self.events.physical_success = True
        if "outlet_exit" not in self.events.flags:
            self.check_outlet_exit(root)
        if root.entity_pose.p[2] < DROP_Z:
            self.events.fail("fixture_grasp_drop", self.time)

    def check_outlet_exit(self, root):
        """v6: once, when the ball leaves the fixture, check outlet alignment.

        Only task flags are written on an aligned exit (no extra event), so a
        successful run's event history is unchanged. A misaligned exit fails
        with outlet_misaligned.
        """
        pose = root.entity_pose
        ball = body(self.objects["ball"]).entity_pose.p
        local = (pose.inv() * sapien.Pose(ball)).p
        through_outlet = local[0] > EXIT_X
        left_otherwise = (
            abs(local[1]) > 0.045 or local[2] > 0.08 or local[2] < -0.05 or local[0] < -0.11
        )
        if not (through_outlet or left_otherwise):
            return
        outlet = (pose * sapien.Pose(OUTLET_LOCAL)).p - CHUTE_START
        along = float(outlet @ self.chute_axis)
        lateral = float(outlet @ self.chute_lateral)
        height = float(outlet @ self.chute_normal)
        axis = pose.to_transformation_matrix()[:3, 0]
        heading = float(
            np.degrees(
                np.arctan2(
                    axis[0] * self.chute_heading[1] - axis[1] * self.chute_heading[0],
                    axis[0] * self.chute_heading[0] + axis[1] * self.chute_heading[1],
                )
            )
        )
        speed = float(np.linalg.norm(root.linear_velocity))
        aligned = bool(
            through_outlet
            and not left_otherwise
            and abs(lateral) <= OUTLET_LATERAL
            and OUTLET_ALONG[0] <= along <= OUTLET_ALONG[1]
            and 0.0 < height <= OUTLET_HEIGHT
            and abs(heading) <= OUTLET_HEADING_DEG
        )
        self.events.flags["outlet_exit"] = dict(
            time=self.time,
            through_outlet=bool(through_outlet and not left_otherwise),
            along=along,
            lateral=lateral,
            height=height,
            heading_deg=heading,
            fixture_speed=speed,
            aligned=aligned,
        )
        if not aligned:
            self.events.fail("outlet_misaligned", self.time)
