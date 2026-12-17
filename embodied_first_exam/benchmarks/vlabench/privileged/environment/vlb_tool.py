"""VLABench tooling for the VLABench tasks: one native VLABench task on a frozen instance.

Used by the privileged agent (importable as `vlb_tool`), by the privileged verifier, and by the standard-mode sim
service (environment/sim/server.py).

    import vlb_tool
    s = vlb_tool.Session("/app/instance.json")  # the frozen instance; s.env is the VLABench (dm_control) environment
    st = s.state()                      # privileged state: every entity's pose and grasp/place points, the robot
    s.step(a)                           # one control step (0.1 s): a = 7 arm joint targets (rad) + 2 finger targets (m)
    s.skill("pick", target_entity_name="banana")   # VLABench's general skills; their control steps are recorded too
    s.save_trajectory()                 # every control step since the last reset -> /app/output/trajectory.npz
    s.replay(actions)                   # reset, then replay (what the verifier does) -> {"success", "state_sha", ...}
    s.reset()                           # back to the frozen start, as often as you like
    o = s.observe("forward")            # RGB, depth, intrinsics, camera-to-world pose

The instance is VLABench's own episode configuration plus the hashes of the compiled model and of the initial state;
reset() rebuilds the scene from it (seeded) and refuses to run if either hash differs. Success is VLABench's own
termination predicate (`task.should_terminate_episode`): the episode ends the moment it holds, so a trajectory ends
there and its final state is the graded one.

An instance may add terms to that predicate with the key `efe_success` (opt-in, per instance; see EXTRA_TERMS). Success
is then VLABench's predicate AND every term, wherever success is read (the privileged episode's end, the verifier's
replay, the standard sim service's live verdict). An instance without the key runs exactly VLABench's predicate.
    "efe_success": {"released_at_rest": {"entities": ["6_sou"], "max_speed": 0.05, "max_angular_speed": 0.5,
                                         "steps": 5}}
      released_at_rest: at the end of each of the last `steps` control steps (this one included), VLABench's predicate
      held and, for every listed entity: no robot geom touched it; it touched something else (an active contact with a
      geom that is neither the robot's nor a listed entity's, on a body fixed to the world or one the robot does not
      touch: it rests on a support, not in the air and not propped up by something the robot holds directly); and every
      body of the entity moved slower than max_speed (m/s, its origin) and turned slower than max_angular_speed (rad/s).
      The object was let go and has come to rest, not paused for an instant. Session counts the control steps
      (Session._term_runs, once per control step, keyed on the physics time) in every mode and on every replay alike.

Instance geometry, applied before compilation (opt-in, per instance; an instance without the keys builds as before):
    "construction_scales": {"mirrors": 0.5}   every mesh, geom size and geom offset of the entity scaled
    "mirror_stands": {"entity": "mirrors", "back_z": 0.0035,
                      "positions": {"mirror_0": [x, y, z], "mirror_1": [...], "mirror_2": [...]}}
      A `Mirrors` entity (one board per reflectance value, all on one free stand) made readable: each board stands
      upright at its own world position (its body origin, the bottom edge), fixed to the world (no free joint, no
      pose noise); the reflectance is shown as brightness instead of a mirror image (reflectance 0; grey level
      0.05 + 0.95 r^2, self-illumination 0.3, specular and shininess r), on a panel that runs through the board to
      `back_z` (body frame) so both faces show it.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import random
import zipfile
from pathlib import Path

import numpy as np

UPSTREAM = "cf588fe60c0c7282174fe979f5913170cfe69017"
SCHEMA = "eai-vlabench-trajectory/1"
MAX_STEPS = 4000  # privileged deliverable: at most this many control steps
N = 9
ACTION_NAMES = [f"joint{i}" for i in range(1, 8)] + ["finger1", "finger2"]
SKILLS = (
    "pick", "place", "moveto", "lift", "pull", "push", "open_door", "close_door", "open_drawer", "press",
    "open_gripper", "close_gripper", "wait", "move_offset", "pour", "flip", "open_laptop",
)  # fmt: skip
CAMERAS = {"forward": "forward", "left": "left", "right": "right", "wrist": "franka/Franka_wrist_cam"}


def canonical(value) -> str:
    def enc(x):
        if isinstance(x, np.ndarray):
            return enc(x.tolist())
        if isinstance(x, np.generic):
            return x.item()
        if isinstance(x, dict):
            return {str(k): enc(v) for k, v in x.items()}
        if isinstance(x, (list, tuple)):
            return [enc(v) for v in x]
        return x

    return json.dumps(enc(value), sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def load_npz(path, max_bytes: int = 8 * 1024 * 1024) -> dict:
    """Pickle-free NPZ loader with size limits (trajectories come from the agent)."""
    path = Path(path)
    if path.stat().st_size > max_bytes:
        raise ValueError("archive too large")
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()
        if len(infos) > 16 or sum(i.file_size for i in infos) > 4 * max_bytes:
            raise ValueError("expanded archive too large")
        names = [i.filename for i in infos]
        if len(set(names)) != len(names):
            raise ValueError("duplicate archive members")  # numpy would silently take the last one
        if any(not n.endswith(".npy") for n in names):
            raise ValueError("expected .npy members only")
        for info in infos:
            with archive.open(info) as f:
                version = np.lib.format.read_magic(f)
                shape, _, dtype = np.lib.format._read_array_header(f, version)
                if dtype.hasobject or math.prod(shape) * dtype.itemsize > 4 * max_bytes:
                    raise ValueError("unsafe array header")
    with np.load(path, allow_pickle=False) as data:
        return {k: data[k].copy() for k in data.files}


def build_env(spec: dict):
    """VLABench's own load_env for the frozen episode configuration, with every random source seeded."""
    import open3d as o3d
    import VLABench.envs as factory
    import VLABench.robots  # noqa: F401 -- registers the robots
    import VLABench.tasks  # noqa: F401 -- registers the native tasks

    seed = spec["seed"]
    random.seed(seed)
    np.random.seed(seed)
    o3d.utility.random.seed(seed)
    root = Path(os.environ["VLABENCH_ROOT"])  # load_env mutates module-level defaults: restore them on every build
    factory.TASK_CONFIG = json.loads((root / "configs/task_config.json").read_text())
    factory.ROBOT_CONFIG = json.loads((root / "configs/robot_config.json").read_text())
    original = factory.LM4ManipDMEnv

    def construct(**kwargs):
        for name, scale in spec.get("construction_scales", {}).items():  # instance geometry, before compilation
            kwargs["task"].entities[name].apply_scale(float(scale))
        if "mirror_stands" in spec:  # opt-in, per instance; after the scales, before compilation
            mirror_stands(kwargs["task"], **spec["mirror_stands"])
        return original(random_state=seed, **kwargs)

    factory.LM4ManipDMEnv = construct
    try:
        return factory.load_env(
            spec["native_task"],
            robot="franka",
            random_init=False,
            episode_config=copy.deepcopy(spec.get("episode")),
            time_limit=float("inf"),
            run_mode="efficient",
        )
    finally:
        factory.LM4ManipDMEnv = original


