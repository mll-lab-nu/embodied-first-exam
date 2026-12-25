"""RoboDojo (Isaac Sim 5.1 / Isaac Lab) reuse plugin: the worker boots Kit once (prewarm) and keeps the task's
environment between sessions of the same task (seed reset).

No adapter file changes: before each session the worker has dropped every /srv module, so the adapter's
`import rcb_robodojo as M` imports it fresh with the session env (AGENT_END, STEP_LIMIT, ... re-read). This plugin imports
it first and patches two things on that fresh module:
- M._APP = the booted Kit app (M._launch_app() then returns it instead of launching a second app);
- Session._make_env: by default it closes the previous session's env and builds a fresh one in the booted app. With seed
  resets on (_reset_allowed), for the same (task, depth, physics) as the cached env it returns that env after redoing the
  per-session tail of _make_env (the step cap, the agent-end hooks bound to the new module) and restarting the physics
  scene without the previous episode's objects (_restart_physics); Session.__init__ then
  injects the session's frozen layout (instance.json) and runs the full RoboDojo episode reset (scene reload, robot
  reset, settling steps), and checks the start state hash against instance.json as for a fresh process
  (instance_exact), plus the lights and first camera images against this service's fresh build.
A session of another task never reaches here (spec reuse.level = seed: sessiond gives it another worker)."""
from __future__ import annotations
import copy, hashlib, importlib, json, os, sys, types

import numpy as np

SRV = "/srv"
# the reused env's start state against this worker's fresh build of the same instance; the hash must be equal too
PARKED_ABS_M = 1000.0   # RoboDojo parks a stale object near (1e5, 1e5, 1e5) m (relocate_offscreen)
PARK_M = 2.0     # a parked (stale) body is at least this far from every body of the fresh build
TOL = {"pos_m": 1e-3, "rot_rad": 1e-2, "joint": 1e-3, "particle_m": 1e-3, "image": 25.0}
BLOCK_PX = 16     # images are compared as means over 16 x 16 pixel blocks (0-255). Measured on an L40S: good resets and fresh builds in a
                  # used app differ by up to 18, one extra ceiling light by 35 and more, a missing small object by 80 and more


def _state_parts(S) -> dict:
    """The quantities rcb_robodojo.Session.state_sha hashes, kept apart: rigid bodies (path -> pos, quat), particle
    points, the robots' joints. And, for the reuse check only (not hashed), the scene's visible lights: what the cameras
    see depends on them, and no body pose does."""
    from pxr import UsdGeom, UsdLux, UsdPhysics
    import omni.physx
    import omni.usd
    stage = omni.usd.get_context().get_stage()
    px = omni.physx.get_physx_interface()
    bodies, parts, joints, flat, active, lights = {}, [], [], [], [], []
    for prim in stage.Traverse():
        if prim.HasAPI(UsdLux.LightAPI) and UsdGeom.Imageable(prim).ComputeVisibility() != UsdGeom.Tokens.invisible:
            at = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(0).ExtractTranslation()
            power = prim.GetAttribute("inputs:intensity").Get()
            lights.append([str(prim.GetTypeName()), round(float(power or 0), 3), [round(float(x), 3) for x in at]])
        if prim.HasAPI(UsdPhysics.RigidBodyAPI):
            tr = px.get_rigidbody_transformation(str(prim.GetPath()))
            if tr and tr.get("ret_val"):
                bodies[str(prim.GetPath())] = (list(tr["position"]), list(tr["rotation"]))
                flat += list(tr["position"]) + list(tr["rotation"])
                if float(np.max(np.abs(tr["position"]))) < PARKED_ABS_M:
                    active += list(tr["position"]) + list(tr["rotation"])
        elif prim.GetTypeName() in ("Points", "Mesh") and prim.HasAttribute("physxParticle:particleEnabled"):
            pts = UsdGeom.PointBased(prim).GetPointsAttr().Get()
            if pts is not None:
                a = np.asarray(pts, dtype=np.float64).ravel().tolist(); parts += a; flat += a; active += a
    for r in S.env.robot_manager.robot_list:
        j = S.env.robot_manager.get_joint(r, env_idx_list=[0])[0]
        if j is not None:
            a = np.asarray(j, dtype=np.float64).ravel().tolist(); joints += a; flat += a; active += a
    h = lambda v: hashlib.sha1(np.round(np.asarray(v, dtype=np.float64), 9).tobytes()).hexdigest()[:16]  # noqa: E731
    return {"bodies": bodies, "particles": parts, "joints": joints, "lights": sorted(lights), "sha": h(flat),
            "sha_active": h(active)}


