# Shared environment services

Runner-side and service-side code that lets many Standard trials share long-lived simulator services instead of
starting one `sim` container per trial. The agent side does not change. The per-trial compose path stays the default.
Standard mode needs the same verdict-relevant start state within tolerance, not bit-exact reproducibility, so worker reuse is
allowed for `approx` simulators too.

## Pieces

| File | Role |
|---|---|
| `spec.py` | canonical sim side of a task, `service_digest`, per-session split, `config_key` |
| `../../services/<name>.toml`, `../../services/index.toml` | service specs; task -> spec mapping (globs, `exclude`), `enabled` flag. No task.toml change |
| `../../scripts/shared_sim.py` | `digest`, `classes`, `check`, `build` (service image), `spec-json`, `attach` |
| `simd.py` | efe-simd, the host broker: one container per spec instance, per-trial leases (`<state>/trials/<tid>/ctl.sock`), placement |
| `sessiond.py` | PID 1 of a service container: worker pool, reset levels, collect hook per session, crash resume |
| `worker.py`, `efe_ns.py` | one worker = the unchanged adapter in its own mount + network namespace; `fresh` (process per session) or `reuse` (in-process, modules from /srv dropped between sessions) |
| `plugins/robodojo.py` | keeps the booted Kit app in a worker and builds each session's scene fresh; opt-in: keeps the task's Isaac Lab env too (seed reset) |
| `task.py`, `store.py` | tasks without a spec file: read a task's own sim Dockerfile and compose service, find or build the environment's image, lay out the task's own files |
| `proxy.py` | the trial's `sim` service: `:8000`, no endpoint of its own (the first request opens the session), byte forwarding to the session's worker, `finalize` = the collect hook |
| `client.py` | for a program that runs many episodes itself (training): `open`, `reset(seed)`, `switch(task, seed)`, `result`, `close`; the agent's socket stays the same. Its docstring has an example. Not for official results |
| `selftest.py` | CPU selftest over `toy_server.py` (levels, verdict identity with the per-trial path, crash resume, never_started, an agent ended during the start) |
| `bench.py` | per-trial vs shared start-up and throughput benchmark with scripted drivers |

## Flow of one trial

1. Runner: `task_seed.py materialize` -> `set_agent_egress.py` -> `shared_sim.py attach <copy> --state S --trial-id T`
   (only with `EFE_SHARED_SIM=1` and an enabled spec). `attach` writes `S/trials/T/{session.json,cfg/,data/}`, rewrites
   the copy's `sim` service into the proxy (mounts: the trial dir at `/efe`, its `data/` at `/data`, `finalize.sh` at
   `/srv/finalize.sh`), adds `/data/env_session.json` to the artifacts, and takes a lease (the broker boots an instance
   if the spec has none).
2. The agent's first request makes the proxy call `ctl.sock /start`. The broker picks the instance
   and sessiond the worker, by level: `seed` (idle worker with this config loaded) > `config` (idle reusable worker,
   another task) > `worker` (prewarmed worker) > `cold` (worker spawned now) > `image` (a new instance). The proxy
   answers once the adapter serves; the episode clock starts there.
3. Collect hooks unchanged: the proxy's `sh /srv/finalize.sh` asks the broker to run the spec's real collect command in
   the session's worker (namespaces, session env). The session's data dir is the proxy's `/data`, so Harbor collects
   the same artifacts from `sim:/data`. `env_session.json` records level and timings.
4. The session closes: a cleanly ended session returns its worker to the pool (reuse specs); any abnormal end (crash,
   resume, give-up, infra verdict) discards the worker.

## Reuse correctness (what makes a reused worker clean)

- Every module loaded from `/srv` (adapter, `rcb_limited`, `rcb_agent_end`, `live_video`, ...) is dropped before the
  next session, so env-derived globals, module RNGs, budgets and step limits are re-read; `os.environ` is reset to the
  session's; `/srv/<per-session files>` and `/data` are re-bound in the worker's mount namespace; the previous
  session's server sockets are closed, its signal handlers and startup watchdog disarmed.
- The adapter's own start check runs for every session (MyoSuite: `instance_mismatch` give-up; RoboDojo:
  `instance_exact`/`instance_sha` in final.json) and is the per-session canary.
  RoboDojo's modes, the check of a seed reset and its fallback: see "RoboDojo: fresh scene or seed reset".
  The check also compares the scene's lights and the session's first camera images (16 x 16 block means) with the fresh
  build's: what the cameras show is not covered by the body poses.