def mirror_stands(task, entity: str, positions: dict, back_z: float) -> None:
    """Instance key `mirror_stands` (see the module docstring): each mirror of a `Mirrors` entity on its own spot, fixed
    upright, its reflectance shown as brightness and shine. Edits the entity's model before compilation."""
    from dm_control import mjcf

    ent = task.entities[entity]
    model = ent.mjcf_model
    bodies = {b.name: b for b in model.find_all("body") if b.name and b.name.startswith("mirror_")}
    if set(positions) != set(bodies):
        raise ValueError(f"mirror_stands.positions: one world position for each of {sorted(bodies)}")
    # The reflectance as a visible proxy: no mirror reflection; grey level (quadratic, for contrast) and specular
    # highlight grow with it, and a fixed self-illumination share keeps the order the same under every camera's light.
    for mat in model.asset.find_all("material"):
        if mat.name and mat.name.startswith("reflectance_"):
            r = float(mat.reflectance)
            g = 0.05 + 0.95 * r * r
            mat.reflectance, mat.rgba, mat.emission, mat.specular, mat.shininess = 0.0, [g, g, g, 1.0], 0.3, r, r
    for body in bodies.values():  # the coloured panel through the board: the same face seen from the front and back
        for geom in body.find_all("geom"):
            material = getattr(geom.material, "name", geom.material)  # a reference or the name it was added with
            if material is not None and str(material).startswith("reflectance_"):
                front = float(geom.pos[2]) + float(geom.size[2])
                geom.pos = [geom.pos[0], geom.pos[1], (front + back_z) / 2]
                geom.size = [geom.size[0], geom.size[1], (front - back_z) / 2]
    # Fixed to the world (no free joint: nothing to topple), the entity frame at the mirrors' centre, no pose noise
    # (the noise draws are still made, so the other objects' random placement does not change).
    frame = mjcf.get_attachment_frame(model)
    if frame.freejoint is not None:
        frame.freejoint.remove()
    pts = {k: np.asarray(v, float) for k, v in positions.items()}
    centre = np.mean(list(pts.values()), axis=0)
    ent.parent_entity, ent.init_pos, ent.init_quat = None, centre, np.array([1.0, 0.0, 0.0, 0.0])
    for key in ("pos", "quat"):
        if ent.randomness is not None and ent.randomness.get(key) is not None:
            ent.randomness[key] = np.zeros_like(ent.randomness[key], dtype=float)
    root = model.worldbody.find("body", "all")  # the stand: intrinsic x-y-z Euler angles (rad), at the frame origin
    a, b, c = (float(x) for x in root.euler)
    rx = np.array([[1, 0, 0], [0, math.cos(a), -math.sin(a)], [0, math.sin(a), math.cos(a)]])
    ry = np.array([[math.cos(b), 0, math.sin(b)], [0, 1, 0], [-math.sin(b), 0, math.cos(b)]])
    rz = np.array([[math.cos(c), -math.sin(c), 0], [math.sin(c), math.cos(c), 0], [0, 0, 1]])
    rot = rx @ ry @ rz
    offset = np.zeros(3) if root.pos is None else np.asarray(root.pos, float)
    for name, body in bodies.items():
        body.pos = rot.T @ (pts[name] - centre - offset)
    for geom in root.find_all("geom", immediate_children_only=True):  # the shared foot of the single stand
        geom.remove()