def _images(S) -> dict:
    """The session's first camera images as block means (the agent's first observation reads the same cached images)."""
    out = {}
    for cam, v in sorted(S.observe()["vision"].items()):
        rgb = next((v[k] for k in ("rgb", "colors", "color") if k in v), None)
        if rgb is not None:
            a = np.asarray(rgb)[..., :3].astype(np.float64)
            h, w = a.shape[0] // BLOCK_PX, a.shape[1] // BLOCK_PX
            a = a[:h * BLOCK_PX, :w * BLOCK_PX].reshape(h, BLOCK_PX, w, BLOCK_PX, 3).mean(axis=(1, 3))
            out[cam] = np.round(a, 1).ravel().tolist()
    return out


def _kind(path: str) -> str:
    """The body's kind: its path without spawn counters (RoboDojo names a spawned object <name>_<env>_<n>, and a body
    can sit below one, e.g. .../conveyor_1_6/ConveyorTrack/Belt): the last _<n> of every path segment dropped."""
    import re
    return re.sub(r"_\d+(?=/|$)", "", path)


def _rot(q, q2) -> float:
    dot = min(1.0, abs(float(np.dot(q, q2)) / (np.linalg.norm(q) * np.linalg.norm(q2) or 1.0)))
    return 2.0 * float(np.arccos(dot))


def _compare(a: dict, b: dict) -> dict:
    """a = the fresh build's start state, b = the reused env's. RoboDojo's reload spawns the layout's objects again and
    parks the previous episode's off-screen (scene_manager.relocate_stale_objects), so bodies are matched by kind and
    pose, not by name: every body of the fresh build needs a body of the same kind within TOL (closest first); every
    body of b left over must be parked, PARK_M or more from every body of the fresh build. Joints and particles: TOL."""
    if len(a["particles"]) != len(b["particles"]) or len(a["joints"]) != len(b["joints"]):
        return {"ok": False, "why": "joint / particle count differs",
                "joints": [len(a["joints"]), len(b["joints"])], "particles": [len(a["particles"]), len(b["particles"])]}
    # globally closest pairs first (pairs of one kind only), so a parked body never takes a placed body's partner
    pairs = sorted((float(np.linalg.norm(np.subtract(p, p2))), k, k2) for k, (p, _q) in a["bodies"].items()
                   for k2, (p2, _q2) in b["bodies"].items() if _kind(k2) == _kind(k))
    free, done, worst = dict(b["bodies"]), set(), None
    dp = dr = 0.0
    for d, k, k2 in pairs:
        if k in done or k2 not in free:
            continue
        done.add(k)
        if d >= dp:
            worst = [k.rsplit("/", 1)[-1], k2.rsplit("/", 1)[-1], round(d, 5)]
        dp = max(dp, d); dr = max(dr, _rot(a["bodies"][k][1], free.pop(k2)[1]))
    missing = sorted(set(a["bodies"]) - done)
    ref_pos = np.array([p for p, _ in a["bodies"].values()]) if a["bodies"] else np.zeros((0, 3))
    unparked = [k for k, (p, _q) in free.items()
                if len(ref_pos) and float(np.min(np.linalg.norm(ref_pos - np.asarray(p), axis=1))) < PARK_M]
    dj = float(np.max(np.abs(np.subtract(a["joints"], b["joints"])))) if a["joints"] else 0.0
    dpt = float(np.max(np.abs(np.subtract(a["particles"], b["particles"])))) if a["particles"] else 0.0
    lights = a["lights"] == b["lights"]
    ia, ib = a.get("images") or {}, b.get("images") or {}
    di = {c: float(np.max(np.abs(np.subtract(ia[c], ib[c])))) for c in ia if c in ib}
    images = set(ia) == set(ib) and all(x <= TOL["image"] for x in di.values())
    ok = lights and images and not missing and not unparked and dp <= TOL["pos_m"] and dr <= TOL["rot_rad"] and dj <= TOL["joint"] and dpt <= TOL["particle_m"]
    return {"ok": ok, "max_pos_m": dp, "max_rot_rad": dr, "max_joint": dj, "max_particle_m": dpt, "n_bodies": len(a["bodies"]),
            "max_image_block": di, "lights_equal": lights, "n_lights": [len(a["lights"]), len(b["lights"])],
            "n_parked": len(free) - len(unparked), "missing": missing[:8],
            "unparked": {k.rsplit("/", 1)[-1]: [round(float(x), 4) for x in free[k][0]] for k in unparked[:8]},
            "worst": worst}

