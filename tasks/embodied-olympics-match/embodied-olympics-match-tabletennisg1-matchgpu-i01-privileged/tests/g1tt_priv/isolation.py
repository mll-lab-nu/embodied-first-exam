"""The program's isolation where the runtime maps no sandbox user (issue #619): the Landlock fallback.

The verifier runs the agent's program as uid 65534 (`nobody`). A rootless container whose user namespace maps one uid
(/proc/self/uid_map `0 <host uid> 1`) has no uid 65534: chown and setuid to it fail with EINVAL. The verifier tells
the two cases apart from its own view, before the program starts and with nothing the agent wrote (`uid_mapped`:
this process's /proc/self/uid_map; the verifier's own chown to 65534 is the second test). Where 65534 is mapped the
verifier drops to it exactly as before. Where it is not, `Fallback` keeps the program away from the verifier's state
by other means. The program runs as the verifier's uid, and:

- privileges: no capabilities (effective, permitted, inheritable, ambient; the bounding set and the securebits too
  where CAP_SETPCAP allows) and no_new_privs, so no execve gives any back;
- files: a Landlock domain (ABI >= 4) lets it read and execute the system trees and its interpreter, read its own
  inputs, and read and write its scratch directory; nothing else (the verifier's files, its logs and results, /tmp,
  /dev/shm unless given as `shared`, other processes' /proc entries) whatever the file modes say. Inside those trees it reads only what
  `nobody` could have read: the trees are walked before the program starts (`exact_rules`), and an entry this uid may
  read but "other" may not (a 0600 file of the image, which a one-uid runtime gives to this uid) gets no rule; its
  siblings get one each. The child probes such entries before the program's code runs. The domain also keeps ptrace,
  process_vm_readv and /proc/<pid>/mem of the verifier out of reach, and no TCP connection is possible;
- other processes: a seccomp filter (inherited by every process the program starts, never removed) hands every
  syscall that acts on another process by pid to the verifier (kill, tkill, tgkill, rt_sigqueueinfo,
  rt_tgsigqueueinfo, pidfd_open, fcntl F_SETOWN, prlimit64, setpriority, ioprio_set, sched_setaffinity,
  sched_setscheduler, sched_setparam, sched_setattr), which lets it through only when every target is one of the
  program's own processes (kill(-1) reaches exactly those). F_SETOWN_EX, FIOSETOWN and SIOCSPGRP (a target behind a
  pointer) are refused. With Landlock ABI >= 6 the domain scopes signals and abstract sockets as well;
- what the uid would have separated: SysV IPC, the kernel keyrings, inotify / fanotify watches and AF_UNIX sockets
  are refused, and so is io_uring (its socket and xattr operations would pass the filter's checks); setxattr / removexattr on a path are refused; chmod / fchmod / fchmodat are answered with success and
  not performed (the program's uid owns the verifier's files, and Landlock does not cover metadata);
- processes: the filter is the program's mark (Seccomp_filters above the verifier's own count, NoNewPrivs 1), so
  `end_processes()` ends every process the program started, also those that left its session, without kill(-1);
- limits: the program's own resource envelope is the uid drop's. Nothing of the fallback stays in the program's address
  space (the preexec work ends at execve; RLIMIT_AS and the rest are set by the program's launcher after it, as
  before). The program's task limit is the supervisor's: with `nproc` it counts the program's own tasks at every
  clone / fork / vfork / clone3 (EAGAIN at `nproc`, as `nobody`'s limit did). RLIMIT_NPROC is left as inherited
  (`env`): the kernel counts it per uid in the whole user namespace, and a rootless runtime puts every container of
  its user in one namespace as the same uid 0, so other trials' tasks count too and no process here can see them;
- shared directories (`shared`, e.g. /dev/shm for POSIX semaphores, which multiprocessing needs): a sticky
  world-writable directory `nobody` could use is the program's too, only while it holds nothing that `nobody` could
  not read and write (checked; fail closed).

What stays (Landlock has no right for it): stat() and path lookup are not restricted, so the program can learn
whether a path it names exists, and its size, mode and times; not its contents, and not the names in a directory.

Fail closed: without Landlock ABI >= 4, seccomp user notification (Linux >= 5.9) or a working self-check, the fallback
raises SandboxUnavailable (an OSError): the trial is the verifier's error (infra), and the program never runs.
"""
from __future__ import annotations

import ctypes
import errno
import fcntl
import os
import platform
import select
import signal
import socket
import stat
import struct
import threading
import time

SANDBOX_UID = 65534
UID_DROP, FALLBACK = "uid-drop", "landlock-fallback"
LANDLOCK_ABI_MIN = 4


class SandboxUnavailable(OSError):
    """The fallback cannot be set up here: the verifier's error (infra), never an unsandboxed run."""


def uid_mapped(uid: int = SANDBOX_UID, uid_map: str = "/proc/self/uid_map") -> bool:
    """Whether `uid` exists in this process's user namespace, read from this process's own /proc/self/uid_map (no
    file of the program's, no environment variable). A kernel without user namespaces has no uid_map: every uid
    exists. Any other read error is raised (the caller's infra error)."""
    try:
        with open(uid_map) as f:
            text = f.read()
    except FileNotFoundError:
        return True
    for line in text.splitlines():
        parts = line.split()
        if len(parts) != 3:
            continue
        first, _outside, count = (int(p) for p in parts)
        if first <= uid < first + count:
            return True
    return False


