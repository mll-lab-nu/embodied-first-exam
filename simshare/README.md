# simshare: shared simulators for Harbor tasks

A Harbor task whose simulator is a service of its own (`sim` in `environment/docker-compose.yaml`) can run in two ways, from the same
directory: by Harbor as it is, with a simulator container per trial, or on simulators that many trials share. The agent sees the same service at the
same address, and the task's own collect hook and verifier decide. Nothing of the task changes, and nothing here knows a benchmark: the
input is a task directory. Python 3.11, PyYAML, podman or docker; nothing else.

Many sessions share one container. Each has a simulator process, files, `/tmp`, `/data` and network of its own.

**Sharing never costs a trial.** The attached copy keeps the task's own `sim` container; a small program in it asks for a session and forwards to it. When none opens, for
whatever reason, the task's own server starts there, before the port is open. `env_session.json` says so (`"process": "own container"`, `why_own`).

There is no such way back once a session has served. A simulator process that dies is started again, as in a container of its own. If the whole shared container dies, its sessions
end within a minute: the agent gets a 409 with `gave_up`, `final.json` has `infra_error: 1`, and the trial is one to run again. The next session gets a new container.

## Two ways to use it

**(a) Under Harbor.** Attach a copy of the task; Harbor runs the copy.

```bash
python simshare up --state $S --engine docker                     # once per machine; prints `up` or `started <pid>`
cp -r my-task /tmp/copy/my-task
python simshare attach /tmp/copy/my-task --state $S --trial-id t1 # exit code 3 and the reason: this task keeps its own container
harbor run -p /tmp/copy/my-task -a claude-code
python simshare drop --state $S --trial-id t1
```

`--pool`: the copy is run several times (attempts, retries), and every run gets a session of its own. `SIMSHARE_STATE` stands for `--state`.

**(b) Without Harbor.** A program opens the episodes itself.

```python
from simshare.client import Sims

with Sims("state", engine="docker") as sims:
    s = sims.open("my-task")          # the agent talks to s.socket, or to the URL s.serve_tcp()
    print(s.result())                 # ends the episode with the task's collect hook; its final.json
    s.reset(seed=1)                   # the next episode; s.socket stays the same
    s.switch("another-task")
```

What a seed means is the task's own affair: `Sims(seeds=f)` takes a function `f(task, seed, out)` that makes a copy of the task with that
seed in place. The task's verifier container is not run here: `result()` is what the service recorded.

## Which tasks

Those whose `sim` service `task.py` can read: a build from `environment/sim/Dockerfile` or an image, named volumes, read-only host
directories, a restart rule, limits, one GPU reservation. The Dockerfile's part up to the last `RUN` is the *environment*: tasks with an equal one share
an image and a container. What follows are the task's own files; they belong to the session. Every other task keeps its own container, with the
reason: a `sim` with `network_mode`, `user`, a writable host directory or a volume it shares with another service, a task without a `sim` service.

`<state>/images.json` maps an image named in a Dockerfile to one that is on this machine, or to a directory with a files-only image's content.
The key of an environment (`task.read_task(...).environment.key`) can stand there too: the image that was built from its recipe.

## Processes that stay open

Without this every session starts a new simulator process in the shared container. `--reuse` (or `SIMSHARE_REUSE`, `Sims(reuse=)`) starts
sessions from a process that is already there:

| Level | What the open process has | One per |
|---|---|---|
| `imports` | the libraries the first session loaded | environment |
| `start` | the scene as well, up to the first renderer, thread, subprocess or GPU call | task and seed; the least used goes first |

The open process never runs an episode. Every session is a `fork()` of it, which enters the session's own namespaces, files and environment and
then runs the task's unchanged server. So a session can't see what an earlier one left: there is nothing to clean.

- It works for services started as `python <file>`, `python -m <module>`, or by the `run.sh` whose hash is in `inside/open_sims.py`.
- When a clean copy can't be shown, the session gets a new process, and `env_session.json` says why (`forked.why_not`): a thread that does not
  end, an open device, pipe or socket, a random generator seeded from the system before the scene is built, an own file with a loaded library's name.
- **`start` does not work for a simulator that opens the GPU before its scene is built**, by Vulkan, EGL or CUDA. An open GPU device can't be copied by
  `fork()`. Such a session falls back to `imports` (`why_not`: `an open /dev/nvidiactl`), if the libraries alone don't open the GPU, else to a new process. `start` is for
  simulators that render on the CPU, or that touch the GPU only at the first picture. For a GPU simulator the gain is then the loading of its libraries.