def prewarm(holder: dict) -> None:
    if SRV not in sys.path:
        sys.path.insert(0, SRV)
    M = importlib.import_module("rcb_robodojo")
    holder["app"] = M._launch_app()
    print("[robodojo plugin] Kit booted", flush=True)


def _key(task, inst, depth, physx) -> str:
    phys = dict((inst or {}).get("physics") or {}) if physx is None else dict(physx)
    return json.dumps([task, bool(depth), phys], sort_keys=True)


REF_DIR = "/cache/efe-ref-states"   # the service's cache volume: references shared by the instance's workers
NOREUSE = ".noreuse2"             # the marker of an instance whose resets fail; the number changes with the way a reset is done


def _gpu() -> str:
    try:
        import torch
        return torch.cuda.get_device_name(0)
    except Exception:  # noqa: BLE001
        return "?"


def _ikey(S) -> str:
    """The instance on this GPU model (a fresh build's state differs between GPU models)."""
    return hashlib.sha256(json.dumps([_key(S.task, S.inst, S.depth_enabled, S.physx), (S.inst or {}).get("layout"), _gpu()],
                                     sort_keys=True).encode()).hexdigest()[:24]


def _ref(holder: dict, ikey: str):
    r = holder.setdefault("refs", {}).get(ikey)
    if r is None:
        try:
            r = json.load(open(os.path.join(REF_DIR, ikey + ".json")))
            if "images" not in r:           # written before the check covered lights and images: a new fresh build replaces it
                return None
            r["bodies"] = {k: (v[0], v[1]) for k, v in r["bodies"].items()}
            holder["refs"][ikey] = r
        except (OSError, ValueError):
            return None
    return r


def _put_ref(holder: dict, ikey: str, cur: dict) -> None:
    holder.setdefault("refs", {})[ikey] = cur
    try:
        os.makedirs(REF_DIR, exist_ok=True)
        tmp = os.path.join(REF_DIR, f".{ikey}.{os.getpid()}")
        with open(tmp, "w") as f:
            json.dump(cur, f)
        os.replace(tmp, os.path.join(REF_DIR, ikey + ".json"))
    except OSError:
        pass


def _noreuse(holder: dict, ikey: str) -> bool:
    return ikey in holder.setdefault("noreuse", set()) or os.path.exists(os.path.join(REF_DIR, ikey + NOREUSE))


def _reset_allowed(env: dict, inst: dict | None) -> bool:
    """Seed resets are opt-in (EFE_SEED_RESET = "1" in the service spec's [runtime] env) and never used for a task whose own
    resets are not bit-identical (instance.json "determinism": "verdict"): its reset could not be checked exactly."""
    return env.get("EFE_SEED_RESET", os.environ.get("EFE_SEED_RESET")) == "1" and (inst or {}).get("determinism") != "verdict"


def _set_noreuse(holder: dict, ikey: str, rec: dict) -> None:
    """A seed reset of this instance failed the start check: its later sessions get a fresh build (in the booted app)."""
    holder.setdefault("noreuse", set()).add(ikey)
    try:
        os.makedirs(REF_DIR, exist_ok=True)
        with open(os.path.join(REF_DIR, ikey + NOREUSE), "w") as f:
            json.dump(rec, f)
    except OSError:
        pass


def _drop_render_products(cm) -> None:
    """RoboDojo's capture_manager.reset() creates another set of render products (one per camera) at every episode reset; it
    reads only the first set but renders them all. On a reused env every seed reset would slow down the later steps, and
    the set it reads would carry the previous session's temporal history into the first images (objects moved back by the reset
    are missing there). Drop the old set as the env's close() does: the reset then creates one new set, as in a fresh build."""
    for view in cm.tiled_cameras:
        for annotator in view._annotators.values():
            annotator.detach([view._render_product_path])
    for rp in cm.tiled_render_products:
        rp.destroy()
    for x in (cm.tiled_cameras, cm.tiled_render_products, cm.annotator, cm.annotator_type, cm.annotator_device, cm._output_buffers):
        x.clear()