def physics_state(env) -> np.ndarray:
    import mujoco

    flags = mujoco.mjtState.mjSTATE_INTEGRATION
    state = np.empty(mujoco.mj_stateSize(env.physics.model.ptr, flags), np.float64)
    mujoco.mj_getState(env.physics.model.ptr, env.physics.data.ptr, state, flags)
    return state


def logic_state(env) -> dict:
    """The native task's and entities' event flags (part of the state the predicates read)."""
    out = {}
    for name, obj in [("task", env.task), *sorted(env.task.entities.items())]:
        for key, value in vars(obj).items():
            if isinstance(value, (bool, np.bool_)) or key in (
                "_num_activated_steps",
                "_reward",
                "condition_has_been_met",
            ):
                out[name + "/" + key] = value

    def conditions(obj, prefix):
        if obj is None:
            return
        if hasattr(obj, "condition_has_been_met"):
            out[prefix] = obj.condition_has_been_met
        for attr in ("conditions", "condition_sets", "_conditions"):
            children = getattr(obj, attr, [])
            if isinstance(children, (list, tuple)):
                for i, child in enumerate(children):
                    conditions(child, f"{prefix}/{i}")

    conditions(env.task.conditions, "conditions")
    return out


def state_hash(env) -> str:
    h = hashlib.sha256(physics_state(env).tobytes())
    h.update(canonical(logic_state(env)).encode())
    return h.hexdigest()


def model_hash(env) -> str:
    """Compiled geometry, physical parameters and the model randomization VLABench applies at build time."""
    h = hashlib.sha256()
    for name in sorted(dir(env.physics.model)):
        value = getattr(env.physics.model, name)
        if isinstance(value, np.ndarray) and value.dtype.kind in "fiu":
            h.update(name.encode() + np.ascontiguousarray(value).tobytes())
    return h.hexdigest()


