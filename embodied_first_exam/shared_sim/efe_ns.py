"""Namespace helpers for shared environment service workers (stdlib + ctypes only; runs inside the service image with
whatever Python it has, 3.8+).

A worker gets its own mount and network namespace, so the unchanged adapter sees /srv/<per-session files>, /data and
127.0.0.1:8000 as in a per-trial sim container. Inside a service container that has CAP_SYS_ADMIN (podman
--cap-add SYS_ADMIN) a plain unshare(NEWNS|NEWNET) works; otherwise a nested user namespace is tried. If neither works
(e.g. a host without unprivileged user namespaces), `enter()` returns None, with the process back in its original
namespaces.

CLI (used for the collect hook): python efe_ns.py exec [--bind SRC:DST]... -- CMD ARGS...
  enters a fresh mount namespace (child of the caller's), applies the binds, then execs CMD."""
from __future__ import annotations
import ctypes, ctypes.util, errno, fcntl, os, socket, struct, sys

CLONE_NEWNS, CLONE_NEWUSER, CLONE_NEWNET = 0x00020000, 0x10000000, 0x40000000
MS_BIND, MS_REC, MS_PRIVATE = 4096, 16384, 1 << 18
MNT_DETACH = 2
_libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
_libc.mount.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_char_p, ctypes.c_ulong, ctypes.c_void_p]
_libc.umount2.argtypes = [ctypes.c_char_p, ctypes.c_int]


def _err(what: str):
    e = ctypes.get_errno()
    raise OSError(e, f"{what}: {os.strerror(e)}")


def _unshare(flags: int) -> None:
    if _libc.unshare(flags) != 0:
        _err("unshare")


def _write(path: str, text: str) -> None:
    with open(path, "w") as f:
        f.write(text)


def mount(src, dst, fstype, flags, data=None) -> None:
    b = lambda s: None if s is None else s.encode()  # noqa: E731
    if _libc.mount(b(src), b(dst), b(fstype), flags, None if data is None else ctypes.c_char_p(data.encode())) != 0:
        _err(f"mount {src} -> {dst}")


def umount(dst: str) -> None:
    if _libc.umount2(dst.encode(), MNT_DETACH) != 0 and ctypes.get_errno() not in (errno.EINVAL, errno.ENOENT):
        _err(f"umount {dst}")