def _restart_physics(e, layout: dict) -> None:
    """Back to the point where a fresh build starts its physics (about 1 s; Kit, the robots' USD, the planners stay).

    RoboDojo's own reload keeps the physics scene: the previous episode's bodies are destroyed or parked off-screen in it,
    and articulated objects are never spawned again. CPU PhysX without enhanced determinism depends on the bodies in the
    scene and their order, so an episode after such a reload started within 1e-6 m of a fresh one and still ended elsewhere
    under the same actions (insert_key: another verdict). So: stop the simulation (the physics scene is released), delete every
    object and fixture of the previous episode, spawn the articulated ones as SceneManager.initialize() does, and play."""
    from isaacsim.core.utils.prims import delete_prim, is_prim_path_valid
    sm, lm, sim = e.scene_manager, e.scene_manager.layout_manager, e.sim.sim
    sim._disable_app_control_on_stop_handle = True      # Isaac Lab would wait for a user to press play; sim.reset() clears it
    sim.stop()
    for i in range(int(e.num_envs)):
        for objs in (sm._rigid_and_dynamic_objects[i], sm._articulation_objects[i], sm._geometry_objects[i], sm._garment_objects[i],
                     sm._fluid_objects[i]):
            for obj in list(objs.values()):
                path = getattr(obj, "usd_prim_path", None) or getattr(obj, "_prim_path", None) or obj.prim_path
                if is_prim_path_valid(path):
                    delete_prim(path)
            objs.clear()
        sm.delete_fixture_prims(i, "Table")
        sm._tables[i] = None
        # RoboDojo's reload deletes <env>/Room, but its rooms live under <env>/Rooms: every reload would add one more room
        # with its ceiling light, and the camera images would get brighter from session to session
        if is_prim_path_valid(f"{sm.env_roots[i]}/Rooms"):
            delete_prim(f"{sm.env_roots[i]}/Rooms")
    sm.pending_initialization.clear()
    lm._object_id_counters = lm._far_idx = 0            # the objects get the names a fresh build gives them
    first = {"articulation"} | ({"rigid"} if sm.device.type == "cuda" else set())
    for i in range(int(e.num_envs)):
        lm.set_saved_layout(i, copy.deepcopy(layout))
        sm.config[f"env{i}"] = lm.load_saved_layout(i)
        sm._set_env_seed(i)
        sm.spawn_scene_objects(env_id=i, exclude_types=list(set(sm.spawnable_object_types) - first))
    sm.setup_scene = True                               # the next reload takes these objects over instead of loading the layout again
    sim.reset()