# ------------------------------------------------------------------------------------------------ the kernel's ABI
_ARCHES = {   # syscall numbers (x86_64: arch/x86/entry/syscalls/syscall_64.tbl; aarch64: asm-generic/unistd.h)
    "x86_64": dict(
        audit=0xC000003E, x32=True, seccomp=317, capget=125, capset=126,
        pid=dict(kill=62, tkill=200, tgkill=234, rt_sigqueueinfo=129, rt_tgsigqueueinfo=297, pidfd_open=434,
                 prlimit64=302, sched_setaffinity=203, sched_setscheduler=144, sched_setparam=142,
                 sched_setattr=314),
        who=dict(setpriority=141, ioprio_set=251), fcntl=72, ioctl=16, socket=41,
        spawn=(56, 57, 58, 435),                                     # clone, fork, vfork, clone3
        refuse=(29, 30, 31, 67, 64, 65, 66, 220, 68, 69, 70, 71,      # SysV shm, sem, msg
                248, 249, 250,                                       # add_key, request_key, keyctl
                188, 189, 197, 198, 463, 466,                        # setxattr, lsetxattr, removexattr, ..., *at
                254, 300, 301,                                       # inotify_add_watch, fanotify_init, _mark
                425, 426, 427),                                      # io_uring_setup, _enter, _register
        noop=(90, 91, 268, 452)),                                    # chmod, fchmod, fchmodat, fchmodat2
    "aarch64": dict(
        audit=0xC00000B7, x32=False, seccomp=277, capget=90, capset=91,
        pid=dict(kill=129, tkill=130, tgkill=131, rt_sigqueueinfo=138, rt_tgsigqueueinfo=240, pidfd_open=434,
                 prlimit64=261, sched_setaffinity=122, sched_setscheduler=119, sched_setparam=118,
                 sched_setattr=274),
        who=dict(setpriority=140, ioprio_set=30), fcntl=25, ioctl=29, socket=198,
        spawn=(220, 435),                                            # clone, clone3
        refuse=(194, 196, 195, 197, 190, 193, 191, 192, 186, 189, 188, 187,
                217, 218, 219,
                5, 6, 14, 15, 463, 466,
                27, 262, 263,
                425, 426, 427),
        noop=(52, 53, 452)),
}
_F_SETOWN, _F_SETOWN_EX = 8, 15
_FIOSETOWN, _SIOCSPGRP = 0x8901, 0x8902
_AF_UNIX = 1
_PRIO_PROCESS, _PRIO_PGRP = 0, 1                   # setpriority's `which`
_IOPRIO_WHO_PROCESS, _IOPRIO_WHO_PGRP = 1, 2       # ioprio_set's `which`

_RET_KILL_PROCESS, _RET_ALLOW, _RET_ERRNO, _RET_USER_NOTIF = 0x80000000, 0x7FFF0000, 0x00050000, 0x7FC00000
_LD_ABS, _JEQ, _JGE, _RET = 0x20, 0x15, 0x35, 0x06
_SECCOMP_SET_MODE_FILTER, _SECCOMP_GET_NOTIF_SIZES = 1, 3
_SECCOMP_FILTER_FLAG_NEW_LISTENER = 1 << 3
_NOTIF_RECV, _NOTIF_SEND = 0xC0502100, 0xC0182101  # SECCOMP_IOCTL_NOTIF_RECV / _SEND (80- and 24-byte structs)
_NOTIF = struct.Struct("<QIIiIQ6Q")                # seccomp_notif: id, pid, flags, data{nr, arch, ip, args[6]}
_RESP = struct.Struct("<QqiI")                     # seccomp_notif_resp: id, val, error, flags
_FLAG_CONTINUE = 1

_FS_EXECUTE, _FS_WRITE_FILE, _FS_READ_FILE, _FS_READ_DIR = 1, 2, 4, 8
_FS_ALL = ((1 << 13) - 1) | (1 << 13) | (1 << 14)  # v1 .. make_sym, refer (ABI 2), truncate (ABI 3)
_NET_TCP = 1 | 2                                    # bind, connect (ABI 4)
_SCOPE_ABSTRACT_UNIX, _SCOPE_SIGNAL = 1, 2          # ABI 6
_READ = _FS_READ_FILE | _FS_READ_DIR
_READ_EXEC = _FS_EXECUTE | _READ
_FILE_RIGHTS = _FS_EXECUTE | _FS_READ_FILE | _FS_WRITE_FILE | (1 << 14)
SYSTEM_TREES = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/libx32", "/etc")
PROC_FILES = ("/proc/cpuinfo", "/proc/meminfo", "/proc/stat", "/proc/loadavg", "/proc/version", "/proc/filesystems",
              "/proc/sys", "/sys")
DEV_FILES = ("/dev/null", "/dev/zero", "/dev/urandom", "/dev/random", "/dev/full")


def _libc():
    return ctypes.CDLL(None, use_errno=True)


def landlock_abi() -> int:
    """The kernel's Landlock ABI version (0: none)."""
    v = _libc().syscall(444, None, 0, 1)    # landlock_create_ruleset(NULL, 0, LANDLOCK_CREATE_RULESET_VERSION)
    return max(int(v), 0)


def _status(pid, fields=("Seccomp_filters", "NoNewPrivs", "Tgid", "State")) -> dict | None:
    """Some fields of /proc/<pid>/status (a thread id works too), None when there is no such task."""
    try:
        with open(f"/proc/{pid}/status") as f:
            text = f.read()
    except (FileNotFoundError, ProcessLookupError):
        return None
    except OSError:
        return None
    out = {}
    for line in text.splitlines():
        k, _, v = line.partition(":")
        if k in fields:
            out[k] = v.strip()
    return out


def own_filters() -> int:
    """This process's count of seccomp filters (Linux >= 5.9); SandboxUnavailable when the kernel does not say."""
    st = _status("self") or {}
    if "Seccomp_filters" not in st:
        raise SandboxUnavailable(errno.ENOSYS, "landlock fallback: /proc/self/status has no Seccomp_filters "
                                 "(Linux >= 5.9 is needed to recognise the program's processes)")
    return int(st["Seccomp_filters"])


def _ppid(pid) -> int | None:
    try:
        with open(f"/proc/{pid}/stat") as f:
            return int(f.read().rsplit(")", 1)[1].split()[1])
    except (OSError, IndexError, ValueError):
        return None


def descends_from(pid, root: int) -> bool:
    """Whether task `pid` is below process `root` (its parent chain reaches it). The verifier is the program's
    subreaper while it runs (Fallback.start), so no process the program starts can leave this tree."""
    seen = 0
    p = _ppid(pid)
    while p and seen < 4096:
        if p == root:
            return True
        p, seen = _ppid(p), seen + 1
    return False


def is_marked(pid, base: int, root: int | None = None) -> bool:
    """Whether task `pid` is one of the program's: more seccomp filters than the verifier's own `base` and
    no_new_privs (neither can be undone by the task or anything it starts) and, given `root` (the verifier), below it.
    Zombies hold nothing: not marked.

    Assumption: no other process below the verifier installs a seccomp filter of its own (no verifier code does).
    Fallback.start() checks it: a marked process below the verifier before the program exists is refused (fail
    closed), so the mark never takes in a process of the verifier's."""
    st = _status(pid)
    if not st or "Seccomp_filters" not in st:
        return False
    if st.get("State", "").startswith(("Z", "X")):
        return False
    if not (int(st["Seccomp_filters"]) > base and st.get("NoNewPrivs") == "1"):
        return False
    return root is None or descends_from(pid, root)


