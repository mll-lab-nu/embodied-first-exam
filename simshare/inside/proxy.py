"""What a trial's `sim` container runs first (stdlib only, Python 3.8+; `python -I`, so the task's PYTHONPATH can't change it).

`proxy.py run <the task's own command>`: asks the broker for a session in the shared container.
- It opens: this is a thin forwarder on :8000, in the network namespace the task's own server would have. Upstream is only Unix sockets in its own
  trial dir (/simshare/trial): ctl.sock (the broker's per-trial control socket) and rcb.sock (the session's worker), never mounted into the agent's
  container. Every byte is forwarded verbatim; there is no endpoint of our own.
- It does not open, for whatever reason: the task's own command takes this process over (exec), in the container the task would have had anyway. That is
  decided once, before the port is open, so an agent sees what it always sees: nothing answers until the service is up. After a session has served there is
  no way back: a broken one ends the episode, as a broken service does.

`proxy.py finalize` is the trial's collect hook (finalize.sh, which attach.py writes, runs it): the broker runs the task's real collect command in the
session, then the session's records are copied to where Harbor collects them. Exit code 77: the task's own server ran here, its hook is next.
`proxy.py own-record` adds env_session.json to that case: which way it was, and why.
`proxy.py serve`: without a command to fall back to; a session that did not open answers as a service that gave up.

Pool (SIMSHARE_POOL=1, `attach --pool`: one task copy Harbor runs K times): every container claims its own attempt (POST /claim) and talks to /c/<k>/...
Heartbeat: every SIMSHARE_HB_S seconds; the broker closes a session whose proxy stopped beating (the trial is gone)."""
from __future__ import annotations
import asyncio, contextlib, json, os, socket, sys, time
import http.client

TRIAL = os.environ.get("SIMSHARE_TRIAL_DIR", "/simshare/trial")
DATA = os.environ.get("SIMSHARE_RECORDS", "/data")
PORT = int(os.environ.get("SIMSHARE_PORT", "8000"))
POOL = os.environ.get("SIMSHARE_POOL", "") == "1"
HOME = os.environ.get("SIMSHARE_HOME", "/simshare")      # container-local, and there after a restart of the container
CLAIM_FILE, OWN, SERVED = (os.path.join(HOME, n) for n in ("claim.json", "own", "served"))      # this container's attempt; which way was taken
START_S = float(os.environ.get("SIMSHARE_START_S", "7200"))      # longer than the broker's own limits: it always answers first
CTL_ERRORS = (OSError, http.client.HTTPException, ValueError)
HB_S = float(os.environ.get("SIMSHARE_HB_S", "15"))
GONE_S = float(os.environ.get("SIMSHARE_GONE_S", "30"))
CHUNK = 1 << 16


@contextlib.contextmanager
def _short(path: str):
    """uds.short (this file runs alone in the proxy container)."""
    if len(path.encode()) < 100:
        yield path
        return
    d, n = os.path.split(path)
    fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield f"/proc/self/fd/{fd}/{n}"
    finally:
        os.close(fd)


class _C(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("uds", timeout=timeout); self._p = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX); self.sock.settimeout(self.timeout)
        with _short(self._p) as p:
            self.sock.connect(p)


def ctl(method: str, path: str, body: dict | None = None, timeout: float = 7200) -> tuple[int, dict]:
    c = _C(os.path.join(TRIAL, "ctl.sock"), timeout)
    try:
        c.request(method, path, body=json.dumps(body or {}).encode(), headers={"Content-Type": "application/json"})
        r = c.getresponse(); raw = r.read()
        return r.status, (json.loads(raw) if raw else {})
    finally:
        c.close()


def claim() -> dict:
    """Pool mode: this proxy's attempt {claim, prefix, dir}, claimed once (persisted for the collect hook process)."""
    if not POOL:
        return {"claim": None, "prefix": "", "dir": TRIAL}
    try:
        return json.load(open(CLAIM_FILE))
    except (OSError, ValueError):
        pass
    code, r = ctl("POST", "/claim", timeout=60)
    if code != 200:
        raise OSError(f"claim refused: {code} {r}")
    c = {"claim": r["claim"], "prefix": f"/c/{r['claim']}", "dir": os.path.join(TRIAL, r["dir"])}
    with open(CLAIM_FILE + ".tmp", "w") as f:
        json.dump(c, f)
    os.replace(CLAIM_FILE + ".tmp", CLAIM_FILE)
    return c


def claimed() -> dict | None:
    if not POOL:
        return {"claim": None, "prefix": "", "dir": TRIAL}
    try:
        return json.load(open(CLAIM_FILE))
    except (OSError, ValueError):
        return None


