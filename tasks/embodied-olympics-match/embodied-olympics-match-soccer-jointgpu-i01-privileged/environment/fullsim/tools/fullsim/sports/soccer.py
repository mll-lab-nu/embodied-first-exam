"""Humanoid robot soccer 2 v 2 at the joint level, the GPU resource tier: the privileged twin of
embodied-olympics-match-soccer-jointgpu-i01-realtime (coach format, level 5 = the learned joint-level team, seed 101, S = 10, 14400 s).

The twin's rules, referee, opponent, joint-level action layer and S = 10 clock are unchanged; the twin's observation
already holds the ball's and every robot's truth (RCB_SOCCER_FULLSTATE), the privileged setting adds the whole MuJoCo
state and the development rights (the full simulator, whole-match reset). Nothing of sports/soccer changes (H.7).
"""
from __future__ import annotations

SPORT = "soccer"
FORMAT = "match"
SEATS = ("A",)
ACTION_LEVEL = "low"                    # the joint level (12 leg joint targets per robot every 20 ms)
LEVELS = (1, 2, 3, 4, 5)                # sport.toml: the scripted levels and the learned teams (5: the twin's)
SOURCE_TASK = "soccer-match-wallclock-program-lowlevel-standard"
FAMILY = "soccer-jointgpu"
METADATA_FAMILY = "soccer_jointmatch"   # the twin's [metadata] family
ROBOT = "booster-t1"
INSTANCES = {"i01": {"level": 5, "seed": 101}}
SLOWDOWN = 10                           # the twin's RO_SLOWDOWN
CUTOFF_S = 14400                        # the twin's [agent] timeout_sec
EVERY = 1                               # a view every control step (20 ms of game time)
MAX_COMMANDS = 2                        # one command per robot per view
READY_TIMEOUT_S = 300                   # the twin's READY_TIMEOUT_S
REPLAY_TIMEOUT_S = 600                  # the twin's RO_REPLAY_TIMEOUT_S
VIDEO_TIMEOUT_S = 1800                  # the twin's RCB_VIDEO_TIMEOUT_S
# two halves of 300 s of game time at S = 10 are 6000 s of wall time; stoppages, a shoot-out and the service's lag
MATCH_WALL_S = 10800
IMAGE = "ghcr.io/mll-lab-nu/efe:embodied-olympics-match-soccer-0.1.0@sha256:b6fbfae73399a7daee9c623eb34cfe18de63b458349b5a2b9d122c00e9f1602b"
RESOURCES = {"min_cpus": 6.0, "min_memory_gb": 16.0, "verifier_min_cpus": 6.0, "verifier_min_memory_gb": 12.0, "gpus": 1}
DESCRIPTION = "humanoid robot soccer 2 v 2 at the joint level (coach format) against the learned joint-level team, GPU tier"
TRUTH_DOC = '`view["truth"]` is the state of the formal match at the step of the view, nothing later, in your team\'s frame (you\nattack +x): `ball` [x, y, z] and `ball_v`, `robots` (`us1`, `us2`, `them1`, `them2`: x, y, yaw, fallen, bench) - the\nsame fields as the twin\'s observation `truth` - plus `k` (control step) and `qpos`, `qvel` (the whole MuJoCo state:\nall four robots\' joints and the ball). `view["state"]` is the twin\'s observation: per robot of yours its joint state\n(joint_pos, joint_vel, trunk_quat, gyro, ...), the referee, the stoppages.'
NOTES_DOC = 'The joint level: per robot (entity "1", "2") `{"type": "joints", "q": [12 leg joint targets, rad]}` for the next 20 ms\ncontrol step, or `{"type": "traj", "k0": K, "q": [[12], ...]}`; each row is limited to the joint speed and ranges,\nthen PD every 2 ms, then the motors (`Session.spec()`: joint_level). A view comes every control step (20 ms of game\ntime, 0.2 s of wall time at S = 10); answer with up to 2 commands (one per robot). The opponent, level 5, is the\ntwin\'s learned joint-level team (sports/soccer/rl_joint.py; numpy); its learned weights (rl/joint/) and the\nreleased walking policy (models/robot/) are withheld from your copy and the verifier\'s public copy: in development\nthe robots the world itself moves do not walk (their joints hold the stance); the formal match plays the real level-5 team. Your program runs in the verifier on\nthe CPU with 2 GiB of address space: deploy what you learn as numpy (or plain Python) inference.\n\nResource tier: CPU + GPU. Your container has one NVIDIA GPU (12 GiB of its memory) and the twin\'s training stack:\n`/opt/train/bin/python` (mjlab 1.6.0 on MuJoCo Warp, PyTorch with CUDA, rsl_rl), the full 2 v 2 match world on the GPU\n(`/opt/robot/train2v2/soc_mjlab.py`) and one T1 on the GPU (`/opt/robot/train/hum_mjlab.py`); the twin\'s seat toolkit\nis at `/opt/robot`. The formal match is the same in both tiers (CPU, in the verifier); the twin\n`embodied-olympics-match-soccer-jointcpu-i01-privileged` is this task with CPUs only.'


def truth(match):
    w = match.w
    out = dict(w.truth_full("A"))       # the twin's own full-state field (its observation's `truth`), team A's frame
    out.update(k=int(w.k), qpos=[float(x) for x in w.d.qpos], qvel=[float(x) for x in w.d.qvel])
    return out


# Issue #631: the learned locomotion weights (the opponent's gait and plan, rl/joint/; the released walking policy,
# models/robot/lower_t1_control.pt) are withheld from the agent's copy of the simulator and from the verifier's public
# copy (/opt/dev): a joint-level program walks with its own controller. Only the verifier's trusted copy, which plays
# the formal match, has them. Where they are missing, every robot the world itself would move does not walk (its joints hold a pose): the
# walking policy acts 0 (the default pose) and the opponent's gait acts 0 (Booster's stance).
WITHHELD = ("models/robot/lower_t1_control.pt", "rl/joint/v1/gait.npz", "rl/joint/v2/gait.npz", "rl/joint/v2/plan.npz")


def _stand_in_withheld():
    import os
    import sys
    from pathlib import Path

    import numpy as np

    here = Path(__file__).resolve().parents[3] / "sports" / SPORT
    if all((here / f).is_file() for f in WITHHELD) or not (here / "soccer.py").is_file():
        return
    if str(here) not in sys.path:
        sys.path.insert(0, str(here))
    import rl_joint
    import soccer

    class Standing:
        """The withheld walking policy's stand-in: no action (the robot holds the default pose)."""

        def eval(self):
            return self

        def __call__(self, obs):
            import torch
            return torch.zeros((obs.shape[0], 12), dtype=torch.float32)

    policy_init = soccer.Policy.__init__

    def init(self, *a, **kw):
        import torch
        real = torch.jit.load

        def load(path, *x, **y):
            return Standing() if not os.path.isfile(path) else real(path, *x, **y)
        torch.jit.load = load
        try:
            policy_init(self, *a, **kw)
        finally:
            torch.jit.load = real

    gait_init, gait_call = rl_joint.Gait.__init__, rl_joint.Gait.__call__

    def ginit(self, path):
        self.withheld = not os.path.isfile(path)
        if not self.withheld:
            gait_init(self, path)
        else:
            self.scale, self.hz = 0.6, 1.6

    def gcall(self, x):
        return np.zeros(12) if self.withheld else gait_call(self, x)

    soccer.Policy.__init__, rl_joint.Gait.__init__, rl_joint.Gait.__call__ = init, ginit, gcall


_stand_in_withheld()
