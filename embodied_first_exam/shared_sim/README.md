# Shared simulators in EFE

Many trials can use one simulator container instead of starting one each. The code is [`simshare/`](../../simshare/README.md), a package that knows nothing
of EFE: its input is a task directory. No task, image or check needs it, and without that folder every task runs as it always did. What EFE adds:

| File | What |
|---|---|
| `scripts/shared_sim.py` | what was compared, seeds (`task_seed.py`), the files of files-only images from this repository; `attach-dir` and `order` for `run_agent_batch.sh` |
| `services/shared_sim.toml` | what is known about each suite: what was compared, on what card, with which result; and the suites that are off (none) |
| `scripts/check_shared_sim.py` | the comparison with the tasks' own containers |
| `plugins/robodojo.py` | a plugin of `simshare` that keeps Isaac's app open for RoboDojo |

## Use it

```bash
export EFE_SIMD_STATE=~/.cache/efe-simd
python3 scripts/shared_sim.py up --engine podman [--gpu 0]
efe run ... --shared-sim                                 # or EFE_SHARED_SIM=1 with run_agent_batch.sh
```

With the switch on, **every standard and realtime task shares that can**, compared or not. The run names the suites that share without a comparison
(`python3 scripts/shared_sim.py suites` says what was compared). `EFE_SHARED_SIM_SUITES` limits it to the suites it names. Without the switch nothing changes.

Every trial gets a new simulator process, and nothing is lost when sharing does not work:

- A task that can't share keeps its own container (four match tasks so far: their simulator shares a volume with another service). The log says why.
- A session that does not open (the simulator does not come up, no place, no broker): the task's own server starts in the task's own container, before the service's
  port is open. `env_session.json` says `"process": "own container"` and why, and so does the run's log. What it costs is the time the shared start took: seconds after an
  error, at most the task's own startup limit when the simulator hangs. The agent's clock runs meanwhile, as in any slow start.
- No broker answering when the run starts: everything as without the switch.

Each trial still has its `sim` container, which only forwards. So with a new process per trial little is saved; the gain comes with processes that stay open.

From a program (training, data collection):

```python
import sys; sys.path[:0] = [EFE, f"{EFE}/scripts"]
import shared_sim
from simshare.client import Sims

with Sims(state, seeds=shared_sim.seeds, find=shared_sim.find, files=shared_sim.files, reuse=shared_sim.reuse_of) as sims:
    s = sims.open("myosuite-arm-reach-i00-standard", seed=1)
```