def _below(root: int) -> set[int] | None:
    """The processes below `root`, from the kernel's children lists (/proc/<pid>/task/<tid>/children): a walk of
    the verifier's own tree, not of every process. None where the kernel has no children lists."""
    out, frontier = set(), [root]
    while frontier:
        p = frontier.pop()
        try:
            tids = os.listdir(f"/proc/{p}/task")
        except OSError:
            continue
        for t in tids:
            try:
                with open(f"/proc/{p}/task/{t}/children") as f:
                    kids = f.read().split()
            except FileNotFoundError:
                if p == root and not os.path.exists(f"/proc/{p}/task/{t}/children"):
                    return None                      # no CONFIG_PROC_CHILDREN
                continue
            except OSError:
                continue
            for k in kids:
                k = int(k)
                if k not in out:
                    out.add(k)
                    frontier.append(k)
    return out


def marked_pids(base: int, root: int) -> list[int]:
    """The live processes below `root` that carry the mark (thread group leaders; their threads carry it too)."""
    below = _below(root)
    if below is None:                                # every process's parent, from /proc/<pid>/stat
        parent = {}
        for name in os.listdir("/proc"):
            if name.isdigit():
                pp = _ppid(name)
                if pp is not None:
                    parent[int(name)] = pp
        below, frontier = set(), {root}
        while frontier:
            frontier = {p for p, pp in parent.items() if pp in frontier and p not in below}
            below |= frontier
    return sorted(p for p in below if is_marked(p, base))


def _pgrp(pid: str) -> int | None:
    try:
        with open(f"/proc/{pid}/stat") as f:
            return int(f.read().rsplit(")", 1)[1].split()[2])
    except (OSError, IndexError, ValueError):
        return None


def _group_members(pgid: int) -> list[int]:
    return [int(n) for n in os.listdir("/proc") if n.isdigit() and _pgrp(n) == pgid]


def _pidfd_open(pid: int) -> int:
    if hasattr(os, "pidfd_open"):
        return os.pidfd_open(pid)
    fd = _libc().syscall(434, pid, 0)                  # pidfd_open (an interpreter built without it)
    if fd < 0:
        raise OSError(ctypes.get_errno(), "pidfd_open")
    return fd


def _pidfd_signal(fd: int, sig: int) -> None:
    if hasattr(signal, "pidfd_send_signal"):
        signal.pidfd_send_signal(fd, sig)
    elif _libc().syscall(424, fd, sig, None, 0) != 0:  # pidfd_send_signal
        raise OSError(ctypes.get_errno(), "pidfd_send_signal")


def _signal_marked(pid: int, sig: int, base: int, root: int) -> bool:
    """Send `sig` to `pid` through a pidfd, only if the process the pidfd pins still is one of the program's (no pid
    reuse in between)."""
    try:
        fd = _pidfd_open(pid)
    except OSError:
        return False
    try:
        if not is_marked(pid, base, root):
            return False
        if sig:
            _pidfd_signal(fd, sig)
        return True
    except OSError:
        return False
    finally:
        os.close(fd)


def _reap(root: int, pids, keep=()) -> None:
    """Collect the zombies among `pids` (processes of the program this process killed) that it adopted as their
    subreaper; never another child's (a Popen's own child stays its own: `keep`)."""
    if root != os.getpid():
        return
    for pid in pids:
        if pid in keep or _ppid(pid) != root:
            continue
        try:
            os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            pass


QUIET_S = 0.3   # how long the program's tree must stay empty before the sweep counts it ended


def end_marked(base: int, root: int | None = None, rounds: int = 50, min_s: float = 2.0, keep=()) -> bool:
    """SIGKILL every process of the program (the mark, below `root`: this process by default), round after round,
    until none is left (True) or `rounds` rounds and `min_s` seconds have passed with one still alive (False). The
    killed ones this process adopted are collected, except the pids in `keep` (a Popen's own child). Never raises."""
    root = os.getpid() if root is None else root
    t_end, n, killed, quiet_since = time.monotonic() + min_s, 0, set(), None
    while True:
        n += 1
        try:
            left = marked_pids(base, root)
        except OSError:
            left = [0]
        if not left:
            # one empty scan is not enough: an orphan whose parent was just reaped is in no parent chain until the
            # kernel hands it to this subreaper; so the tree must stay empty for QUIET_S
            now = time.monotonic()
            quiet_since = now if quiet_since is None else quiet_since
            if now - quiet_since >= QUIET_S:
                try:
                    _reap(root, killed, keep)
                except OSError:
                    pass
                return True
            time.sleep(0.02)
            continue
        quiet_since = None
        if n >= rounds and time.monotonic() >= t_end:
            return False
        for pid in left:
            if _signal_marked(pid, signal.SIGKILL, base, root):
                killed.add(pid)
        time.sleep(0.05)


def become_subreaper() -> int:
    """Make this process the subreaper of everything below it (PR_SET_CHILD_SUBREAPER); returns the previous setting."""
    libc = _libc()
    old = ctypes.c_int(0)
    libc.prctl(37, ctypes.byref(old), 0, 0, 0)          # PR_GET_CHILD_SUBREAPER
    if libc.prctl(36, 1, 0, 0, 0) != 0:                 # PR_SET_CHILD_SUBREAPER
        raise SandboxUnavailable(ctypes.get_errno(), "landlock fallback: PR_SET_CHILD_SUBREAPER")
    return old.value