- Random numbers: a generator the server seeds goes on as in a new process. One nobody seeded gets a new seed in every session.
- After a crash the service is started again in a process from `imports` or a new one. An open process that dies is made again.
- Another seed of a task is another start, so it gains only `imports`.
- `SIMSHARE_STARTS` (4) kept starts of at most `SIMSHARE_STARTS_MB` (4096) together; the container's memory limit grows by that.

Each trial's `env_session.json` says what its simulator process was: `"process": "new"`, `"imports"`, `"start"`, or what a plugin kept. Whether results with
an open process count is the caller's decision; compare a benchmark with new containers before you trust them.

## Plugins

A simulator that can't be forked, such as one that owns the GPU, can stay open in the worker itself. The caller names one Python file:
`attach(..., plugin={"path": ..., "level": "config"})`. The worker calls its functions `before_session(holder, env)` and `after_session(holder)`, and
if they exist `prewarm(holder)`, `level(holder)`, `record(holder)`, `failed(holder, env)` and `tidy(holder)`; `holder` lives as long as the worker. The
plugin has to leave a clean start itself: `tidy` is the place, on the main thread after a session's end and before the next one is taken. When it
raises, the process ends and the next session gets a new one. `level`: `config` when any task may follow any other, `seed` when a worker keeps one task. All of the task's own files must lie in
`/srv`. None is part of this folder.

`processes` (how many stay open), `keep_s` (how long an unused one stays), `wait_s` (how long a session waits for a free one) and `max_sessions` (then the
process is replaced) are settings of the plugin's dict. `env_session.json` says for every session which process it got: `process` (`new`, `kept`, ...) and
`sim`: worker, pid, sessions before this one, why a new one, and what the plugin's `record` returned.

## Safety and limits

- The agent's container gets no mount and no address of the broker. The proxy offers the service's port and nothing else; only the runner's side
  can reset, end or drop a session. Everything here talks over Unix sockets.
- Containers mount copies of this code and of a plugin's folder, kept in `<state>/code`: the checkout may change or go while they are open.
- Use a dedicated state directory. The broker sets it and socket directories to `0700`. Sockets are `0600` and belong to the
  directory owner. Rootless Podman maps container root to that user. With rootful Docker, sessiond and workers transfer
  socket ownership to the host user and the root proxy needs its default DAC override. No shared group is required.
- The service has no external network. Run only trusted simulators. It drops all capabilities and adds back
  `DAC_OVERRIDE` to access host-owned mounts, `CHOWN` to return sockets and output directories, and `FOWNER` to set their modes.
  Namespace mode also needs `SYS_ADMIN` for unshare and mounts and `NET_ADMIN` for each worker's loopback interface.
  Only private roots need `SYS_CHROOT` for the simulator and its collect hook. Docker's default AppArmor profile blocks
  mounts, so Docker namespace mode runs unconfined only when AppArmor is enabled. On enforcing SELinux hosts, both the
  service and proxy disable labeling for shared bind mounts.
  `--ns off` skips namespace privileges and the AppArmor exception. It does not isolate workers from each other.
- Overlay roots and kept starts live in an anonymous volume removed with the instance. Logs and records stay in the state directory.
  Drop closes only the named lease and its claims. If the broker cannot confirm release, the runner retains the directory.
  Upgrade the broker and clients together before reusing state.
- Its limits are the task's `sim` limits times `SIMSHARE_SESSIONS` (8). One session can use more than its share.
- Clients and proxies heartbeat every 4 s with a 2 s timeout, independently of simulator requests. After 30 s of silence the
  broker discards the live session on its next 2 s sweep. Discard allows 2 s for worker exit, giving a default recovery
  budget of 34 s within the 60 s capacity wait. An episode can span many connections, so a disconnect alone does not end it.
- An unused lease ends after 2 h, any after 24 h (`up --lease-s`). A container without sessions stops after 15 min.

## Files

| File | |
|---|---|
| `task.py`, `store.py` | read a task; find or build images, lay out its files |
| `attach.py`, `__main__.py` | attach, up, drop, as functions and as commands |
| `client.py` | (b) |
| `broker.py` | one per machine and state directory: containers, leases |
| `inside/` | what runs in the containers, standard library only: `sessiond.py` (PID 1), `worker.py` (one session), `open_sims.py` and `warm.py` (processes that stay open), `proxy.py` (the trial's `sim`), `namespaces.py`, `uds.py` |
| `tests/` | `python -m pytest simshare/tests`; or run a file. `test_episode.py` needs podman or docker and is skipped without |