def before_session(holder: dict, env: dict) -> None:
    if SRV not in sys.path:
        sys.path.insert(0, SRV)
    M = importlib.import_module("rcb_robodojo")
    if holder.get("app") is not None:
        M._APP = holder["app"]
    orig_make_env = M.Session._make_env

    def _make_env(self, seed: int):
        key = _key(self.task, self.inst, self.depth_enabled, self.physx)
        cached = holder.get("env")
        if cached is not None and (not _reset_allowed(env, self.inst) or _ref(holder, _ikey(self)) is None or _noreuse(holder, _ikey(self))):
            # seed resets are off, or an instance with no fresh-build reference in this service (no check possible), or one whose seed
            # reset failed the check before: build it fresh in this process (Kit stays booted); a fresh build becomes
            # the reference for later seed resets
            print("[robodojo plugin] seed reset off, or no reference start state for this instance: fresh env build "
                  "in the booted app", flush=True)
            try:
                cached["env"].close()
            except Exception as exc:  # noqa: BLE001
                print(f"[robodojo plugin] closing the old env: {exc!r}", flush=True)
            holder["env"] = cached = None
        if cached is None:
            e = orig_make_env(self, seed)
            holder["env"] = {"key": key, "env": e, "robodojo_step_lim": self.robodojo_step_lim}
            holder["_reused"] = False
            holder["app"] = M._APP
            return e
        if cached["key"] != key:
            raise RuntimeError("robodojo plugin: a worker holds another task's environment (reuse.level must be seed)")
        e = cached["env"]
        holder["_reused"] = True
        if getattr(e, "scene_manager", None) is not None:
            _restart_physics(e, self.inst["layout"])
        if getattr(e, "capture_manager", None) is not None:
            _drop_render_products(e.capture_manager)
        self.robodojo_step_lim = cached["robodojo_step_lim"]
        if M.STEP_LIMIT is not None and M.STEP_LIMIT != self.robodojo_step_lim:
            raise RuntimeError(f"RCB_STEP_LIMIT={M.STEP_LIMIT} is not {self.task}'s step_lim ({self.robodojo_step_lim})")
        cap = self.robodojo_step_lim if M.STEP_LIMIT is not None else M.MAX_ACTIONS
        e.step_lim = cap
        self.step_lim = cap
        if M.AGENT_END:
            if self.task not in M.END_JUDGEMENT:
                raise RuntimeError(f"RCB_AGENT_END=1, but END_JUDGEMENT does not say how {self.task}'s episode is judged at its end")
            e._rcb_goal = [False] * int(e.num_envs)
            e._rcb_end_stage, e._rcb_end_popped = [None] * int(e.num_envs), [False] * int(e.num_envs)
            e.is_episode_end = types.MethodType(M._hidden_episode_end, e)
        print(f"[robodojo plugin] seed reset: reusing the loaded {self.task} environment", flush=True)
        return e

    M.Session._make_env = _make_env

    # The start-state check (server.py compares Session.instance_sha with instance.json's state_sha, exact). A fresh build
    # in this worker is checked as is and its state kept as the reference; a reused env passes when its start state is
    # within TOL of that reference and has its hash. Only the first state_sha() of a
    # session (the instance check in Session.__init__) is affected; every later call (live_sha, status) hashes the real state.
    orig_sha = M.Session.state_sha
    first = {"done": False, "refused": None}

    def state_sha(self) -> str:
        if first["done"]:
            # later calls (status, the dump's live_sha): the state as a fresh process would hash it, i.e. without the
            # parked bodies of earlier sessions; the parts go to data/final_state.json (the last call = the dump's)
            cur = _state_parts(self)
            try:
                with open(os.path.join(env.get("RCB_DATA", "/data"), "final_state.json"), "w") as f:
                    json.dump({"bodies": {k: v for k, v in cur["bodies"].items() if max(abs(x) for x in v[0]) < PARKED_ABS_M},
                               "joints": cur["joints"], "particles": cur["particles"], "lights": cur["lights"],
                               "sha_active": cur["sha_active"]}, f)
            except OSError:
                pass
            return cur["sha_active"]
        first["done"] = True
        cur = {**_state_parts(self), "images": _images(self)}
        ikey = _ikey(self)
        ref = _ref(holder, ikey)
        rec = {"reused": bool(holder.get("_reused")), "sha": cur["sha"], "tol": TOL}
        if not holder.get("_reused"):
            _put_ref(holder, ikey, cur)
            out = cur["sha"]
            if first["refused"]:
                rec["refused_reset"] = first["refused"]
        elif ref is not None:
            cmp_ = _compare(ref, cur)
            if cmp_["ok"] and cur["sha"] != ref["sha"]:
                # within tolerance is not enough: the same actions can end elsewhere (_restart_physics)
                cmp_.update(ok=False, why="not bit-identical to the fresh build's start state")
            rec.update(cmp_, ref_sha=ref["sha"])
            out = ref["sha"] if cmp_["ok"] else cur["sha"]
            if not cmp_["ok"]:
                _set_noreuse(holder, ikey, {k: v for k, v in rec.items() if k != "tol"})
                first["refused"] = {k: v for k, v in rec.items() if k != "tol"}
        else:
            # another instance (seed): no fresh build of it here; the adapter's exact check on the state without the
            # parked bodies (the hash a fresh process computes has none)
            rec["why"] = "no fresh reference for this instance in this worker: exact check without the parked bodies"
            out = cur["sha_active"]
        rec["reported_sha"] = out
        try:
            with open(os.path.join(env.get("RCB_DATA", "/data"), "reuse_check.json"), "w") as f:
                json.dump(rec, f)
        except OSError:
            pass
        print(f"[robodojo plugin] start-state check: {json.dumps({k: v for k, v in rec.items() if k != 'tol'})}", flush=True)
        return out

    M.Session.state_sha = state_sha

    # A refused seed reset (or one that raises) costs a fresh env build, not the trial: before the service answers anything, the session is
    # constructed again. The instance is marked by then, so _make_env builds it fresh in the booted app, and
    # the adapter's exact check applies to that build.
    orig_init = M.Session.__init__

    def __init__(self, *a, **k):
        holder["_reused"] = False
        try:
            orig_init(self, *a, **k)
        except Exception as exc:  # noqa: BLE001
            # RoboDojo's reload can fail on a used env (fill_egg_holder: its articulated holder is not found again)
            if not holder.get("_reused") or first["refused"]:
                raise
            import traceback
            traceback.print_exc()
            first["refused"] = {"reused": True, "ok": False, "why": f"the reset raised {type(exc).__name__}: {str(exc)[:200]}"}
            _set_noreuse(holder, _ikey(self), first["refused"])
        if first["refused"]:
            print("[robodojo plugin] the seed reset failed: building this session's env fresh", flush=True)
            first["done"] = False
            self.__dict__.clear()
            orig_init(self, *a, **k)

    M.Session.__init__ = __init__


def after_session(holder: dict) -> None:
    pass