# ------------------------------------------------------------------------------------------------ the fallback
def _bpf(arch: dict, spawn: bool = False) -> bytes:
    """The seccomp program: USER_NOTIF for the pid syscalls (and, with `spawn`, the calls that create a task),
    refusals and no-ops as listed, everything else allowed."""
    prog: list[tuple[int, int, int, int]] = []

    def ins(code, jt, jf, k):
        prog.append((code, jt, jf, k))

    def ret_if(nr, value):                     # if A == nr: return value
        ins(_JEQ, 0, 1, nr)
        ins(_RET, 0, 0, value)

    eperm, eacces = _RET_ERRNO | errno.EPERM, _RET_ERRNO | errno.EACCES
    ins(_LD_ABS, 0, 0, 4)                      # seccomp_data.arch
    ins(_JEQ, 1, 0, arch["audit"])
    ins(_RET, 0, 0, _RET_KILL_PROCESS)         # another ABI (i386, x32 below): not this program's
    ins(_LD_ABS, 0, 0, 0)                      # seccomp_data.nr
    if arch["x32"]:
        ins(_JGE, 0, 1, 0x40000000)
        ins(_RET, 0, 0, _RET_KILL_PROCESS)
    for nr in list(arch["pid"].values()) + list(arch["who"].values()) + (list(arch["spawn"]) if spawn else []):
        ret_if(nr, _RET_USER_NOTIF)
    for nr in arch["refuse"]:
        ret_if(nr, eperm)
    for nr in arch["noop"]:
        ret_if(nr, _RET_ERRNO | 0)             # success, not performed
    # fcntl(fd, cmd): F_SETOWN to the verifier, F_SETOWN_EX refused; ioctl(fd, cmd): FIOSETOWN / SIOCSPGRP refused;
    # socket(domain): AF_UNIX refused. seccomp_data.args[i] (low 32 bits) is at 16 + 8 i.
    ins(_JEQ, 0, 6, arch["fcntl"])
    ins(_LD_ABS, 0, 0, 24)
    ins(_JEQ, 0, 1, _F_SETOWN)
    ins(_RET, 0, 0, _RET_USER_NOTIF)
    ins(_JEQ, 0, 1, _F_SETOWN_EX)
    ins(_RET, 0, 0, eperm)
    ins(_RET, 0, 0, _RET_ALLOW)
    ins(_JEQ, 0, 6, arch["ioctl"])
    ins(_LD_ABS, 0, 0, 24)
    ins(_JEQ, 0, 1, _FIOSETOWN)
    ins(_RET, 0, 0, eperm)
    ins(_JEQ, 0, 1, _SIOCSPGRP)
    ins(_RET, 0, 0, eperm)
    ins(_RET, 0, 0, _RET_ALLOW)
    ins(_JEQ, 0, 4, arch["socket"])
    ins(_LD_ABS, 0, 0, 16)
    ins(_JEQ, 0, 1, _AF_UNIX)
    ins(_RET, 0, 0, eacces)
    ins(_RET, 0, 0, _RET_ALLOW)
    ins(_RET, 0, 0, _RET_ALLOW)
    return b"".join(struct.pack("<HBBI", *i) for i in prog)


class _FProg(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]


class _CapHeader(ctypes.Structure):
    _fields_ = [("version", ctypes.c_uint32), ("pid", ctypes.c_int)]


class _CapData(ctypes.Structure):
    _fields_ = [("effective", ctypes.c_uint32), ("permitted", ctypes.c_uint32), ("inheritable", ctypes.c_uint32)]


class _Ruleset(ctypes.Structure):
    _fields_ = [("fs", ctypes.c_uint64), ("net", ctypes.c_uint64), ("scoped", ctypes.c_uint64)]


