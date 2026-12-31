"""HTTP over Unix sockets (stdlib only): the control plane of shared environment services (broker, sessiond, per-trial
control sockets). Nothing here listens on TCP, so nothing is reachable from a trial's network namespace."""
from __future__ import annotations
import contextlib, http.client, json, os, socket, socketserver, threading
from http.server import BaseHTTPRequestHandler


@contextlib.contextmanager
def short(path: str):
    """A path usable for bind()/connect() whatever the directory's length (sun_path holds 108 bytes): through a
    directory fd, /proc/self/fd/<n>/<name> (Linux), open only inside the `with`."""
    if len(path.encode()) < 100:
        yield path
        return
    d, name = os.path.split(os.path.abspath(path))
    fd = os.open(d, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield f"/proc/self/fd/{fd}/{name}"
    finally:
        os.close(fd)


def private_dir(path: str) -> None:
    """The broker owns this dedicated directory, including when reusing an older state."""
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)


def private_socket(path: str) -> None:
    """Give the host owner of the bind mount access even when Docker created the socket as root."""
    uid = os.stat(os.path.dirname(path) or ".").st_uid
    if uid != os.geteuid():
        os.chown(path, uid, -1, follow_symlinks=False)
    os.chmod(path, 0o600)


class UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, path: str, handler):
        try:
            os.unlink(path)
        except OSError:
            pass
        os.makedirs(os.path.dirname(path) or ".", mode=0o700, exist_ok=True)
        with short(path) as p:
            super().__init__(p, handler)
        private_socket(path)


class JSONHandler(BaseHTTPRequestHandler):
    """Subclass with routes(method, path, body) -> (code, obj)."""
    protocol_version = "HTTP/1.1"

    def address_string(self):
        return "uds"

    def log_message(self, *a):
        pass

    def _go(self, method):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            body = None
        try:
            code, obj = (400, {"error": "bad json"}) if body is None else self.route(method, self.path, body)
        except Exception as exc:  # noqa: BLE001
            import traceback; traceback.print_exc()
            code, obj = 500, {"error": repr(exc)}
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._go("GET")

    def do_POST(self):
        self._go("POST")

    def do_DELETE(self):
        self._go("DELETE")


def serve(path: str, route) -> UnixHTTPServer:
    H = type("H", (JSONHandler,), {"route": lambda self, m, p, b: route(m, p, b)})
    srv = UnixHTTPServer(path, H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class _Conn(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("uds", timeout=timeout)
        self._path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        with short(self._path) as p:
            self.sock.connect(p)


def call(path: str, method: str, url: str, body: dict | None = None, timeout: float = 30.0) -> tuple[int, dict]:
    c = _Conn(path, timeout)
    try:
        data = json.dumps(body).encode() if body is not None else None
        c.request(method, url, body=data, headers={"Content-Type": "application/json"} if data else {})
        r = c.getresponse()
        raw = r.read()
        try:
            return r.status, json.loads(raw) if raw else {}
        except ValueError:
            return r.status, {"raw": raw[:200].decode(errors="replace")}
    finally:
        c.close()
