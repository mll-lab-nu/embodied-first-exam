"""RoboDojo (Isaac Sim 5.1 / Isaac Lab) reuse plugin: the worker boots Kit once (prewarm) and keeps the task's
environment between sessions of the same task (seed reset).

No adapter file changes: before each session the worker has dropped every /srv module, so the adapter's
`import rcb_robodojo as M` imports it fresh with the session env (AGENT_END, STEP_LIMIT, ... re-read). This plugin imports
it first and patches two things on that fresh module:
- M._APP = the booted Kit app (M._launch_app() then returns it instead of launching a second app);
- Session._make_env: for the same (task, depth, physics) as the cached env it returns that env after redoing the
  per-session tail of _make_env (the step cap, the agent-end hooks bound to the new module); Session.__init__ then
  injects the session's frozen layout (instance.json) and runs the full RoboDojo episode reset (scene reload, robot
  reset, settling steps), and checks the start state hash against instance.json as for a fresh process
  (instance_exact; owner D5 12-23: Standard mode needs the verdict-relevant start state within tolerance).
A session of another task never reaches here (spec reuse.level = seed: sessiond gives it another worker)."""
from __future__ import annotations
import importlib, json, sys, types

SRV = "/srv"


def prewarm(holder: dict) -> None:
    if SRV not in sys.path:
        sys.path.insert(0, SRV)
    M = importlib.import_module("rcb_robodojo")
    holder["app"] = M._launch_app()
    print("[robodojo plugin] Kit booted", flush=True)


def _key(task, inst, depth, physx) -> str:
    phys = dict((inst or {}).get("physics") or {}) if physx is None else dict(physx)
    return json.dumps([task, bool(depth), phys], sort_keys=True)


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
        if cached is None:
            e = orig_make_env(self, seed)
            holder["env"] = {"key": key, "env": e, "robodojo_step_lim": self.robodojo_step_lim}
            holder["app"] = M._APP
            return e
        if cached["key"] != key:
            raise RuntimeError("robodojo plugin: a worker holds another task's environment (reuse.level must be seed)")
        e = cached["env"]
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


def after_session(holder: dict) -> None:
    pass