def lo_up() -> None:
    """Bring the loopback interface of a fresh network namespace up (SIOCGIFFLAGS / SIOCSIFFLAGS)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        ifr = struct.pack("16sH14s", b"lo", 0, b"\0" * 14)
        flags = struct.unpack("16sH14s", fcntl.ioctl(s, 0x8913, ifr))[1]
        fcntl.ioctl(s, 0x8914, struct.pack("16sH14s", b"lo", flags | 0x1 | 0x40, b"\0" * 14))   # IFF_UP | IFF_RUNNING
    finally:
        s.close()


def _setns(fd: int) -> None:
    if _libc.setns(fd, 0) != 0:
        _err("setns")


def _map_ids(uid: int, gid: int) -> None:
    try:
        _write("/proc/self/setgroups", "deny")
    except OSError:
        pass
    _write("/proc/self/uid_map", f"{uid} {uid} 1"); _write("/proc/self/gid_map", f"{gid} {gid} 1")


def enter(net: bool = True) -> str | None:
    """Move this process into a new mount (+ network) namespace. Returns how ("caps" or "userns"), or None if impossible.
    "caps": the container's own capabilities (CAP_SYS_ADMIN, and CAP_NET_ADMIN for the loopback); "userns": a nested
    user namespace, which gives both inside it (rootless podman allows it without extra capabilities). None leaves the
    process where it was; a failure it cannot undo raises."""
    flags = CLONE_NEWNS | (CLONE_NEWNET if net else 0)
    uid, gid, cwd, moved = os.getuid(), os.getgid(), os.getcwd(), False
    home = [os.open(f"/proc/self/ns/{n}", os.O_RDONLY) for n in (("mnt", "net") if net else ("mnt",))]
    try:
        try:
            _unshare(flags); moved = True
            mount(None, "/", None, MS_REC | MS_PRIVATE)
            if net:
                lo_up()
            return "caps"
        except OSError:
            pass
        try:
            _unshare(flags | CLONE_NEWUSER)
        except OSError:
            if moved:                               # e.g. CAP_SYS_ADMIN without CAP_NET_ADMIN: undo the first unshare
                for fd in home:
                    _setns(fd)
                os.chdir(cwd)
            return None
        _map_ids(uid, gid)
        mount(None, "/", None, MS_REC | MS_PRIVATE)
        if net:
            lo_up()
        return "userns"
    finally:
        for fd in home:
            os.close(fd)


def bind(src: str, dst: str, readonly: bool = False) -> None:
    """Bind src over dst (a file over a file, a dir over a dir). A missing dst is created (an empty placeholder)."""
    if os.path.isdir(src):
        os.makedirs(dst, exist_ok=True)
    elif not os.path.exists(dst):
        os.makedirs(os.path.dirname(dst) or "/", exist_ok=True)
        open(dst, "a").close()
    mount(src, dst, None, MS_BIND)
    if readonly:
        mount(None, dst, None, MS_BIND | 0x20 | 1)   # MS_REMOUNT | MS_RDONLY


OURS = ("/proc", "/sys", "/dev", "/tmp", "/run/secrets", "/efe-inst", "/efe-trials", "/efe-shared", "/opt/efe-shared-sim")


def engine_mounts() -> list[str]:
    """What the engine mounted into the container's own tree: above all the GPU driver's files (each a mount over an empty
    file, which an overlay of / shows instead). Not the service's own directories: a session must not see them."""
    with open("/proc/self/mountinfo") as f:
        at = [x.split()[4].encode().decode("unicode_escape") for x in f]
    return sorted({p for p in at if p != "/" and not any(p == o or p.startswith(o + "/") for o in OURS)})


def private_root(d: str, shm_mb: int = 64) -> str:
    """A root of its own for one session, visible only in this mount namespace: the container's files with a writable
    layer above (d/upper), an empty /dev/shm. `d` must not lie on an overlay itself (the instance dir is a host dir)."""
    for x in ("upper", "work", "root"):
        os.makedirs(os.path.join(d, x), exist_ok=True)
    root = os.path.join(d, "root")
    opts = f"lowerdir=/,upperdir={d}/upper,workdir={d}/work"
    try:
        mount("overlay", root, "overlay", 0, opts)
    except OSError:
        mount("overlay", root, "overlay", 0, "userxattr," + opts)      # in a user namespace
    for x in ("proc", "sys", "dev"):
        mount("/" + x, f"{root}/{x}", None, MS_BIND | MS_REC)
    for p in engine_mounts():
        if os.path.exists(p) and not d.startswith(p + "/"):
            bind(p, root + p)
    os.makedirs(root + "/dev/shm", exist_ok=True)
    mount("shm", root + "/dev/shm", "tmpfs", 0, f"mode=1777,size={int(shm_mb)}m")
    return root


def private_tmp(shm_mb: int = 64) -> None:
    """An own /tmp and /dev/shm for a worker that stays in the container's root (reuse mode)."""
    mount("tmp", "/tmp", "tmpfs", 0, "mode=1777")
    mount("shm", "/dev/shm", "tmpfs", 0, f"mode=1777,size={int(shm_mb)}m")


def into(root: str, cwd: str) -> None:
    """In a child before its exec: the session's root and working directory."""
    os.chroot(root)
    os.makedirs(cwd, exist_ok=True)
    os.chdir(cwd)


def main(argv: list[str]) -> int:
    if not argv or argv[0] != "exec" or "--" not in argv:
        print(__doc__); return 2
    i = argv.index("--"); opts, cmd = argv[1:i], argv[i + 1:]
    binds = [opts[k + 1].split(":", 1) for k in range(len(opts)) if opts[k] == "--bind"]
    if binds:
        if enter(net=False) is None:
            print("efe_ns: no mount namespace available", file=sys.stderr); return 125
        for s, d in binds:
            bind(s, d)
    os.execvp(cmd[0], cmd)
    return 127


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
