"""efe-sim-proxy: the trial's `sim` service on the shared path (stdlib only, Python 3.8+). A thin trusted forwarder:

- listens on :8000 in the network namespace it shares with the agent (as the per-trial sim did); nothing else;
- upstream is only Unix sockets in its own trial dir (/efe): ctl.sock (the broker's per-trial control socket) and
  rcb.sock (the session's worker), mounted into this container only, never into `main`;
- the start handshake: an explicit `POST /start` from the agent, or implicitly the agent's first request of any kind,
  opens the session (seed + config are trusted-side only: the request body is ignored); the episode clock starts when
  the session serves; every byte after that is forwarded verbatim (RCB1 streams are not parsed);
- `proxy.py finalize` is the trial's collect hook (`sh /srv/finalize.sh` runs it): the broker runs the spec's real
  collect command in the worker, the session's data dir is this container's /data (Harbor collects from sim:/data).
  No session ever opened: final.json = never_started (a graded agent failure, infra_error 0)."""
from __future__ import annotations
import asyncio, json, os, socket, sys, time
import http.client

TRIAL = os.environ.get("EFE_TRIAL_DIR", "/efe")
DATA = os.environ.get("EFE_PROXY_DATA", "/data")
PORT = int(os.environ.get("EFE_PROXY_PORT", "8000"))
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


START: dict = {}
START_LOCK = None


async def ensure_started() -> dict:
    async with START_LOCK:
        if not START:
            t0 = time.time()
            try:
                code, r = await asyncio.get_running_loop().run_in_executor(None, ctl, "POST", "/start")
            except OSError as exc:
                code, r = 500, {"started": False, "infra_error": 1, "reason": "broker_unreachable", "error": repr(exc)}
            r["proxy_start_wait_s"] = round(time.time() - t0, 3)
            START.update(r, code=code)
            with open(os.path.join(TRIAL, "proxy_start.json"), "w") as f:
                json.dump(START, f)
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
            ur, uw = await asyncio.open_unix_connection(_short(os.path.join(TRIAL, "rcb.sock")))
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


async def serve() -> None:
    global START_LOCK
    START_LOCK = asyncio.Lock()
    srv = await asyncio.start_server(handle, host="0.0.0.0", port=PORT)
    print(f"[efe-sim-proxy] listening on :{PORT} -> {TRIAL}", flush=True)
    async with srv:
        await srv.serve_forever()


def finalize(timeout_s: float) -> int:
    os.makedirs(DATA, exist_ok=True)
    try:
        code, r = ctl("POST", "/finalize", {"timeout_s": timeout_s}, timeout=timeout_s + 120)
    except OSError as exc:
        code, r = 599, {"error": repr(exc)}
    print(json.dumps({"finalize": code, **r}), flush=True)
    if code == 409:                      # no session was ever opened: the agent never started
        fin = {"success": False, "reason": "never_started", "infra_error": 0, "finalized": True, "graded_by": "live", "replays": 0}
        tmp = os.path.join(DATA, "final.json.tmp")
        with open(tmp, "w") as f:
            json.dump(fin, f)
        os.replace(tmp, os.path.join(DATA, "final.json"))
    elif code != 200 and not os.path.exists(os.path.join(DATA, "final.json")):
        fin = {"success": False, "reason": "session_lost", "infra_error": 1, "finalized": True, "error": r.get("error")}
        with open(os.path.join(DATA, "final.json"), "w") as f:
            json.dump(fin, f)
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["finalize"]:
        sys.exit(finalize(float(sys.argv[2]) if len(sys.argv) > 2 else 3540))
    import signal
    signal.signal(signal.SIGTERM, lambda *_: os._exit(0))   # PID 1 of its container: stop at once (nothing to flush)
    asyncio.run(serve())