START: dict = {}


def start() -> dict:
    """The session of this attempt, opened now or before (a restarted container): the broker's answer is the same."""
    t0 = time.time()
    try:
        c = claim()
        code, r = ctl("POST", c["prefix"] + "/start", timeout=START_S)
        START["dir"] = c["dir"]
    except CTL_ERRORS as exc:
        code, r = 500, {"started": False, "infra_error": 1, "reason": "broker_unreachable", "error": repr(exc)}
    START.update(r, code=code, proxy_start_wait_s=round(time.time() - t0, 3))
    note(os.path.join(START.get("dir", TRIAL), "proxy_start.json"), START)
    return START


def note(path: str, obj: dict) -> None:
    try:
        with open(path + ".tmp", "w") as f:
            json.dump(obj, f)
        os.replace(path + ".tmp", path)
    except OSError:
        pass


def why(st: dict) -> str:
    return " ".join(str(st[k]) for k in ("reason", "why", "error") if st.get(k))[:600] or f"code {st.get('code')}"


def own(argv: list, reason: str) -> None:
    """The task's own command, in this process: never returns."""
    print(f"[simshare] not shared, the task's own server starts: {reason}", flush=True)
    note(OWN, {"reason": reason})
    os.makedirs(os.path.join(TRIAL, "own"), exist_ok=True)
    note(os.path.join(TRIAL, "own", socket.gethostname() + ".json"), {"reason": reason})      # for the runner's log
    env = {k: v for k, v in os.environ.items() if not k.startswith("SIMSHARE_")}
    os.execvpe(argv[0], argv, env)


def run(argv: list) -> None:
    if os.path.exists(OWN):                      # the task's server ended and its container was started again
        own(argv, json.load(open(OWN))["reason"])
    try:
        st = start()
    except Exception as exc:  # noqa: BLE001     # whatever it is, the trial has its own way
        st = {"reason": repr(exc)}
    if not st.get("started") and not os.path.exists(SERVED):
        own(argv, why(st))
    note(SERVED, {})
    asyncio.run(serve())


OPEN: set = set()          # both ends of every connection that is served


async def pipe(r, w, answers: bool = False):
    """answers: from the session to the agent. When that breaks off, the agent's side is cut as well: a session that died with a request half read resets its
    end, and the agent would wait for the answer. In the other direction an answer may still come."""
    try:
        while True:
            d = await r.read(CHUNK)
            if not d:
                break
            w.write(d); await w.drain()
        if w.can_write_eof():
            w.write_eof()
    except (ConnectionError, OSError):
        if answers:
            w.transport.abort()


def reply(w, code: int, obj: dict) -> None:
    body = json.dumps(obj).encode()
    w.write(f"HTTP/1.0 {code} {http.client.responses.get(code, 'Error')}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n\r\n".encode() + body)


async def handle(cr, cw):
    try:
        head = b""
        while b"\r\n\r\n" not in head and len(head) < 65536:
            d = await cr.read(4096)
            if not d:
                cw.close(); return
            head += d
        st = START
        if not st.get("started"):            # as a per-trial service that gave up on the episode (the reason is in proxy_start.json)
            reply(cw, 409, {"error": "episode finished", "reason": "the sim service " + ("ended during this episode" if st.get("lost") else "could not start this episode"),
                            "gave_up": True, "infra_error": 1})
            await cw.drain(); cw.close(); return
        try:
            with _short(os.path.join(st.get("dir", TRIAL), "rcb.sock")) as p:
                ur, uw = await asyncio.open_unix_connection(p)
        except OSError:
            cw.close(); return               # restarting: a dropped connection, as from the per-trial service meanwhile
        OPEN.update((cw, uw))
        try:
            uw.write(head)
            await asyncio.gather(pipe(cr, uw), pipe(ur, cw, True))
        finally:
            OPEN.difference_update((cw, uw))
        for w in (uw, cw):
            try:
                w.close()
            except Exception:  # noqa: BLE001
                pass
    except (ConnectionError, OSError):
        try:
            cw.close()
        except Exception:  # noqa: BLE001
            pass