`reuse_of` reads `EFE_SHARED_SIM_REUSE`: `1` starts sessions from a process that stays open where the suite was compared, `imports` or `start` for every
suite ([what that is](../../simshare/README.md#processes-that-stay-open)).

## What was compared

`scripts/check_shared_sim.py --reuse start --suites <suite>`: the same actions in the task's own container and in a shared one. "Equal" is every camera
image, the proprioception, steps, verdict and start hash; also after a session of another task, after a killed and after a dropped one. The actions are small moves: no
success is among them.

**On the suite's published image:** none yet. Those images were not on the test host.

**On an image built on the test host** (standard tasks, CPU, one busy aarch64 host):

| Suite | Sessions equal | Start in the own container, median | Memory added by 1, 2, 4 sessions of one task (PSS, MB) |
|---|---|---|---|
| myosuite | 48 of 48, all 22 tasks | 1.1 s | 714, 1436, 2872 with a new process each; 682, 1377, 2753 from an open one |
| embodied-olympics-fun | 101 of 101, 49 of 79 tasks. The other 30: the local image does not rebuild their frozen start, in their own container either | 2.4 s | 509, 970, 1892; 269, 522, 1026 |
| RoboDojo port (MuJoCo, not in this repository) | 102 of 102, 49 tasks | 4.6 s | 673, 1325, 2609; 329, 661, 1322 |

These runs used the code as it was before it moved to `simshare/`; the move changed names and paths. MyoSuite was compared once more
after it: 48 of 48 sessions equal again. Its reference solution (arm-reach) under plain Harbor, under Harbor with an attached copy, and from a program: every
verdict success, every end state the same.

For these suites the gain is memory and containers; a start is seconds of a trial of minutes. Start of a session, median in seconds, four tasks each, one session at a
time:

| Suite | New process | Loaded libraries (`imports`) | Making a kept start | From it (`start`) |
|---|---|---|---|---|
| myosuite | 0.83 | 0.42 | 0.58 | 0.32 |
| embodied-olympics-fun | 2.18 | 1.60 | 1.89 | 0.35 |

Another seed of a task is another start, so its first session costs what "making a kept start" says: 0.26 and 1.54 s more than a repeated seed.

**Not compared:**

| Suites | What to expect |
|---|---|
| autobio, dexhand, dexjoco, embodied-olympics-match, embodied-safety-exam, libero-max, metaworldplus, robocasa, robocasa-gr1, robocasa365, roboengineer, vlabench | `start` (CPU) |
| abc-sim, bigym2, dextoolbench, humanclaw, humanoidbench, kinder, molmospaces, mujoco-playground, pandadyn, roboarc, robopaint, robotwin-2, robowits | `imports`. `start` only where the GPU is first opened after the scene is built. PandaDyn on a real GPU: always `imports` (SAPIEN opens Vulkan with the scene). By success rate |
| ambench, behavior-1k, embodiedswe, ispatialgym, labutopia, maniguard, robodojo, robolab, yamlab | Isaac's app starts on the GPU before the scene and can't be forked: they need a plugin |

The `sim` service of every standard and realtime task can be read, and its start command is known (`scripts/tests/test_shared_sim.py`).

## RoboDojo: fresh scene or seed reset

| Mode | Setting | What a worker keeps | Session start | Trials/h (per-trial path in the same measurement) |
|---|---|---|---|---|
| fresh scene (default) | none | the booted Kit app | 32-50 s | 116 and 114 (46) |
| seed reset | `env = {"EFE_SEED_RESET": "1"}` in the plugin's settings | the Kit app and the task's env | 8-9 s | 179 and 183 (46) |

Measured on one RTX PRO 6000 Blackwell: align-blocks, 200 replayed steps without an agent, 12 trials per batch, 2 at a time,
the first two sessions' cold start included; all 60 trials ended in the same state, bit for bit. Not measured in these modes on an L40S.

A seed reset restarts the physics scene without the previous episode's objects. RoboDojo's own reload keeps them (parked or
destroyed) in that scene, and the same actions could then end elsewhere than in a fresh scene (seen on insert-key) although
the start poses agreed within 1e-6 m. A reset is kept only when its start state has the hash of this service's fresh build;
one that raises or differs is replaced by a fresh build in the same session (`refused_reset` in data/reuse_check.json), and
that instance's later sessions are built fresh too. Tasks whose own resets are not bit-identical (`"determinism": "verdict"`
in instance.json) are always built fresh. Over the 37 core tasks (fresh scene, then reset, same actions) 31 resets matched the
fresh scene at the start and the end (5 of them over a 50-step arm motion only), 4 were refused, and 2 were within tolerance but not
identical; those 2 are among the tasks now always built fresh.

Known hang: a renderer that loses the GPU (`ERROR_DEVICE_LOST` in server.log) can leave Kit hanging instead of exiting. The
task's startup limit (`RCB_STARTUP_TIMEOUT_S`, 1800 s) then ends the process and the session starts again in a new worker, so
such a trial opens about 30 min late (seen once, in a fresh build). The limit is part of each task's per-trial environment and
allows for slow cold starts, so the service does not shorten it.

## What the move to `simshare` dropped

- `services/myosuite.toml` and its workers that ran one task after another in one Python process: a start took 0.27 s against 0.98 s in the own container, over 42 sessions.
  A forked session starts from a clean process instead.
- `services/robodojo.toml`. Its settings are the plugin's now: `attach(..., plugin={"path": ".../plugins/robodojo.py", "level": "seed", "processes": 3, "shm_gb": 32, ...})`.
  The plugin was not run on a GPU since.
- The service digests and the commands on them (`digest`, `classes`, `check`, `build`, `spec-json`), the prewarmed worker for the next task (`hint`), `bench.py`,
  and `selftest.py`, whose cases are in `simshare/tests/`.
