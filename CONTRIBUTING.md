# Contributing

Thank you for helping build Embodied First Exam ([site](https://www.embodied-first-exam.ai),
[Discord](https://discord.gg/AhC6utNyfk)). Tasks follow the protocol in [docs/protocol/](docs/protocol/README.md).
Reviewers follow [docs/REVIEWING.md](docs/REVIEWING.md). Everyone follows the [code of conduct](CODE_OF_CONDUCT.md).
Report security problems privately ([SECURITY.md](SECURITY.md)).

Only the repository's collaborators can open pull requests. If you are not one, open an issue or e-mail us (see the
[contribute page](https://www.embodied-first-exam.ai/contribute/)); a maintainer then opens the pull request with your
work.

## What makes a good task

We look for tasks that are:

1. **Challenging.** Today's best coding agents rarely solve it, judged by frontier models' success rate in standard
   mode.
2. **Valid.** The task can be solved. A reference solution (the oracle) passes the verifier, the program that decides
   success with no learned judge, and doing nothing (`nop`) fails it. A frontier model can usually solve it in
   privileged mode, which removes the difficulty of perception and of the robot's interface. Privileged mode may offer
   "magical" actions, such as attaching an object to the gripper or teleporting it, and give the agent extra
   information. A task without an oracle is reviewed by hand ([Tasks without an oracle](#tasks-without-an-oracle)).
3. **Meaningful.** Human experts watch videos of the task being completed and confirm that it tests the intended skill
   and that what the verifier counts as success would count as success on a real robot.

As a current guide, not a hard cutoff: a frontier model succeeds less than 10% of the time in standard mode and more
than 50% of the time in privileged mode. None of the three criteria has a strict numeric gate; the review weighs them
task by task.

## Kinds of pull requests

| Kind | What it may change | Before you start |
|---|---|---|
| **New benchmark** | `tasks/<benchmark>/<its tasks>`, `images/<sim>/`, `tasks/<benchmark>/README.md` (and, if needed, `embodied_first_exam/benchmarks/<benchmark>/`, `ci_checks/benchmarks/<benchmark>/`) | an approved [benchmark proposal](.github/ISSUE_TEMPLATE/benchmark-proposal.yml) |
| **Tasks for an existing benchmark** | the same, without `images/` | — |
| **Task fix** | the affected task directories | describe the loophole or bug it fixes; include agent runs from before and after the fix |
| **Shared files / protocol** | `docs/protocol/`, `docs/TAXONOMY.md`, `ci_checks/`, `.github/`, shared `scripts/`, `README.md` | a [protocol-change issue](.github/ISSUE_TEMPLATE/protocol-change.yml) for protocol changes |

- One benchmark per pull request. A pull request that adds tasks **and** changes shared files is split before review.
- A pull request delivers task directories under `tasks/<benchmark>/` only
  ([docs/protocol/tasks.md](docs/protocol/tasks.md#what-a-contribution-delivers)). Scripts that build or generate
  tasks stay outside this repository.
- Code several tasks share goes in the benchmark's image (`images/<sim>/`, recommended), or in
  `embodied_first_exam/benchmarks/<benchmark>/`.

## Proposal (new benchmarks)

Open a benchmark-proposal issue, or e-mail the proposal to embodiedfirstexam@gmail.com. A proposal usually comes with
about 10 tasks (a guide, not a rule). Say how they meet the three criteria above (frontier-model success rates in
standard and privileged mode, videos of the tasks being completed), and state:

- the oracle source (an upstream expert or planner, a policy, a successful model run, a hand-built trajectory, or
  none);
- the caps of each container of a trial: CPU cores, memory, processes, GPU memory, and GPU type (RTX-class, any or
  none; [docs/protocol/resources.md](docs/protocol/resources.md));
- the image size, and whether the images can be published;
- the expected size of the pull request.

A new benchmark registers its task-directory prefix, label and folder in `BENCHMARK_TABLE`
(`scripts/task_conventions.py`), in a shared-files pull request of its own. If its image directory under `images/` has
another name, it also adds that to `UNITS` in `ci_checks/ci_scope.py`. Every benchmark has its own prefix
(`task_conventions.py benchmarks --check`, `ci_scope.py --check`).

## Authoring a task

The task format (layout, `task.toml`, `instruction.md`, `README.md`, seeds, grading) is
[docs/protocol/tasks.md](docs/protocol/tasks.md).

1. **Start from an existing task.** Copy the closest one
   (`tasks/robotwin-2/robotwin_2_0_stack_blocks_two-privileged/` and `-standard/`), or generate tasks with your own
   tooling. Name them `<base>-privileged`, `<base>-standard` and (if offered) `<base>-realtime`. There is no
   `results/` directory.
2. **Write the files.** `task.toml`, `instruction.md` (written by a human), the verifier under `tests/` and the
   reference solution under `solution/`. `normalize` renders the README and the instruction's `## Limits`. The fields
   you write in a privileged task's `task.toml` (`normalize` adds the rest):

   ```toml
   schema_version = "1.3"
   artifacts = ["/app/output/"]          # must include "/app/output/"

   [task]
   name = "embodied-first-exam/mybench-pick-cube-i00-privileged"   # embodied-first-exam/<directory name>

   [metadata]
   task_type = "trajectory"              # or "policy"
   simulator = "mujoco"                  # simulator and robot: docs/TAXONOMY.md
   robot = "franka-panda"
   family = "pick_cube"
   dynamics = "static"                   # or "dynamic" (docs/TAXONOMY.md "Dynamics")
   oracle = "full"                       # "partial" / "none" also need oracle_evidence = "..."
   instance_seed = 0                     # the default seed; [metadata.seeds] only for other seeds
   expert_time_estimate_hours = 0.5      # a standard task adds protocol = "eai-standard/3.0"

   [verifier]
   timeout_sec = 1800
   environment_mode = "separate"         # grading runs in its own sandbox

   [agent]
   timeout_sec = 3600                    # the agent's cutoff
   network_mode = "allowlist"            # or "public": open egress, with no host list
   ```

   - On the allowlist, `python3 scripts/set_agent_egress.py allowlist <task dirs>` writes `[agent] allowed_hosts`.
   - The cutoff, `[agent] timeout_sec`, is yours to set, within the rules of
     [docs/protocol/running.md](docs/protocol/running.md#the-agents-time). Do not write the duration into your own
     text (the instruction, the README): refer to "the time limit (Limits)", and note what is particular to your
     benchmark, such as a slow simulator start.
   - A standard-mode service's `time_s` and `time_left_s` count from the agent's first request to it, not from the
     service's start ([docs/protocol/eai-standard.md](docs/protocol/eai-standard.md#the-agents-clock)). The shared
     layers do this for you; a test must show it.
3. **State the caps of every container.** Each number is an upper bound for one container. Add a `[[cap]]` rule to
   `scripts/task_resources.toml` ([docs/protocol/resources.md](docs/protocol/resources.md)). For a standard task whose
   `sim` service holds the GPU:

   ```toml
   [[cap]]
   match = "^mybench-.*-standard$"          # a regular expression on the task directory's name; the last match wins
   main = { cpus = 4, memory_gb = 3, pids = 1024, disk_gb = 10 }      # the agent's container (cpus: a whole number)
   sim = { cpus = 4, memory_gb = 5, pids = 1024, gpu_memory_gb = 4 }   # gpu_memory_gb: only on the service that holds the GPU
   recommended_gpu = "any 8 GB+ NVIDIA GPU (RTX 4090 / L4)"
   measured = "oracle trials on an RTX 4090: sim 1.9 GiB, 1.2 GiB of GPU memory; agent's container 0.1 GiB"
   caps_measured = "memory: the sim service 1.9 GiB -> max(1.5 x peak, peak + 3), rounded up: 5 GiB; the agent's container 0.1 GiB -> peak + 2, rounded up: 3 GiB; GPU memory (the sim service): 1.2 GiB -> max(1.5 x peak, peak + 2), rounded up: 4 GiB; processes and disk: no thread count measured, the minimums (1024, 10 GiB)"
   ```

   - One table per compose service, named as in the compose file. `-standard$` does not match `-realtime` tasks: give
     them a rule too. In privileged mode the agent's own container (`main`) runs the simulator and holds the GPU. Set
     `gpu_types` only when the task needs an RTX-class GPU (Isaac Sim, Omniverse).
   - The GPU is a device reservation in the compose file (`deploy.resources.reservations.devices`); caps go in `cpus`,
     `mem_limit` and `pids_limit`, never in `deploy.resources.limits`. A separate verifier's caps are the `cpus` and
     `memory_mb` in `[verifier.environment]`.
   - Measure the oracle, and agent trials if you can (`docker stats` or cgroup `memory.peak`, `nvidia-smi`), and set
     the caps as [resources.md](docs/protocol/resources.md#how-a-rules-caps-are-chosen) says. The oracle must stay
     inside them: a process over any cap but CPU can be killed. Then run `scripts/task_conventions.py` on the tasks.
4. **Base images.** `images/<sim>/Dockerfile`, versioned in `images/<sim>/VERSION`, built and pushed with
   `scripts/images.sh build` and `push` ([docs/operations.md](docs/operations.md#base-images)). Images that cannot be
   published carry `images/<sim>/BUILD_ONLY`; a task on such an image builds it itself from public sources, with the
   recipe `normalize` writes into its Dockerfile ([docs/operations.md](docs/operations.md#base-images)).
5. **Agents.** Run agents with Harbor's native agents only (`-a codex`, `-a claude-code`, …): no adapters, and no
   gateway that holds credentials or changes requests. The usage gateway, which only records token usage, is allowed
   ([docs/protocol/running.md](docs/protocol/running.md#official-runs)).

## Before opening the pull request

```bash
bash ci_checks/run_invariants.sh tasks/<benchmark>/<your tasks>   # must pass (the required CI job `invariants`)
bash ci_checks/run_all.sh tasks/<benchmark>/<your tasks>          # also the advisories: fix them or say why the task departs
bash ci_checks/run_all.sh --changed                               # what CI runs on your pull request
python3 scripts/task_conventions.py --check tasks/<benchmark>/<your tasks>   # every task in the normal form
python3 ci_checks/check-resources.py tasks/<benchmark>/<your tasks>          # the caps
python3 ci_checks/check-cutoffs.py tasks/<benchmark>/<your tasks>            # one cutoff in task.toml, instruction, README, service
python3 ci_checks/check-twins.py tasks/<benchmark>/<your tasks>              # the same cutoff and seeds across a task's modes
python3 scripts/stamp_mtimes.py tasks                             # before any image build from the checkout (below)
harbor run -p tasks/<benchmark>/<task> -a oracle                  # must score 1; on at least 2 tasks per mode
harbor run -p tasks/<benchmark>/<task> -a nop                     # must score 0
python3 scripts/task_conventions.py tasks/<benchmark>/<your tasks>   # after a hand edit: normalize, which also refreshes each DIGEST
```

Then check that:

- **Grading is out of the agent's reach.** The verifier runs in its own sandbox and sees only the declared artifacts.
  In the standard modes the `sim` service judges the live episode after the agent's processes are stopped. The agent
  is root in its container, so nothing it can write may decide the verdict
  ([invariants H.1, H.4](docs/protocol/invariants.md)).
- **No answer is in reach.** Reference solutions live only in `solution/`. Nothing the agent can read (task files,
  images, installed docs) holds a solution or a pointer to one: no recorded episodes, upstream experts, dataset names
  or source links ([leakage.md](docs/protocol/leakage.md)).
- **Every task starts from a fixed scene and seed.** For a new simulator or family, check that the simulator is
  deterministic: replay the oracle (or another successful run) twice in fresh processes and include the two final-state
  hashes. If they differ, declare `[metadata] replays = 3`: the grader replays up to 3 times and passes on the first
  success.
- **There are videos to review.** Attach or link videos of successful runs for the expert review (every graded trial
  leaves one).

**Stamp before you build.** Never build a task image (a `harbor run`, a `docker build` of `environment/` or `tests/`)
from a tree you have not stamped with `scripts/stamp_mtimes.py`. Docker reuses another build's file when its name,
size and modification time match, and a checkout gives many files the same time, so a task can silently run or be
graded with another task's file ([docs/operations.md](docs/operations.md#building-task-images-stamp-first)).

## Tasks without an oracle

Tasks with `oracle = "partial"` or `"none"` (with `oracle_evidence`) are allowed, but they need **human review**. The
pull request is labelled `needs-human-review` and is merged only after a maintainer other than the author approves it.
Provide, per family, a successful run the verifier scores 1 (a model trial, an upstream policy, or a hand-built
trajectory), the `nop` result and a short description of the success rule. The checklist is in
[docs/REVIEWING.md](docs/REVIEWING.md#human-review-oracle-partial-or-none).

## Review and merge

1. **Static checks** run on every pull request (`.github/workflows/static-checks.yml`), scoped by
   `ci_checks/ci_scope.py` from the diff against `main`.
   - A pull request that changes only one benchmark's own paths (`tasks/<benchmark>/`, `images/<bench>/`,
     `ci_checks/benchmarks/<benchmark>/`, plus benchmarks that share code with it) runs the per-task checks (each
     task's `DIGEST` included), `task_conventions.py --check` and `check-cutoffs.py` on that benchmark's tasks. The
     cheap repo-level checks (resources, protocol, ...) always run on every task.
   - Anything shared (`ci_checks/`, `.github/`, shared `scripts/` modules and tables, `embodied_first_exam/standard/`,
     `images/monitor/`, `docs/protocol/`, or a path the scope table does not know) runs the full suite, with the CI
     self-test (`check-ci-selftest.py`). So do every push to `main`, the nightly run and a manual run.
   - The job **`invariants`** (`ci_checks/run_invariants.sh`) is the only one that blocks a merge; it fails on any
     failure, error or incomplete run. The job **`advisories`** (`ci_checks/run_all.sh --tier advisory`) reports
     everything else as warnings. Locally, `bash ci_checks/run_all.sh` runs both: exit 0 clean, 1 an invariant failed,
     3 advisory findings only.
2. **The overview.** A sticky comment (`ci_checks/pr_overview.py`) lists the tasks the pull request adds or changes,
   the cutoffs it changes, the scope of its checks and the advisory findings. It labels the pull request (`new-task`,
   `task-fix`, `shared`, `cutoff-change`).
3. **Runs.** A maintainer reviews the files and comments `/validate` to run the oracle (where `oracle = "full"`) and
   `nop` on the changed tasks (`.github/workflows/validate-task.yml`, on a dedicated GPU runner with the `docker`
   label; without one, the reviewer runs them by hand). For a new benchmark, the maintainers also run a cheating
   trial (an agent told to get the reward without doing the task, which must score 0) and check the three criteria:
   frontier-model runs and an expert look at the videos.
4. **Merge** requires the required check `invariants` passing, a maintainer approval (CODEOWNERS for shared files),
   human review where required, and a branch up to date with `main`.
5. **After merge**, `.github/workflows/task-list.yml` regenerates the task list on the branch `task-list` (`TASKS.md`,
   `tasks.json`, `dataset.toml`; nothing in `main` lists the tasks). Maintainers publish base images and update the
   results site. A release (tag `v<semver>`) gets the same files as assets (`.github/workflows/release.yml`).

## Rules that apply to every contribution

- **Changing a published task.** It may be changed in place, its scene included. It keeps its name and gets a new
  `DIGEST`, and results are attributed by digest. Say what changed and why in the pull request. The README describes
  the task as it is.
- **Changing a cutoff** is the task author's decision; the maintainers step in only where official results must stay
  comparable. Set the new `[agent] timeout_sec` in every mode of the task, run `python3 scripts/task_conventions.py`,
  and say old → new and why in the pull request. Results under the earlier cutoff are ranked separately.
- **A sidecar's directory** (`environment/sim/`, `environment/scorer/`, served at `/srv`) holds only the task's own
  files: its frozen scene, its grader data. Files it shares with other tasks come from a pinned files-only image
  ([docs/operations.md](docs/operations.md#files-only-images)). Data that may not be redistributed stays in the task
  directory.
- **Pin everything**: `FROM` tags or digests, pip versions. No network access during grading.
- **The agent's network** is the allowlist by default (model APIs and package registries). A task whose author
  chooses open egress declares `[agent] network_mode = "public"`
  ([docs/protocol/running.md](docs/protocol/running.md#network)). Bake what the task needs at run time into the image
  or the task directory. If a package on PyPI ships your benchmark's solutions, add it to
  [docs/protocol/leakage.md](docs/protocol/leakage.md) ("Packages on PyPI").
- **Benchmark-specific checks** go into `ci_checks/benchmarks/<bench>/`: an `invariant-*` hook (blocking) or an
  `advisory-*` hook (a warning). Shared `ci_checks/` names no benchmark.
- **Nothing private in the repository**: no credentials, personal absolute paths, large binaries or agent results.
  Results go to the results site and the Hugging Face dataset.
- **Formatting.** Format new Python code with `ruff format` (line length 120).
