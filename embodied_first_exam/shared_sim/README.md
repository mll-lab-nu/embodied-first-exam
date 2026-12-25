# Shared environment services (Standard mode)

Runner-side and service-side code that lets many Standard trials share long-lived simulator services instead of
starting one `sim` container per trial. The agent side does not change. The per-trial compose path stays the default.
Design: `subagents/shared_sim/DESIGN.md` (owner decisions D1-D12; D5 as amended 12-23: Standard mode needs the same
verdict-relevant start state within tolerance, not bit-exact reproducibility, so worker reuse is allowed for
`approx` simulators too).

## Pieces

| File | Role |
|---|---|
| `spec.py` | canonical sim side of a task, `service_digest`, per-session split, `config_key` |
| `../../services/<name>.toml`, `../../services/index.toml` | service specs; task -> spec mapping (globs, `exclude`), `enabled` flag. No task.toml change (D3) |
| `../../scripts/shared_sim.py` | `digest`, `classes`, `check`, `build` (service image), `spec-json`, `attach` |
| `simd.py` | efe-simd, the host broker: one container per spec instance, per-trial leases (`<state>/trials/<tid>/ctl.sock`), placement |
| `sessiond.py` | PID 1 of a service container: worker pool, reset levels, collect hook per session, crash resume |
| `worker.py`, `efe_ns.py` | one worker = the unchanged adapter in its own mount + network namespace; `fresh` (process per session) or `reuse` (in-process, modules from /srv dropped between sessions) |
| `plugins/robodojo.py` | keeps the booted Kit app and the task's Isaac Lab env in a worker (seed reset) |
| `proxy.py` | the trial's `sim` service: `:8000`, no endpoint of its own (the first request opens the session: D2), byte forwarding to the session's worker, `finalize` = the collect hook |
| `selftest.py` | CPU selftest over `toy_server.py` (levels, verdict identity with the per-trial path, crash resume, never_started) |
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
  A RoboDojo seed reset restarts the physics scene without the previous episode's objects. RoboDojo's own reload keeps them
  (parked or destroyed) in that scene, and the same actions could then end elsewhere than in a fresh scene (seen on insert-key) although the start
  poses agreed within 1e-6 m. A reset is kept only when its start state has the fresh build's hash; one that raises or
  differs is replaced by a fresh env build in the same session (the booted app stays; `refused_reset` in
  data/reuse_check.json), and that instance's later sessions are built fresh too. Tasks whose own resets are not
  bit-identical (`"determinism": "verdict"` in instance.json) are held to the plugin's tolerance instead.
  `EFE_FRESH_SCENE = "1"` in the spec's `[runtime] env` turns seed resets off: every session builds its scene in the booted app.
  The check also compares the scene's lights and the session's first camera images (16 x 16 block means) with the fresh
  build's: what the cameras show is not covered by the body poses.
- An adapter that would exit after its dump (`os._exit(0)` on the collect hook's SIGUSR1) ends the session instead;
  the collect hook runs with a copy of `rcb_limited.py` whose `_alive()` sees the session end (bound only in the
  hook's mount namespace).

## Runner integration (default off)

- `efe run ... --shared-sim` (or `EFE_SHARED_SIM=1`): the picked standard tasks whose spec is enabled
  (`services/index.toml`, or `EFE_SHARED_SIM_SPECS=<names>`) run from stamped copies attached as **pool leases**: Harbor
  runs one copy K times (`-k`), and every attempt's proxy claims its own session (`POST /claim`, then `/c/<k>/...`; the
  claim's data is copied into the proxy's `/data` by the collect hook). The broker: `EFE_SIMD_STATE` (default
  `~/.cache/efe-simd`). No broker answering: everything per-trial.
- `scripts/run_agent_batch.sh` with `EFE_SHARED_SIM=1`: each job's copy goes through `shared_sim.py attach-dir` before it
  is stamped; `ORDER=by-scene` groups the tasks by service and scene (`shared_sim.py order`); in SEQ mode the next task's
  service gets a prewarmed worker (`shared_sim.py hint`).

## Lifetimes (owner D8, D12)

- The proxy heartbeats (`EFE_HB_S`, 15 s). A live session without one for `--hb-ttl` (90 s) is closed, its worker
  discarded, `data/final.json` = `lease_expired: heartbeat_lost` (infra). A lease never started expires after
  `--lease-idle` (2 h), any lease after `--lease-max` (24 h).
- Idle reclaim: sessiond stops idle workers after `capacity.idle_ttl_s` (900 s) except `idle_workers` scene-free ones;
  the broker stops an instance without sessions for `--inst-idle` (900 s).
- Version drain: when `<state>/specs/<name>.json` gets a new service digest, the old instances take no trials of the new
  digest, finish the trials attached under theirs, and stop `--drain-grace` after their last session; a trial attached
  under a retired digest with no instance left fails its start as infra (`service_version_retired`), never runs on
  another version. `POST /v1/specs/<name>/drain` drains now.

## Running it

```
python3 scripts/shared_sim.py build myosuite --engine podman          # service image
python3 scripts/shared_sim.py spec-json myosuite --state $S
python3 embodied_first_exam/shared_sim/simd.py --state $S --engine podman [--gpu 0]
python3 scripts/shared_sim.py attach <copy> --state $S --trial-id T  # then harbor run on the copy
python3 embodied_first_exam/shared_sim/selftest.py [--ns off]
```

Service containers need either CAP_SYS_ADMIN (+ CAP_NET_ADMIN) or nested user namespaces (rootless podman allows
them); `--ns off` is the fallback for hosts without namespaces (only adapters honouring RCB_PORT/RCB_DATA).

## Not done yet

CI check script (the `check` subcommand does the digest part); per-session cgroup limits and NVML accounting; realtime
specs (D6: per-trial); multi-host placement; content-addressed blob upload (trial dirs are host dirs today).