def released_at_rest(env, entities, max_speed, max_angular_speed, steps):
    """The term `released_at_rest` (module docstring): (the instantaneous predicate on the physics, the number of
    consecutive control steps it must hold together with VLABench's predicate). The predicate only reads the physics
    (contacts, body velocities), so it never changes the state or its hash."""
    import mujoco

    if (
        not isinstance(entities, list)
        or not entities
        or not all(isinstance(e, str) for e in entities)
        or len(set(entities)) != len(entities)
    ):
        raise ValueError("efe_success.released_at_rest.entities: a non-empty list of distinct entity names")
    for key, value, top in (("max_speed", max_speed, 1), ("max_angular_speed", max_angular_speed, 10)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value < top:
            raise ValueError(f"efe_success.released_at_rest.{key}: 0 < {key} < {top}")
    if isinstance(steps, bool) or not isinstance(steps, int) or not 1 <= steps <= 100:
        raise ValueError("efe_success.released_at_rest.steps: a number of control steps, 1 <= steps <= 100")
    unknown = [e for e in entities if e not in env.task.entities]
    if unknown:
        raise ValueError(f"efe_success.released_at_rest: no entity {unknown} in the instance")
    ph = env.physics
    robot = {int(i) for i in ph.bind(env.robot.mjcf_model.find_all("geom")).element_id}
    owner = {}
    for e in entities:
        ids = [int(i) for i in ph.bind(env.task.entities[e].geoms).element_id]
        if not ids:
            raise ValueError(f"efe_success.released_at_rest: entity {e!r} has no geoms")
        owner.update(dict.fromkeys(ids, e))
    geom_body = np.asarray(ph.model.geom_bodyid)
    welded = np.asarray(ph.model.body_weldid) == 0   # bodies fixed to the world: a support the robot cannot carry
    bodies = sorted({int(geom_body[g]) for g in owner})   # every body that carries a geom of a listed entity
    xbody = mujoco.mjtObj.mjOBJ_XBODY

    def holds(physics) -> bool:
        c = physics.data.contact
        g1, g2 = np.asarray(c.geom1).tolist(), np.asarray(c.geom2).tolist()
        active = (np.asarray(c.exclude) == 0).tolist()
        touched = set()   # movable bodies (not the robot's) the robot touches
        for a, b, on in zip(g1, g2, active):
            if (a in robot and b in owner) or (b in robot and a in owner):
                return False
            for x, y in ((a, b), (b, a)):
                if on and x in robot and y not in robot and not welded[geom_body[y]]:
                    touched.add(int(geom_body[y]))
        supported = set()
        for a, b, on in zip(g1, g2, active):
            for x, y in ((a, b), (b, a)):
                if on and x in owner and y not in owner and y not in robot and int(geom_body[y]) not in touched:
                    supported.add(owner[x])
        if len(supported) < len(entities):   # in the air, or propped up by something the robot touches
            return False
        res = np.zeros(6)
        for body in bodies:
            mujoco.mj_objectVelocity(physics.model.ptr, physics.data.ptr, xbody, body, res, 0)
            if float(np.linalg.norm(res[3:])) >= max_speed or float(np.linalg.norm(res[:3])) >= max_angular_speed:
                return False
        return True

    return holds, steps


EXTRA_TERMS = {"released_at_rest": released_at_rest}   # efe_success's terms: name -> builder(env, **params)
#                                                        -> (predicate on the physics, consecutive control steps)


def extra_terms(env, spec: dict) -> list:
    """[(name, predicate, steps)] of the instance's `efe_success` terms (empty without the key)."""
    if "efe_success" not in spec:
        return []
    terms = spec["efe_success"]
    if not isinstance(terms, dict) or not terms or not set(terms) <= set(EXTRA_TERMS):
        raise ValueError(f"efe_success: an object of terms, each one of {sorted(EXTRA_TERMS)}")
    out = []
    for name, params in sorted(terms.items()):
        if not isinstance(params, dict):
            raise ValueError(f"efe_success.{name}: an object of parameters")
        try:
            out.append((name, *EXTRA_TERMS[name](env, **params)))
        except TypeError as exc:
            raise ValueError(f"efe_success.{name}: {exc}") from exc
    return out


class EpisodeOver(RuntimeError):
    """The native task has terminated (success): an episode has no control steps after that."""


class Session:
    def __init__(self, instance="/app/instance.json"):
        self.path = Path(instance)
        self.spec = json.loads(self.path.read_text())
        if self.spec["upstream_commit"] != UPSTREAM:
            raise ValueError("instance was made for another upstream commit")
        self.instance_sha = digest(self.spec)
        self.instruction = self.spec["instruction"]
        self.env = None
        # agent-ended episodes (the standard sim service with RCB_AGENT_END, docs/protocol/tasks.md#modes; its video replay inherits the
        # setting): the task's termination condition (its success) does not end the episode; success() is the
        # condition as things stand
        self.run_on = os.environ.get("RCB_AGENT_END") == "1"
        self.reset()

    # -- episode -------------------------------------------------------------------------------------------------
    def reset(self) -> dict:
        """Rebuild the frozen scene (bit-exact; refuses to run if the model or the initial state differs)."""
        if self.env is not None:
            self.env.physics.free()
        self.env = env = build_env(self.spec)
        if env.task.should_terminate_episode(env.physics):
            raise RuntimeError("invalid instance: solved at the start")
        if state_hash(env) != self.spec["initial_state_sha256"]:
            raise RuntimeError("initial state differs from the frozen instance")
        if model_hash(env) != self.spec["model_sha256"]:
            raise RuntimeError("compiled model differs from the frozen instance")
        self._success = env.task.should_terminate_episode   # the task's own condition (bound method)
        self._terms = extra_terms(env, self.spec)   # the instance's efe_success terms (none: VLABench's condition)
        if self._terms:
            native = self._success

            def success(physics, native=native):   # VLABench's condition read once per control step, in every mode
                t = float(physics.data.time)
                if t != self._term_time:
                    self._native_ok = bool(native(physics))
                    self._count_terms(physics, self._native_ok)
                runs = zip(self._term_runs, self._terms)
                return self._native_ok and all(run >= steps for run, (_, _, steps) in runs)

            self._term_runs, self._native_ok = [0] * len(self._terms), False   # set again at the end of reset()
            self._term_time = float(env.physics.data.time)
            self._success = success
            if not self.run_on:   # the episode ends when the whole condition holds
                env.task.should_terminate_episode = success
        if self.run_on:   # the environment never terminates on it (dm_control would then reset on the next step)
            env.task.should_terminate_episode = lambda physics: False
        self.dt = float(env.control_timestep())
        self.substeps = int(env._n_sub_steps)
        spec = env.action_spec()
        self.lower, self.upper = np.asarray(spec.minimum, float), np.asarray(spec.maximum, float)
        self._native_step = env.step
        env.step = self._env_step  # VLABench's skills call env.step: their control steps are recorded like any other
        native_obs = env.get_observation

        class LazyObservation(dict):  # skills ask for observations after every step; render only on demand
            def __missing__(self, key):
                self.update(native_obs())
                return self[key]

        env.get_observation = lambda **kwargs: LazyObservation(q_state=env.robot.get_qpos(env.physics))
        self.actions: list[np.ndarray] = []
        self.done = False
        self.targets = np.r_[env.robot.get_qpos(env.physics), [0.04, 0.04]].astype(np.float64)
        self._term_runs = [0] * len(self._terms)   # consecutive control steps each term has held, as of _term_time
        self._term_time = float(env.physics.data.time)
        self._native_ok = False   # VLABench's condition as of _term_time (not solved at the start: checked above)
        return self.status()

    def _count_terms(self, physics, native_ok: bool) -> None:
        """Count the efe_success terms once per control step, keyed on the physics time (reading success twice in one
        step counts once; time going back, e.g. a state set by hand, starts the counts again). A term's count grows
        only while VLABench's condition holds too. dm_control's termination check counts within its step and _env_step
        reads success after every step (a no-op then), so the counts are the same in every mode and on every replay."""
        t = float(physics.data.time)
        if t == self._term_time:
            return
        if t < self._term_time:
            self._term_runs = [0] * len(self._terms)
        self._term_time = t
        self._term_runs = [run + 1 if native_ok and pred(physics) else 0
                           for run, (_, pred, _) in zip(self._term_runs, self._terms)]  # fmt: skip

    def _env_step(self, action=None):
        if self.done:
            raise EpisodeOver("the task has terminated (success); reset() to start again")
        a = self.targets if action is None else np.asarray(action, dtype=np.float64).reshape(-1)
        if a.shape != (N,) or not np.all(np.isfinite(a)):
            raise ValueError(f"an action is {N} finite numbers: 7 arm joint targets (rad) and 2 finger targets (m)")
        a = np.clip(a, self.lower, self.upper)
        result = self._native_step(a.copy())
        if self._terms:   # every control step: VLABench's condition and the terms (agent-ended mode has no check)
            self._success(self.env.physics)
        self.actions.append(a.copy())
        self.targets = a.copy()
        self.done = bool(result.last())
        return result

    def step(self, action) -> dict:
        """One control step (0.1 s) with absolute targets: 7 arm joint angles (rad), 2 finger positions (m, 0..0.04)."""
        self._env_step(action)
        return self.status()

    def skill(self, name: str, **kwargs) -> dict:
        """One of VLABench's general skills (SKILLS; VLABench.utils.skill_lib.SkillLib). Its control steps are part of
        the recorded actions. Returns whether the skill reached its own stage predicate."""
        if name not in SKILLS:
            raise ValueError(f"unknown skill {name!r}; one of {SKILLS}")
        from VLABench.utils.skill_lib import SkillLib

        before = len(self.actions)
        try:
            result = getattr(SkillLib, name)(self.env, **kwargs)
            ok, failure = bool(result is not None and result[2]), None
        except (ValueError, TypeError, AssertionError, RuntimeError) as exc:
            ok, failure = False, f"{type(exc).__name__}: {exc}"
        return {"stage_success": ok, "failure": failure, "executed_steps": len(self.actions) - before, **self.status()}

    def ik(self, position, quaternion_wxyz) -> dict:
        ok, q = self.env.robot.get_qpos_from_ee_pos(
            self.env.physics, pos=np.asarray(position), quat=np.asarray(quaternion_wxyz)
        )
        return {"success": bool(ok), "joint_positions": np.asarray(q).copy()}

    def replay(self, actions) -> dict:
        """Reset, then execute `actions` (T, 9): what the verifier does. Steps after the task terminated are invalid."""
        a = self.as_actions(actions)
        self.reset()
        for i, row in enumerate(a):
            if self.done:
                raise EpisodeOver(f"action {i} of {len(a)} comes after the task terminated")
            self._env_step(row)
        return self.status()

    def save_trajectory(self, actions=None, path="/app/output/trajectory.npz") -> str:
        """Write (T, 9) actions (default: every control step since the last reset); 1 <= T <= MAX_STEPS."""
        a = self.as_actions(self.actions if actions is None else actions)
        if not 1 <= len(a) <= MAX_STEPS:
            raise ValueError(f"a trajectory has 1..{MAX_STEPS} actions, got {len(a)}")
        meta = {"schema": SCHEMA, "instance_sha": self.instance_sha, "control_dt": self.dt, "dtype": "float64"}
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        np.savez(path, actions=a, meta=np.array(canonical(meta)))
        return str(path)

    def as_actions(self, actions) -> np.ndarray:
        a = np.asarray(actions, dtype=np.float64)
        if a.size == 0:
            return np.zeros((0, N))
        if a.ndim != 2 or a.shape[1] != N:
            raise ValueError(f"actions must have shape (T, {N}), got {list(a.shape)}")
        if not np.all(np.isfinite(a)):
            raise ValueError("actions contain NaN or inf")
        return np.clip(a, self.lower, self.upper)

    # -- state -------------------------------------------------------------------------------------------------
    @property
    def physics(self):
        return self.env.physics

    def success(self) -> bool:
        return bool(self._success(self.env.physics))

    def state_sha(self) -> str:
        return state_hash(self.env)

    def status(self) -> dict:
        return {"success": self.success(), "done": self.done, "control_steps": len(self.actions),
                "state_sha": self.state_sha()}  # fmt: skip

    check = status

    def state(self) -> dict:
        """Privileged state (world frame, metres, quaternions w x y z): every entity and the robot."""
        env, ph = self.env, self.env.physics
        entities = {}
        for name, entity in env.task.entities.items():
            item = {
                "category": type(entity).__name__,
                "position": entity.get_xpos(ph),
                "quaternion_wxyz": entity.get_xqaut(ph),
            }
            for method in ("get_grasped_keypoints", "get_place_point", "get_start_button_pos"):
                if hasattr(entity, method):
                    try:
                        item[method] = np.asarray(getattr(entity, method)(ph))
                    except (ValueError, AttributeError, IndexError):
                        pass
            if entity.joints:
                item["joint_positions"] = ph.bind(entity.joints).qpos.copy()
            entities[name] = item
        fingers = [env.robot.mjcf_model.find("joint", f"finger_joint{i}") for i in (1, 2)]
        robot = {
            "joint_positions": env.robot.get_qpos(ph),
            "joint_velocities": env.robot.get_qvel(ph),
            "finger_positions": ph.bind(fingers).qpos.copy(),
            "tcp_position": env.get_ee_pos(),
            "tcp_quaternion_wxyz": env.get_ee_quat(),
        }
        return json.loads(canonical({"instruction": self.instruction, "entities": entities, "robot": robot,
                                     "action_lower": self.lower, "action_upper": self.upper, "control_dt": self.dt,
                                     **self.status()}))  # fmt: skip

    # -- cameras ----------------------------------------------------------------------------------------------
    def camera_id(self, camera: str) -> int:
        return self.env.physics.model.name2id(CAMERAS.get(camera, camera), "camera")

    def render(self, camera: str = "forward", width: int = 320, height: int = 320, depth: bool = False) -> np.ndarray:
        return self.env.physics.render(height=height, width=width, camera_id=self.camera_id(camera), depth=depth).copy()

    def calibration(self, camera: str, width: int = 320, height: int = 320) -> dict:
        """Pinhole intrinsics (OpenCV convention) and camera-to-world pose (OpenGL convention: looks along -z, +y up)."""
        ph, cid = self.env.physics, self.camera_id(camera)
        f = height / (2 * np.tan(np.deg2rad(ph.model.cam_fovy[cid]) / 2))
        T = np.eye(4)
        T[:3, :3] = ph.data.cam_xmat[cid].reshape(3, 3)
        T[:3, 3] = ph.data.cam_xpos[cid]
        return {"intrinsic_cv": [[f, 0, width / 2], [0, f, height / 2], [0, 0, 1]], "cam2world_gl": T.tolist()}

    def observe(self, camera: str = "forward", width: int = 320, height: int = 320) -> dict:
        """RGB, depth (m), intrinsics and camera-to-world pose of one camera (forward, left, right, wrist)."""
        return {"rgb": self.render(camera, width, height), "depth_m": self.render(camera, width, height, depth=True),
                **self.calibration(camera, width, height)}  # fmt: skip

    def render_video(self, actions, path, camera: str = "forward", every: int = 1, fps: int = 10) -> dict:
        """Reset, replay `actions` and write an mp4 (every `every`-th control step) plus <path>.last.png."""
        import imageio.v2 as imageio
        from PIL import Image

        a = self.as_actions(actions)
        self.reset()
        frames = [self.render(camera)]
        for i, row in enumerate(a):
            if self.done:
                break
            self._env_step(row)
            if (i + 1) % every == 0 or i == len(a) - 1:
                frames.append(self.render(camera))
        with imageio.get_writer(str(path), format="FFMPEG", mode="I", fps=fps, codec="libx264", macro_block_size=1,
                                output_params=["-movflags", "+faststart"]) as w:  # fmt: skip
            for f in frames:
                w.append_data(f)
        Image.fromarray(frames[-1]).save(str(path).removesuffix(".mp4") + ".last.png")
        return {"frames": len(frames), "path": str(path)}

    def close(self) -> None:
        if self.env is not None:
            self.env.physics.free()
            self.env = None