async def heartbeat() -> None:
    """Tell the broker this trial is alive: the lease (single mode) from the start, the attempt once claimed (pool). And hear from it that the session is
    over (its container is gone): the agent is told so, instead of dropped connections until its time is up. The same without a broker for half a minute, when
    nobody serves the session either."""
    loop = asyncio.get_running_loop(); heard = time.time()
    while True:
        c = claimed()
        if c is not None:
            try:
                code, r = await loop.run_in_executor(None, lambda: ctl("POST", c["prefix"] + "/heartbeat", timeout=10))
                heard = time.time()
                if code == 410:
                    lost(r.get("why") or "lease_expired")
            except CTL_ERRORS:
                if time.time() - heard > GONE_S and not served(c["dir"]):
                    lost("broker_gone")
        await asyncio.sleep(HB_S)


def lost(reason: str) -> None:
    if START.get("started"):
        START.update(started=False, lost=reason)
        for w in list(OPEN):                     # whoever still waits for an answer
            w.transport.abort()
        print(f"[simshare] the session is lost: {reason}", flush=True)


def served(d: str) -> bool:
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(5)
        try:
            with _short(os.path.join(d, "rcb.sock")) as p:
                s.connect(p)
        except (ConnectionRefusedError, FileNotFoundError):
            return False
        except OSError:
            pass
    return True


async def serve() -> None:
    asyncio.ensure_future(heartbeat())
    srv = await asyncio.start_server(handle, host="0.0.0.0", port=PORT)
    print(f"[simshare] listening on :{PORT} -> {TRIAL}", flush=True)
    async with srv:
        await srv.serve_forever()


def copy_back(src: str) -> None:
    """The session's records into this container's own directory, where Harbor collects them."""
    import shutil
    for name in os.listdir(src):
        a, b = os.path.join(src, name), os.path.join(DATA, name)
        try:
            if os.path.isdir(a) and not os.path.islink(a):
                shutil.copytree(a, b, dirs_exist_ok=True, symlinks=True)
            elif os.path.isfile(a):
                shutil.copy2(a, b)
        except OSError as exc:
            print(f"[simshare] copy {name}: {exc!r}", flush=True)


def decided(timeout_s: float) -> str:
    """Which way this container went: "own", "served", or "" when that is still open."""
    end = time.time() + timeout_s
    while True:
        for name, path in (("own", OWN), ("served", SERVED)):
            if os.path.exists(path):
                return name
        if time.time() > end:
            return ""
        time.sleep(0.2)


def finalize(timeout_s: float) -> int:
    t0 = time.time()
    if decided(timeout_s / 2) == "own":
        return 77
    os.makedirs(DATA, exist_ok=True)
    timeout_s = max(30.0, timeout_s - (time.time() - t0))
    c = claimed()
    if c is None:
        code, r = 503, {"error": "start_failed", "reason": "start_pending", "infra_error": 1}
    else:
        try:
            code, r = ctl("POST", c["prefix"] + "/finalize", {"timeout_s": timeout_s}, timeout=timeout_s + 120)
        except CTL_ERRORS as exc:
            code, r = 599, {"error": repr(exc)}
        if os.path.isdir(os.path.join(c["dir"], "data")):
            copy_back(os.path.join(c["dir"], "data"))
    print(json.dumps({"finalize": code, **r}), flush=True)
    final = os.path.join(DATA, "final.json")
    if code != 200 and (not os.path.exists(final) or code in (410, 599) and not finished(final)):      # the session is gone: the service's running record is no verdict
        if os.path.exists(final):
            os.replace(final, os.path.join(DATA, "final.unfinalized.json"))
        note(final, {"success": False, "reason": r.get("reason") or ("lease_expired" if code == 410 else "session_lost"), "infra_error": 1,
                                                "finalized": True, "error": r.get("error")})
    return 0


def finished(final: str) -> bool:
    try:
        return bool(json.load(open(final)).get("finalized"))
    except (OSError, ValueError, AttributeError):
        return False


def own_record() -> int:
    task = {}
    try:
        task = json.load(open(os.path.join(TRIAL, "session.json")))
    except (OSError, ValueError):
        pass
    os.makedirs(DATA, exist_ok=True)
    reason = json.load(open(OWN))["reason"] if os.path.exists(OWN) else "no Python in the image"
    note(os.path.join(DATA, "env_session.json"), {"format": "simshare-session/1", "env_path": "own", "process": "own container", "why_own": reason,
                                                  "task": task.get("task"), "spec": task.get("spec"), "seed": task.get("seed")})
    return 0


if __name__ == "__main__":
    op = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if op == "finalize":
        sys.exit(finalize(float(sys.argv[2]) if len(sys.argv) > 2 else 3540))
    if op == "own-record":
        sys.exit(own_record())
    import signal
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))   # PID 1 of its container: stop at once (nothing to flush)
    if op == "run":
        run(sys.argv[2:])
    else:
        start(); note(SERVED, {})
        asyncio.run(serve())
