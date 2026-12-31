"""The trial's `sim` service on the shared path (stdlib only, Python 3.8+). A thin trusted forwarder:

- listens on :8000 in the network namespace it shares with the agent (as the per-trial sim did); nothing else;
- upstream is only Unix sockets in its own trial dir (/simshare/trial): ctl.sock (the broker's per-trial control socket) and
  rcb.sock (the session's worker), mounted into this container only, never into `main`;
- the start handshake is implicit: the agent's first request of any kind opens the session (seed + config are
  trusted-side only); the episode clock starts when the session serves; every byte is forwarded verbatim (RCB1 streams
  are not parsed). The proxy has no endpoint of its own, and its failures read like the per-trial service's: the agent
  must not be able to tell the two paths apart from an answer;
- `proxy.py finalize` is the trial's collect hook (`sh /srv/finalize.sh` runs it): the broker runs the spec's real
  collect command in the worker, the session's data dir is this container's /data (Harbor collects from sim:/data).
  The agent never sent a request: final.json = never_started (a graded agent failure, infra_error 0). It did, and no
  session opened: infra_error 1.
- pool mode (SIMSHARE_POOL=1, `attach --pool`: one task copy Harbor runs K times): /simshare/trial is the copy's pool dir; the proxy
  claims its own attempt (POST /claim) when the session opens and talks to /c/<k>/...; the claim's data dir is copied
  into this container's /data by the collect hook (Harbor collects from there).
- SIMSHARE_EARLY=1: the session opens when the proxy starts (attach's `early`).
- heartbeat: POST heartbeat every SIMSHARE_HB_S seconds while the proxy runs; the broker closes a session whose proxy stopped
  beating (the trial is gone)."""
from __future__ import annotations
import asyncio, contextlib, json, os, socket, sys, time
import http.client

TRIAL = os.environ.get("SIMSHARE_TRIAL_DIR", "/simshare/trial")
DATA = os.environ.get("SIMSHARE_RECORDS", "/data")
PORT = int(os.environ.get("SIMSHARE_PORT", "8000"))
POOL = os.environ.get("SIMSHARE_POOL", "") == "1"
CLAIM_FILE = os.environ.get("SIMSHARE_CLAIM_FILE", "/tmp/simshare-claim.json")   # container-local: this proxy's attempt
REQ_FILE = CLAIM_FILE + ".requested"       # container-local: the agent sent a request (it tried to start)
CTL_ERRORS = (OSError, http.client.HTTPException, ValueError)
HB_S = float(os.environ.get("SIMSHARE_HB_S", "15"))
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
START_LOCK = None


async def ensure_started() -> dict:
    async with START_LOCK:
        if not START:
            t0 = time.time()
            open(REQ_FILE, "w").close()
            loop = asyncio.get_running_loop()
            try:
                c = await loop.run_in_executor(None, claim)
                code, r = await loop.run_in_executor(None, ctl, "POST", c["prefix"] + "/start")
                START["dir"] = c["dir"]
            except CTL_ERRORS as exc:
                code, r = 500, {"started": False, "infra_error": 1, "reason": "broker_unreachable", "error": repr(exc)}
            r["proxy_start_wait_s"] = round(time.time() - t0, 3)
            START.update(r, code=code)
            try:
                with open(os.path.join(START.get("dir", TRIAL), "proxy_start.json"), "w") as f:
                    json.dump(START, f)
            except OSError:
                pass
        return START


async def pipe(r, w):
    try:
        while True:
            d = await r.read(CHUNK)
            if not d:
                break
            w.write(d); await w.drain()
        if w.can_write_eof():
            w.write_eof()
    except (ConnectionError, OSError):
        pass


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
        st = await ensure_started()
        if not st.get("started"):            # as a per-trial service that gave up on the episode (the reason is in proxy_start.json)
            reply(cw, 409, {"error": "episode finished", "reason": "the sim service could not start this episode",
                            "gave_up": True, "infra_error": 1})
            await cw.drain(); cw.close(); return
        try:
            with _short(os.path.join(st.get("dir", TRIAL), "rcb.sock")) as p:
                ur, uw = await asyncio.open_unix_connection(p)
        except OSError:
            cw.close(); return               # restarting: a dropped connection, as from the per-trial service meanwhile
        uw.write(head); await uw.drain()
        await asyncio.gather(pipe(cr, uw), pipe(ur, cw))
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
    """Tell the broker this trial is alive: the lease (single mode) from the start, the attempt once claimed (pool)."""
    loop = asyncio.get_running_loop()
    while True:
        c = claimed()
        if c is not None:
            try:
                await loop.run_in_executor(None, lambda: ctl("POST", c["prefix"] + "/heartbeat", timeout=10))
            except CTL_ERRORS:
                pass
        await asyncio.sleep(HB_S)


async def serve() -> None:
    global START_LOCK
    START_LOCK = asyncio.Lock()
    asyncio.ensure_future(heartbeat())
    if os.environ.get("SIMSHARE_EARLY") == "1":
        asyncio.ensure_future(ensure_started())
    srv = await asyncio.start_server(handle, host="0.0.0.0", port=PORT)
    print(f"[simshare] listening on :{PORT} -> {TRIAL}", flush=True)
    async with srv:
        await srv.serve_forever()


def copy_back(src: str) -> None:
    """Pool mode: the attempt's data dir into this container's /data (what Harbor collects)."""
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


def finalize(timeout_s: float) -> int:
    os.makedirs(DATA, exist_ok=True)
    c = claimed()
    if c is None:                        # pool mode, nothing claimed: the agent never started
        code, r = 409, {"error": "not_started"}
    else:
        try:
            code, r = ctl("POST", c["prefix"] + "/finalize", {"timeout_s": timeout_s}, timeout=timeout_s + 120)
        except CTL_ERRORS as exc:
            code, r = 599, {"error": repr(exc)}
        if POOL and os.path.isdir(os.path.join(c["dir"], "data")):
            copy_back(os.path.join(c["dir"], "data"))
    if code == 409 and os.path.exists(REQ_FILE):     # the agent did ask, but no start reached the broker: not its failure
        code, r = 503, {"error": "start_failed", "reason": "start_failed", "infra_error": 1}
    print(json.dumps({"finalize": code, **r}), flush=True)
    if code == 409:                      # no session was ever opened: the agent never started
        fin = {"success": False, "reason": "never_started", "infra_error": 0, "finalized": True, "graded_by": "live", "replays": 0}
        tmp = os.path.join(DATA, "final.json.tmp")
        with open(tmp, "w") as f:
            json.dump(fin, f)
        os.replace(tmp, os.path.join(DATA, "final.json"))
    elif code != 200 and not os.path.exists(os.path.join(DATA, "final.json")):
        fin = {"success": False, "reason": r.get("reason") or ("lease_expired" if code == 410 else "session_lost"), "infra_error": 1,
               "finalized": True, "error": r.get("error")}
        with open(os.path.join(DATA, "final.json"), "w") as f:
            json.dump(fin, f)
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["finalize"]:
        sys.exit(finalize(float(sys.argv[2]) if len(sys.argv) > 2 else 3540))
    import signal
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))   # PID 1 of its container: stop at once (nothing to flush)
    asyncio.run(serve())