- An adapter that would exit after its dump (`os._exit(0)` on the collect hook's SIGUSR1) ends the session instead;
  the collect hook runs with a copy of `rcb_limited.py` whose `_alive()` sees the session end (bound only in the
  hook's mount namespace).

## Tasks without a spec file (`any`)

`EFE_SHARED_SIM_SPECS=any` (or `attach --spec any`) serves every other standard and realtime task as it is, with no file
in `services/`. `task.py` splits the task's sim Dockerfile after its last RUN: what comes before is the environment
(tasks with an equal one share an image and a container), what follows are the task's own files. A seed's mounted files
count as the task's own.

- Each session is a process of its own (`fresh`), restarted as the compose file says. It gets a root of its own: the
  container's files with a writable layer above and the task's files in it, its own `/data`, empty volumes, `/tmp`,
  `/dev/shm`, network and port 8000. What a session writes is gone when it ends, except `/data`.
- The runtime specs are written to `<state>/specs/env-*.json`; `EFE_SHARED_SIM_SESSIONS` (8) sessions share a container.
  A session that finds every place taken queues (`capacity.full_wait_s`, 60 s) before it fails as infra.
- `<state>/images.json` (optional) maps an image named in a Dockerfile to a local image or directory.
- A task that can't be read this way (`task.Unsupported` says why) keeps its own container. Privileged tasks have no `sim`
  service and always do.
- What is saved is the image and container start. The simulator still starts and loads its scene for each session; a spec
  with `reuse` saves that too. A spec file's own workers can have private `/tmp` and `/dev/shm` with `[runtime] private = true`.

Checked so far: MyoSuite's 22 standard tasks, the same scripted actions in the task's own container and shared, 8 at a
time: all 22 agree in every camera image, the proprioception, the steps and the verdict (random actions, no success among them).
A MuJoCo port of RoboDojo kept outside this repository, 49 tasks on the CPU, the same check with small joint moves: all 49 agree. Without
reuse a start is no faster (median 4.3 s shared, 4.1 s own container, image already present); what is saved is images and containers.
MyoSuite's own spec (reused processes): 42 sessions of 21 tasks, forwards and then backwards, on at most 3 workers; 39 of them took over a
worker from another task. All 42 agree with the task's own container; median start 0.27 s against 0.98 s (one aarch64 host, busy with other work).

## Runner integration (default off)

- `efe run ... --shared-sim` (or `EFE_SHARED_SIM=1`): the picked standard tasks whose spec is enabled
  (`services/index.toml`, or `EFE_SHARED_SIM_SPECS=<names>`) run from stamped copies attached as **pool leases**: Harbor
  runs one copy K times (`-k`), and every attempt's proxy claims its own session (`POST /claim`, then `/c/<k>/...`; the
  claim's data is copied into the proxy's `/data` by the collect hook). The broker: `EFE_SIMD_STATE` (default
  `~/.cache/efe-simd`). No broker answering: everything per-trial.
- `scripts/run_agent_batch.sh` with `EFE_SHARED_SIM=1` and `EFE_SIMD_STATE` exported (no default here): each job's copy goes through `shared_sim.py attach-dir` before it
  is stamped (all of the job's copies stay per-trial when the broker stops answering meanwhile); `ORDER=by-scene` groups the tasks by service and scene (`shared_sim.py order`); in SEQ mode the next task's
  service gets a prewarmed worker (`shared_sim.py hint`).

## Resource limits

- The caps of a task's `sim` service (`docs/protocol/resources.md`) are not enforced per session. The instance container
  gets the spec's `per_session.resources.max` times `max_workers`: memory, processes and CPUs (at most the host's; `--cpus`
  of simd.py lowers it). One session can therefore use more than its share while others are open; an instance out of
  memory loses its worker processes, and their sessions resume or end as infra.
- GPU memory is not capped (`gpu_memory_gb` is for choosing `max_workers`), and the task's monitor sees only the agent's
  container and the proxy, not the simulator. A rootless engine applies the caps only when its cgroup controllers are
  delegated to the user.

## Lifetimes

- The proxy heartbeats (`EFE_HB_S`, 15 s). A live session without one for `--hb-ttl` (90 s) is closed, its worker
  discarded, `data/final.json` = `lease_expired: heartbeat_lost` (infra). A lease never started expires after
  `--lease-idle` (2 h), any lease after `--lease-max` (24 h).
- Idle reclaim: sessiond stops idle workers after `capacity.idle_ttl_s` (900 s) except `idle_workers` scene-free ones;
  the broker stops an instance without sessions for `--inst-idle` (900 s).
- Version drain: when `<state>/specs/<name>.json` gets a new service digest, the old instances take no trials of the new
  digest, finish the trials attached under theirs, and stop `--drain-grace` after their last session; a trial attached
  under a retired digest with no instance left fails its start as infra (`service_version_retired`), never runs on
  another version. `POST /v1/specs/<name>/drain` drains now.

## RoboDojo: fresh scene or seed reset

| Mode | Setting | What a worker keeps | Session start | Trials/h (per-trial path in the same measurement) |
|---|---|---|---|---|
| fresh scene (default) | none | the booted Kit app | 32-50 s | 116 and 114 (46) |
| seed reset | `EFE_SEED_RESET = "1"` in `[runtime] env` of `services/robodojo.toml`, read when an instance starts | the Kit app and the task's env | 8-9 s | 179 and 183 (46) |

Measured on one RTX PRO 6000 Blackwell: align-blocks, 200 replayed steps without an agent, 12 trials per batch, 2 at a time,
the first two sessions' cold start included; all 60 trials ended in the same state, bit for bit. Not measured in these modes on an L40S.

The mode is part of the spec the broker reads, not of the service digest: after changing it, run `shared_sim.py spec-json
robodojo --state $S` and let the running instances stop (`--inst-idle`, or restart simd.py when no trial is running).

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

## Running it

```
python3 scripts/shared_sim.py build myosuite --engine podman          # service image
python3 scripts/shared_sim.py spec-json myosuite --state $S
python3 embodied_first_exam/shared_sim/simd.py --state $S --engine podman [--gpu 0]
python3 scripts/shared_sim.py attach <copy> --state $S --trial-id T --spec myosuite  # then harbor run on the copy; without --spec: enabled specs only
python3 embodied_first_exam/shared_sim/selftest.py [--ns off]
```

Service containers need either CAP_SYS_ADMIN (+ CAP_NET_ADMIN) or nested user namespaces (rootless podman allows
them); a worker that gets none exits and its session fails as infra. `--ns off` runs without them, only on request: every
worker gets its own port, and only adapters honouring RCB_PORT/RCB_DATA work.

## Not done yet

CI check script (the `check` subcommand does the digest part); per-session cgroup limits and NVML accounting; a paired check of
realtime tasks on a host that renders in real time (`any` serves them, unmeasured); multi-host placement; content-addressed blob upload (trial dirs are host dirs today).
