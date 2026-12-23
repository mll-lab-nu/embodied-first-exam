"""efe-sim-proxy: the trial's `sim` service on the shared path (stdlib only, Python 3.8+). A thin trusted forwarder:

- listens on :8000 in the network namespace it shares with the agent (as the per-trial sim did); nothing else;
- upstream is only Unix sockets in its own trial dir (/efe): ctl.sock (the broker's per-trial control socket) and
  rcb.sock (the session's worker), mounted into this container only, never into `main`;
- the start handshake: an explicit `POST /start` from the agent, or implicitly the agent's first request of any kind,
  opens the session (seed + config are trusted-side only: the request body is ignored); the episode clock starts when
  the session serves; every byte after that is forwarded verbatim (RCB1 streams are not parsed);
- `proxy.py finalize` is the trial's collect hook (`sh /srv/finalize.sh` runs it): the broker runs the spec's real
  collect command in the worker, the session's data dir is this container's /data (Harbor collects from sim:/data).
  No session ever opened: final.json = never_started (a graded agent failure, infra_error 0).
- pool mode (EFE_POOL=1, `attach --pool`: one task copy Harbor runs K times): /efe is the copy's pool dir; the proxy
  claims its own attempt (POST /claim) when the session opens and talks to /c/<k>/...; the claim's data dir is copied
  into this container's /data by the collect hook (Harbor collects from there).
- heartbeat: POST heartbeat every EFE_HB_S seconds while the proxy runs; the broker closes a session whose proxy stopped
  beating (the trial is gone)."""
from __future__ import annotations
import asyncio, json, os, socket, sys, time
import http.client

TRIAL = os.environ.get("EFE_TRIAL_DIR", "/efe")
DATA = os.environ.get("EFE_PROXY_DATA", "/data")
PORT = int(os.environ.get("EFE_PROXY_PORT", "8000"))
POOL = os.environ.get("EFE_POOL", "") == "1"
CLAIM_FILE = os.environ.get("EFE_CLAIM_FILE", "/tmp/efe-claim.json")   # container-local: this proxy's attempt
HB_S = float(os.environ.get("EFE_HB_S", "15"))
CHUNK = 1 << 16


def _short(path: str) -> str:
    if len(path.encode()) < 100:
        return path
    d, n = os.path.split(path)
    return f"/proc/self/fd/{os.open(d, os.O_RDONLY | os.O_DIRECTORY)}/{n}"


class _C(http.client.HTTPConnection):
    def __init__(self, path, timeout):
        super().__init__("uds", timeout=timeout); self._p = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX); self.sock.settimeout(self.timeout); self.sock.connect(_short(self._p))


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
            loop = asyncio.get_running_loop()
            try:
                c = await loop.run_in_executor(None, claim)
                code, r = await loop.run_in_executor(None, ctl, "POST", c["prefix"] + "/start")
                START["dir"] = c["dir"]
            except OSError as exc:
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
    w.write(f"HTTP/1.1 {code} {'OK' if code == 200 else 'Error'}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode() + body)


async def handle(cr, cw):
    try:
        head = b""
        while b"\r\n\r\n" not in head and len(head) < 65536:
            d = await cr.read(4096)
            if not d:
                cw.close(); return
            head += d
        line = head.split(b"\r\n", 1)[0].decode("latin-1").split()
        method, path = (line + ["", ""])[:2]
        st = await ensure_started()
        if method == "POST" and path.split("?")[0] == "/start":
            hdr, _, rest = head.partition(b"\r\n\r\n")
            n = 0
            for h in hdr.split(b"\r\n")[1:]:
                k, _, v = h.partition(b":")
                if k.strip().lower() == b"content-length":
                    n = int(v.strip() or 0)
            while len(rest) < n:
                d = await cr.read(n - len(rest))
                if not d:
                    break
                rest += d
            reply(cw, 200 if st.get("started") else 503,
                  {"started": True} if st.get("started") else {"error": "start_failed", "infra_error": 1, "reason": st.get("reason")})
            await cw.drain(); cw.close(); return
        if not st.get("started"):
            reply(cw, 503, {"error": "start_failed", "infra_error": 1, "reason": st.get("reason")})
            await cw.drain(); cw.close(); return
        try:
            ur, uw = await asyncio.open_unix_connection(_short(os.path.join(st.get("dir", TRIAL), "rcb.sock")))
        except OSError:
            reply(cw, 502, {"error": "service unavailable (restarting?)"}); await cw.drain(); cw.close(); return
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
            except OSError:
                pass
        await asyncio.sleep(HB_S)


async def serve() -> None:
    global START_LOCK
    START_LOCK = asyncio.Lock()
    asyncio.ensure_future(heartbeat())
    srv = await asyncio.start_server(handle, host="0.0.0.0", port=PORT)
    print(f"[efe-sim-proxy] listening on :{PORT} -> {TRIAL}", flush=True)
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
            print(f"[efe-sim-proxy] copy {name}: {exc!r}", flush=True)


def finalize(timeout_s: float) -> int:
    os.makedirs(DATA, exist_ok=True)
    c = claimed()
    if c is None:                        # pool mode, nothing claimed: the agent never started
        code, r = 409, {"error": "not_started"}
    else:
        try:
            code, r = ctl("POST", c["prefix"] + "/finalize", {"timeout_s": timeout_s}, timeout=timeout_s + 120)
        except OSError as exc:
            code, r = 599, {"error": repr(exc)}
        if POOL and os.path.isdir(os.path.join(c["dir"], "data")):
            copy_back(os.path.join(c["dir"], "data"))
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