class _PathBeneath(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed", ctypes.c_uint64), ("fd", ctypes.c_int32)]


def _covers(rule: str, path: str) -> bool:
    return path == rule or path.startswith(rule.rstrip("/") + "/")


MAX_RULES = 20000           # more Landlock rules than this: the trees are too fragmented (fail closed)
_HIDDEN, _UNLISTED = 1, 2
_PSEUDO = ("/proc", "/dev")   # not walked: their entries are not the image's files (/sys is walked)


def _lost(st, uid: int, gids) -> int:
    """What `nobody` could not do with this entry that `uid` (without capabilities, so the permission bits decide)
    can: _HIDDEN (a file it could not read, a directory it could not enter), _UNLISTED (a directory it could enter but
    not list) or 0. Owner and group bits apply to this uid only where it is the owner or in the group; the uid drop
    left `nobody` the "other" bits."""
    m = st.st_mode
    if stat.S_ISLNK(m):
        return 0                                     # a link reaches only what the rules allow at its target
    if st.st_uid == uid:
        own = (m >> 6) & 7
    elif st.st_gid in gids:
        own = (m >> 3) & 7
    else:
        return 0                                     # this uid gets the "other" bits too
    lost = own & ~m & 7
    if stat.S_ISDIR(m):
        return _HIDDEN if lost & 1 else (_UNLISTED if lost & 4 else 0)
    return _HIDDEN if lost & 4 else 0


def exact_rules(roots, uid: int | None = None, gids=None, max_rules: int = MAX_RULES) -> dict:
    """The Landlock rule paths that give this uid, in the trees `roots`, what `nobody` could read there and no more.

    A tree with no entry `nobody` would have been kept from is one rule. Otherwise the walk descends: every clean
    child of a tree with such an entry is a rule of its own, the entry itself (and a directory `nobody` could enter
    but not list) gets none, and symbolic links get none (the rules decide at their targets). Returns {"rules",
    "hidden", "unlisted", "entries", "seconds"}. Raises SandboxUnavailable over `max_rules` rules.
    """
    t0 = time.monotonic()
    uid = os.getresuid()[1] if uid is None else uid      # the effective uid: what the permission bits are checked with
    gids = (set(os.getgroups()) | {os.getresgid()[1]}) if gids is None else set(gids)
    rules: list[str] = []
    hidden: list[str] = []
    unlisted: list[str] = []
    entries = [0]

    def enter(path: str, st):
        """(verdict, None) for an entry decided at once; (None, frame) for a listed directory still to walk."""
        entries[0] += 1
        lost = _lost(st, uid, gids)
        if lost == _HIDDEN:
            hidden.append(path)
            return False, None
        if not stat.S_ISDIR(st.st_mode):
            return True, None
        dirty = lost == _UNLISTED
        if dirty:
            unlisted.append(path)
        try:
            with os.scandir(path) as it:
                children = list(it)
        except OSError:
            hidden.append(path)                      # this uid cannot list it either: no rule, nothing below
            return False, None
        return None, [path, iter(children), [], dirty]   # path, children left, clean children, dirty

    def visit(path: str, st) -> bool:
        """True: the whole subtree is clean (a rule at `path` covers it). False: its rules are in `rules`.

        Iterative (an explicit stack, not recursion): the submitted tree may nest deeper than Python's stack."""
        verdict, frame = enter(path, st)
        if frame is None:
            return verdict
        stack = [frame]
        while True:
            top = stack[-1]
            for e in top[1]:
                try:
                    cst = e.stat(follow_symlinks=False)
                except OSError:
                    top[3] = True                    # gone or unreadable: no rule for it
                    continue
                verdict, frame = enter(e.path, cst)
                if frame is not None:
                    stack.append(frame)
                    break
                if verdict:
                    if not stat.S_ISLNK(cst.st_mode):
                        top[2].append(e.path)
                else:
                    top[3] = True
            else:
                stack.pop()
                dpath, _, clean_children, dirty = top
                if dirty:
                    rules.extend(clean_children)
                    if len(rules) > max_rules:
                        raise SandboxUnavailable(errno.E2BIG,
                                                 f"landlock fallback: over {max_rules} rules for the read trees")
                if not stack:
                    return not dirty
                if dirty:
                    stack[-1][3] = True
                else:
                    stack[-1][2].append(dpath)

    done: list[str] = []
    for root in sorted({os.path.realpath(r) for r in roots}, key=len):
        if any(_covers(d, root) for d in done) or any(_covers(p, root) for p in _PSEUDO):
            continue
        try:
            st = os.lstat(root)
        except OSError:
            continue
        done.append(root)
        up, blocked = os.path.dirname(root), False
        while not blocked and up and up != "/":      # `nobody` had to pass through every directory above it
            try:
                blocked = _lost(os.stat(up), uid, gids) == _HIDDEN
            except OSError:
                blocked = True
            up = os.path.dirname(up)
        if blocked:
            hidden.append(root)
            continue
        if visit(root, st):
            rules.append(root)
    return {"rules": rules, "hidden": hidden, "unlisted": unlisted, "entries": entries[0],
            "seconds": round(time.monotonic() - t0, 3)}


class Fallback:
    """The program's isolation without the uid change (module docstring). Prepared in the trusted parent before the
    program starts; `preexec()` is the Popen preexec_fn (it imports nothing: everything is built here).

        fb = Fallback(landlock=dict(read_exec=[...], read=[policy], write=[scratch], protect=[trusted, out]))
        fb.start()                                   # the verifier's side of the seccomp filter (a thread)
        try:
            p = subprocess.Popen(..., preexec_fn=fb.preexec(), env={**env, **fb.env(...)})
        except subprocess.SubprocessError as exc:
            raise fb.spawn_failed(exc)
        fb.spawned()
        ...
        fb.end_processes(); fb.close()

    `landlock=None`: the program applies its Landlock domain itself after exec (EmbodiedSWE's esw_proxy.sandbox).
    """

    def __init__(self, *, landlock: dict | None = None, head=None, landlock_min: int = LANDLOCK_ABI_MIN,
                 nproc: int | None = None):
        try:
            self._init(landlock, head, landlock_min, nproc)
        except SandboxUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 -- any failure to set up is the verifier's, never the program's
            raise SandboxUnavailable(errno.EPERM, f"landlock fallback: setup failed: {type(exc).__name__}: {exc}") \
                from exc

    def _init(self, landlock, head, landlock_min, nproc) -> None:
        self.abi = landlock_abi()
        if self.abi < landlock_min:
            raise SandboxUnavailable(errno.ENOSYS, f"landlock fallback: this kernel offers Landlock ABI {self.abi}, "
                                     f"{landlock_min} or later is needed to run the program without uid 65534")
        arch = _ARCHES.get(platform.machine())
        if arch is None:
            raise SandboxUnavailable(errno.ENOSYS, f"landlock fallback: no seccomp table for {platform.machine()}")
        self.base = own_filters()
        self.libc = _libc()
        self.arch = arch
        sizes = (ctypes.c_uint16 * 3)()
        if self.libc.syscall(arch["seccomp"], _SECCOMP_GET_NOTIF_SIZES, 0, ctypes.byref(sizes)) != 0:
            raise SandboxUnavailable(ctypes.get_errno(), "landlock fallback: no seccomp user notification "
                                     "(SECCOMP_GET_NOTIF_SIZES failed; Linux >= 5.9 is needed)")
        if sizes[0] < _NOTIF.size or sizes[1] < _RESP.size:
            raise SandboxUnavailable(errno.EINVAL, f"landlock fallback: unexpected seccomp_notif sizes {list(sizes)}")
        self.nproc = nproc                             # the program's own task limit (as `nobody`'s RLIMIT_NPROC)
        self._filter = ctypes.create_string_buffer(_bpf(arch, spawn=nproc is not None))
        self._fprog = _FProg(len(self._filter.raw) // 8, ctypes.cast(self._filter, ctypes.c_void_p))
        self._hdr = _CapHeader(0x20080522, 0)          # _LINUX_CAPABILITY_VERSION_3
        self._caps = (_CapData * 2)()
        try:
            with open("/proc/sys/kernel/cap_last_cap") as f:
                self._last_cap = int(f.read())
        except OSError:
            self._last_cap = 40
        self.head = head
        self.scoped = _SCOPE_ABSTRACT_UNIX | _SCOPE_SIGNAL if self.abi >= 6 else 0
        self.protect = []
        self._ruleset = None
        if landlock is not None:
            self._ruleset = self._build_ruleset(landlock)
        self._sock_parent = self._sock_child = None
        self._listener = None
        self._thread = None
        self._stop = threading.Event()
        self._ready = threading.Event()
        self.error = None
        self.refused = 0
        self.allowed = 0
        self.nproc_refused = 0
        self._dumpable = None
        self._subreaper = None
        self.root = os.getpid()
        self.mode = FALLBACK

    # -------------------------------------------------------------------------------- Landlock (built in the parent)
    def _build_ruleset(self, spec: dict) -> int:
        """A ruleset fd with every rule but the child's own /proc/<pid> (added in preexec). Refuses (fail closed) a rule
        that would cover a protected path."""
        self.protect = [os.path.realpath(p) for p in spec.get("protect", ())]
        read_exec = list(SYSTEM_TREES) + [os.fspath(p) for p in spec.get("read_exec", ())]
        read = list(PROC_FILES) + [os.fspath(p) for p in spec.get("read", ())]
        write = [os.fspath(p) for p in spec.get("write", ())]
        shared = [os.fspath(p) for p in spec.get("shared", ()) if os.path.isdir(p)]
        for path in shared:                              # e.g. /dev/shm: nobody could use it (1777); so may the program
            self._check_shared(path)
        for path in read_exec + read + write + shared:
            real = os.path.realpath(path)
            for q in self.protect:
                if _covers(real, q):
                    raise SandboxUnavailable(errno.EPERM, f"landlock fallback: the rule for {path} ({real}) would "
                                             f"open the verifier's {q} to the program")
        # what nobody could not have read in these trees gets no rule (exact_rules); /proc and /dev entries as listed
        walk_x = exact_rules(read_exec)
        walk_r = exact_rules([p for p in read if not any(_covers(q, p) for q in _PSEUDO)])
        self.walk = {k: walk_x[k] + walk_r[k] for k in ("rules", "hidden", "unlisted", "entries", "seconds")}
        rules = [(p, _READ_EXEC) for p in walk_x["rules"]] + [(p, _READ) for p in walk_r["rules"]]
        rules += [(p, _READ) for p in read if any(_covers(q, p) for q in _PSEUDO)]
        rules += [(p, _FS_ALL) for p in write + shared]
        self.shared = shared
        rules += [(p, _FS_READ_FILE | _FS_WRITE_FILE) for p in DEV_FILES]
        self.probes = (self.walk["hidden"] + self.walk["unlisted"])[:16]
        for path, _ in rules:
            real = os.path.realpath(path)
            for q in self.protect:
                if _covers(real, q):
                    raise SandboxUnavailable(errno.EPERM, f"landlock fallback: the rule for {path} ({real}) would "
                                             f"open the verifier's {q} to the program")
        rs = _Ruleset(_FS_ALL, _NET_TCP, self.scoped)
        fd = self.libc.syscall(444, ctypes.byref(rs), 24 if self.abi >= 6 else 16, 0)
        if fd < 0:
            raise SandboxUnavailable(ctypes.get_errno(), "landlock fallback: landlock_create_ruleset")
        for path, acc in rules:
            try:
                pfd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            except OSError:
                continue
            try:
                if not os.path.isdir(path):
                    acc &= _FILE_RIGHTS
                attr = _PathBeneath(acc, pfd)
                if self.libc.syscall(445, fd, 1, ctypes.byref(attr), 0) != 0:
                    os.close(fd)
                    raise SandboxUnavailable(ctypes.get_errno(), f"landlock fallback: landlock_add_rule {path}")
            finally:
                os.close(pfd)
        self._own_proc = _PathBeneath(_READ, -1)
        return fd

    @staticmethod
    def _check_shared(path: str) -> None:
        """A sticky world-writable directory `nobody` could use (/dev/shm), given to the program whole: fail closed
        while it holds anything this uid could read, write or remove and `nobody` could not (the verifier keeps
        nothing there; in a container whose /dev/shm this uid owns that means it must hold nothing at all)."""
        uid, gids = os.getresuid()[1], set(os.getgroups()) | {os.getresgid()[1]}
        st = os.stat(path)
        if st.st_mode & 0o1007 != 0o1007:
            raise SandboxUnavailable(errno.EPERM, f"landlock fallback: {path} is not a sticky world-writable directory")

        def more(st) -> int:                         # the bits this uid has on it and "other" lacks
            if st.st_uid == uid:
                own = (st.st_mode >> 6) & 7
            elif st.st_gid in gids:
                own = (st.st_mode >> 3) & 7
            else:
                return 0
            return own & ~st.st_mode & (7 if stat.S_ISDIR(st.st_mode) else 6)

        for dirpath, dirs, files in os.walk(path):
            dst = os.lstat(dirpath)
            removable = bool(dst.st_mode & stat.S_ISVTX) and dst.st_uid == uid   # the sticky dir's owner removes all
            for name in dirs + files:
                p = os.path.join(dirpath, name)
                est = os.lstat(p)
                if removable or (not stat.S_ISLNK(est.st_mode) and more(est)):
                    raise SandboxUnavailable(errno.EPERM, f"landlock fallback: {p} is in the shared {path}, and the "
                                             "program could reach it where nobody could not")

    def env(self, name: str) -> dict:
        """The environment entry that tells the program's launcher (esw_proxy.py, worker.py) to leave RLIMIT_NPROC as
        inherited. Under the uid drop RLIMIT_NPROC counted the program's tasks alone (`nobody` had no others). Here
        the uid is the verifier's, and the kernel counts RLIMIT_NPROC per uid in the whole user namespace: under a
        rootless runtime that is every container of the same user (all uid 0), whose tasks this container's /proc
        does not show, so no limit computed here can leave the program its share (it was over the limit before it
        started on a loaded host, and every fork failed with EAGAIN). The supervisor is the limit instead (`nproc`:
        every clone / fork / vfork / clone3 of the program is refused with EAGAIN once its own tasks reach `nproc`).
        Clones in flight at the same moment can pass that count by at most the program's tasks then waiting in them;
        the container's pids limit bounds the rest."""
        return {name: "1"}

    def program_tasks(self) -> int:
        """The program's tasks now (processes and threads): what RLIMIT_NPROC counted for `nobody`."""
        n = 0
        for pid in marked_pids(self.base, self.root):
            st = _status(pid, ("Threads",)) or {}
            n += int(st.get("Threads", "1") or 1)
        return n

    # -------------------------------------------------------------------------------- the child (Popen preexec_fn)
    def preexec(self):
        libc, sock, head = self.libc, self._sock_child, self.head
        ruleset, own_proc, protect = self._ruleset, getattr(self, "_own_proc", None), self.protect
        probes = list(getattr(self, "probes", ()))
        hdr, caps, last_cap, fprog, seccomp_nr = self._hdr, self._caps, self._last_cap, self._fprog, self.arch["seccomp"]

        def fail(msg):
            try:
                sock.send(b"E" + msg.encode()[:900])
            except OSError:
                pass
            raise SandboxUnavailable(errno.EPERM, msg)

        def run():
            if head is not None:
                head()
            libc.setgroups(0, None)               # no supplementary groups, as `nobody` had (best effort)
            libc.prctl(28, 0xEF, 0, 0, 0)         # PR_SET_SECUREBITS: NOROOT, NO_SETUID_FIXUP, ... (needs SETPCAP)
            for cap in range(last_cap + 1):
                libc.prctl(24, cap, 0, 0, 0)      # PR_CAPBSET_DROP (needs SETPCAP; best effort, NNP below holds)
            libc.prctl(47, 4, 0, 0, 0)            # PR_CAP_AMBIENT_CLEAR_ALL
            ctypes.memset(caps, 0, ctypes.sizeof(caps))
            if libc.capset(ctypes.byref(hdr), caps) != 0:
                fail(f"capset: errno {ctypes.get_errno()}")
            if libc.prctl(38, 1, 0, 0, 0) != 0:   # PR_SET_NO_NEW_PRIVS
                fail(f"PR_SET_NO_NEW_PRIVS: errno {ctypes.get_errno()}")
            if libc.capget(ctypes.byref(hdr), caps) != 0 or any(
                    c.effective or c.permitted or c.inheritable for c in caps) or libc.prctl(39, 0, 0, 0, 0) != 1:
                fail("capabilities or no_new_privs not in force")
            if ruleset is not None:
                try:
                    pfd = os.open(f"/proc/{os.getpid()}", os.O_PATH | os.O_CLOEXEC)
                except OSError as exc:
                    fail(f"/proc/self: {exc}")
                own_proc.fd = pfd
                rc = libc.syscall(445, ruleset, 1, ctypes.byref(own_proc), 0)
                os.close(pfd)
                if rc != 0:
                    fail(f"landlock_add_rule /proc/self: errno {ctypes.get_errno()}")
                if libc.syscall(446, ruleset, 0) != 0:
                    fail(f"landlock_restrict_self: errno {ctypes.get_errno()}")
                os.close(ruleset)
            lfd = libc.syscall(seccomp_nr, _SECCOMP_SET_MODE_FILTER, _SECCOMP_FILTER_FLAG_NEW_LISTENER,
                               ctypes.byref(fprog))
            if lfd < 0:
                fail(f"seccomp(NEW_LISTENER): errno {ctypes.get_errno()}")
            try:
                socket.send_fds(sock, [b"L"], [lfd])
            except OSError as exc:
                fail(f"handing the seccomp listener to the verifier: {exc}")
            os.close(lfd)                         # the program never holds its own filter's listener
            try:                                  # self-check: the verifier is out of reach
                os.kill(os.getppid(), 0)
                fail("self-check: the verifier can be signalled")
            except PermissionError:
                pass
            except OSError as exc:
                fail(f"self-check: signalling the verifier gave {exc!r}, not EPERM")
            for p in protect:
                for probe, flags in ((p, os.O_RDONLY), (os.path.join(p, ".sandbox-probe"), os.O_WRONLY | os.O_CREAT)):
                    try:
                        fd = os.open(probe, flags | os.O_CLOEXEC, 0o600)
                    except (PermissionError, FileNotFoundError, NotADirectoryError):
                        continue
                    except OSError:
                        continue
                    os.close(fd)
                    fail(f"self-check: {probe} is reachable")
            for probe in probes:                  # what nobody could not read (exact_rules): no rule reaches it
                try:
                    fd = os.open(probe, os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC)
                except OSError:
                    continue
                os.close(fd)
                fail(f"self-check: {probe} is readable, which nobody's could not be")
            sock.send(b"K")
        return run

    # -------------------------------------------------------------------------------- the verifier's side
    def start(self) -> None:
        """Before Popen: the channel the child hands its listener over, and the thread that answers the filter."""
        stray = marked_pids(self.base, self.root)
        if stray:                                            # is_marked's assumption, checked before the program exists
            raise SandboxUnavailable(errno.EPERM, f"landlock fallback: processes {stray[:8]} below the verifier already "
                                     "carry a seccomp filter of their own; the program's mark would take them in")
        self._sock_parent, self._sock_child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self._subreaper = become_subreaper()                 # the program's orphans stay below the verifier
        self._dumpable = self.libc.prctl(3, 0, 0, 0, 0)     # PR_GET_DUMPABLE
        self.libc.prctl(4, 0, 0, 0, 0)                       # PR_SET_DUMPABLE 0 while the program runs
        self._thread = threading.Thread(target=self._serve, name="landlock-fallback", daemon=True)
        self._thread.start()

    def spawned(self, timeout: float = 30.0) -> None:
        """After Popen returned: the child is the program now; its listener and self-check must have arrived."""
        self._sock_child.close()
        if not self._ready.wait(timeout) or self.error:
            raise SandboxUnavailable(errno.EPERM, f"landlock fallback: {self.error or 'no listener from the child'}")
        if self._ruleset is not None:
            os.close(self._ruleset)
            self._ruleset = None

    def spawn_failed(self, exc: BaseException) -> SandboxUnavailable:
        """Popen raised (the preexec refused): the reason the child sent, as the verifier's error."""
        self._ready.wait(2.0)
        why = self.error or f"{type(exc).__name__}: {exc}"
        self.close()
        return SandboxUnavailable(errno.EPERM, f"landlock fallback: the program was not started: {why}")

    def _read_msg(self, deadline: float):
        """The child's next message (one datagram: b"L" with the listener fd, b"K" self-check passed, b"E<why>")."""
        while time.monotonic() < deadline and not self._stop.is_set():
            r, _, _ = select.select([self._sock_parent], [], [], 0.2)
            if not r:
                continue
            msg, fds, _flags, _addr = socket.recv_fds(self._sock_parent, 1024, 4)
            return (msg or None), list(fds)
        return None, []

    def _serve(self) -> None:
        try:
            msg, fds = self._read_msg(time.monotonic() + 120)
            if not msg or msg[:1] != b"L" or not fds:
                if msg and msg[:1] == b"E":
                    self.error = msg[1:].decode(errors="replace")
                else:
                    self.error = "the child sent no seccomp listener"
                for fd in fds or []:
                    os.close(fd)
                self._ready.set()
                return
            self._listener = fds[0]
            for fd in fds[1:]:
                os.close(fd)
            checked = threading.Thread(target=self._await_check, daemon=True)
            checked.start()
            self._loop()
        except Exception as exc:  # noqa: BLE001 -- the filter then answers ENOSYS: nothing gets through
            self.error = self.error or f"supervisor: {type(exc).__name__}: {exc}"
            self._ready.set()

    def _await_check(self) -> None:
        try:
            msg, _ = self._read_msg(time.monotonic() + 120)
            if msg and msg[:1] == b"K":
                pass
            elif msg and msg[:1] == b"E":
                self.error = msg[1:].decode(errors="replace")
            else:
                self.error = "the child's self-check did not finish"
        except Exception as exc:  # noqa: BLE001
            self.error = f"self-check: {type(exc).__name__}: {exc}"
        self._ready.set()

    def _loop(self) -> None:
        poller = select.poll()
        poller.register(self._listener, select.POLLIN)
        while not self._stop.is_set():
            ev = poller.poll(200)
            if not ev:
                continue
            if ev[0][1] & (select.POLLHUP | select.POLLERR | select.POLLNVAL) and not ev[0][1] & select.POLLIN:
                return                                       # every process of the program has ended
            buf = bytearray(_NOTIF.size)
            try:
                fcntl.ioctl(self._listener, _NOTIF_RECV, buf, True)
            except OSError:
                continue                                     # the caller died in between (ENOENT) or EINTR
            nid, pid, _f, nr, _arch, _ip, *args = _NOTIF.unpack(bytes(buf))
            try:
                val, err, flags = self._decide(nr, args, pid)
            except Exception:  # noqa: BLE001 -- a decision that fails is a refusal
                val, err, flags = 0, -errno.EPERM, 0
            if flags:
                self.allowed += 1
            elif err:
                self.refused += 1
            try:
                fcntl.ioctl(self._listener, _NOTIF_SEND, bytearray(_RESP.pack(nid, val, err, flags)), True)
            except OSError:
                continue

    def _target(self, pid: int):
        """(continue, errno) for one target pid: positive = a task, negative = a process group."""
        if pid > 0:
            if _status(pid) is None:
                return False, errno.ESRCH
            return (True, 0) if is_marked(pid, self.base, self.root) else (False, errno.EPERM)
        members = _group_members(-pid)
        if not members:
            return False, errno.ESRCH
        return (True, 0) if all(is_marked(m, self.base, self.root) for m in members) else (False, errno.EPERM)

    def _decide(self, nr: int, args: list, caller: int):
        """(val, error, flags) of the reply: flags CONTINUE runs the call as made; error refuses it."""
        def s32(v):
            v &= 0xFFFFFFFF
            return v - (1 << 32) if v >= 1 << 31 else v

        a = self.arch
        if self.nproc is not None and nr in a["spawn"]:  # a new task: within the program's own limit, as for nobody
            if self.program_tasks() >= self.nproc:
                self.nproc_refused += 1
                return 0, -errno.EAGAIN, 0
            return 0, 0, _FLAG_CONTINUE
        name = next((k for k, v in a["pid"].items() if v == nr), None)
        ok, err = False, errno.EPERM
        if name == "kill":
            pid, sig = s32(args[0]), s32(args[1])
            if pid == 0:
                ok, err = True, 0                       # its own process group (its own session: setsid)
            elif pid == -1:                              # all it may signal: exactly its own processes
                me = (_status(caller) or {}).get("Tgid")
                hit = [p for p in marked_pids(self.base, self.root) if str(p) != me]
                done = sum(_signal_marked(p, sig, self.base, self.root) for p in hit)
                return 0, (0 if done else -errno.ESRCH), 0
            else:
                ok, err = self._target(pid)
        elif name in ("tkill", "tgkill", "rt_sigqueueinfo", "rt_tgsigqueueinfo", "pidfd_open"):
            pid = s32(args[0])
            if pid <= 0:
                ok, err = False, errno.EINVAL
            else:
                ok, err = self._target(pid)
                if ok and name == "tgkill":
                    ok, err = self._target(s32(args[1]))
        elif name in ("prlimit64", "sched_setaffinity", "sched_setscheduler", "sched_setparam", "sched_setattr"):
            pid = s32(args[0])
            ok, err = (True, 0) if pid == 0 else ((False, errno.EINVAL) if pid < 0 else self._target(pid))
        elif nr in (a["who"]["setpriority"], a["who"]["ioprio_set"]):
            which, who = s32(args[0]), s32(args[1])
            proc, grp = ((_PRIO_PROCESS, _PRIO_PGRP) if nr == a["who"]["setpriority"]
                         else (_IOPRIO_WHO_PROCESS, _IOPRIO_WHO_PGRP))
            if who == 0 and which in (proc, grp):
                ok, err = True, 0                       # itself or its own group
            elif which == proc and who > 0:
                ok, err = self._target(who)
            elif which == grp and who > 0:
                ok, err = self._target(-who)
            else:
                ok, err = False, errno.EPERM            # by user: the verifier shares the uid
        elif nr == a["fcntl"]:                           # F_SETOWN (the filter sends no other fcntl here)
            owner = s32(args[2])
            ok, err = (True, 0) if owner == 0 else self._target(owner)
        if ok:
            return 0, 0, _FLAG_CONTINUE
        return 0, -err, 0

    # -------------------------------------------------------------------------------- the end
    def end_processes(self, rounds: int = 50, min_s: float = 2.0, keep=()) -> bool:
        """End every process the program started (none can have left the verifier's tree): True when none is left."""
        return end_marked(self.base, self.root, rounds, min_s, keep)

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=2)
        for s in (self._sock_parent, self._sock_child):
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass
        if self._listener is not None:
            try:
                os.close(self._listener)
            except OSError:
                pass
            self._listener = None
        if self._ruleset is not None:
            os.close(self._ruleset)
            self._ruleset = None
        if self._dumpable is not None and self._dumpable >= 0:
            self.libc.prctl(4, self._dumpable, 0, 0, 0)
            self._dumpable = None
        if self._subreaper is not None:
            self.libc.prctl(36, self._subreaper, 0, 0, 0)
            self._subreaper = None

    def describe(self) -> dict:
        """What ran, for the verifier's record."""
        out = {"mode": FALLBACK, "landlock_abi": self.abi, "landlock_scoped": bool(self.scoped),
               "seccomp_notify": True, "refused": self.refused, "allowed": self.allowed,
               "nproc": self.nproc, "nproc_refused": self.nproc_refused, "shared": list(getattr(self, "shared", []))}
        walk = getattr(self, "walk", None)
        if walk:
            out.update(read_rules=len(walk["rules"]), read_withheld=len(walk["hidden"]) + len(walk["unlisted"]),
                       read_entries=walk["entries"], read_walk_s=walk["seconds"])
        return out
