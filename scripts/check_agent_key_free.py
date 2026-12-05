#!/usr/bin/env python3
"""The runner's check of docs/protocol/invariants.md H.1 on a live trial: the BEHAVIOR Data Bundle key reaches nothing
the agent can read. Given the trial's `main` container (running) and the key's host path, it looks for the key's content,
in every form it could take, in:
  files     everything main sees: its root file system and every volume (streamed out of the container with tar, /proc,
            /sys and /dev left out), and each bind mount, read on the host at its source;
  env       main's configured environment and /proc/<pid>/environ + cmdline of every process in it;
  memory    the private writable memory of every process in main (/proc/<pid>/mem, read by a short script that
            `docker exec --privileged` runs in main);
  image     every layer of main's image (`docker save`), once per image id;
and it checks that `cat /data/omnigibson.key` (and /bdata/...) fails in main's shell.

The key is read from its host path into this process's memory only: never printed, logged, written or passed on a
command line. Findings name the place (a path, a layer, a pid), never the content.

    python3 scripts/check_agent_key_free.py --container <main> --key <behavior_data>/omnigibson.key [--no-image] [--no-memory]
Exit 0 and `ok: true` in the JSON summary only for a complete check that found nothing: a part skipped (--no-image,
--no-memory: `skipped`), a file it could not read (`unreadable`, tar's `files_errors`), or a process it could not read
(`memory_errors`: not opened, a read error, the reader failing, a large process read as nothing) is not ok. A process
that exits during the scan and a file that changes or vanishes while tar reads it are races, counted, not failures.
Standard library + the docker CLI."""
from __future__ import annotations

import argparse
import base64
import json
import os
import subprocess
import sys
import re
import tarfile
import threading
import time

CHUNK = 8 << 20
KEY_PATHS = ("/data/omnigibson.key", "/bdata/omnigibson.key")
MEMSCRIPT = r'''
import errno, os, sys
out = sys.stdout.buffer
me = os.getpid()
GONE = (errno.ENOENT, errno.ESRCH)
def note(kind, pid, what):   # to stderr: the findings about the scan itself, apart from the memory on stdout
    sys.stderr.write(f"@@{kind} {pid} {what}\n"); sys.stderr.flush()
for pid in [p for p in os.listdir("/proc") if p.isdigit() and int(p) != me]:
    try:
        maps = open(f"/proc/{pid}/maps").read().splitlines()
        mem = open(f"/proc/{pid}/mem", "rb", 0)
        rss = 0
        for ln in open(f"/proc/{pid}/status"):
            if ln.startswith("VmRSS:"):
                rss = int(ln.split()[1]) * 1024
    except OSError as e:
        note("GONE" if e.errno in GONE else "ERR", pid, f"open {e.errno}")
        continue
    got = 0
    for ln in maps:
        f = ln.split()
        if len(f) < 2 or not f[1].startswith("rw") or f[1][3] != "p":
            continue
        name = f[5] if len(f) > 5 else ""
        if name.startswith("/dev/") or name.startswith("[v"):
            continue
        a, b = (int(x, 16) for x in f[0].split("-"))
        pos = a
        while pos < b:
            n = min(8 << 20, b - pos)
            try:
                mem.seek(pos); data = mem.read(n)
            except (OSError, ValueError, OverflowError) as e:
                if not os.path.exists(f"/proc/{pid}"):
                    note("GONE", pid, "exited")
                else:
                    note("ERR", pid, f"read {pos:x} {getattr(e, 'errno', None) or type(e).__name__}")
                break
            if not data:
                note("ERR", pid, f"short read at {pos:x}")
                break
            out.write(f"\n@@{pid} {pos:x} {len(data)}\n".encode()); out.write(data)
            got += len(data); pos += len(data)
    note("PID", pid, f"{got} {rss}")
'''
TAR_RACES = ("file changed as we read it", "File removed before we read it", "socket ignored", "Cannot stat: No such file or directory",
             "Removing leading")
RSS_FLOOR = 64 << 20   # a process this large whose private writable memory reads as nothing was not checked


def forms(key: bytes) -> list[bytes]:
    """The key as its file holds it and as it could be re-encoded: urlsafe / standard base64 with and without padding,
    the raw 32 bytes, their hex. Only forms of at least 16 bytes (no false hits)."""
    k = key.strip()
    raw = base64.urlsafe_b64decode(k)
    std = base64.b64encode(raw)
    out = {k, k.rstrip(b"="), std, std.rstrip(b"="), raw, raw.hex().encode(), raw.hex().upper().encode()}
    return sorted((f for f in out if len(f) >= 16), key=len)


class Scanner:
    """Finds any of the forms in a stream of chunks (forms may straddle chunk boundaries)."""

    def __init__(self, pats: list[bytes]):
        self.pats = pats
        self.keep = max(len(p) for p in pats) - 1

    def stream(self, read) -> bool:
        tail = b""
        while True:
            b = read(CHUNK)
            if not b:
                return False
            buf = tail + b
            if any(p in buf for p in self.pats):
                return True
            tail = buf[-self.keep:]


def docker(*args, **kw):
    return subprocess.run(["docker", *args], capture_output=True, **kw)


def mounts(container: str) -> list[dict]:
    return json.loads(docker("inspect", "-f", "{{json .Mounts}}", container, check=True).stdout)


def scan_files(container: str, sc: Scanner, summary: dict) -> None:
    """main's file tree (root fs + volumes + tmpfs) through tar in main, bind mounts on the host at their sources."""
    ms = mounts(container)
    binds = [m for m in ms if m.get("Type") == "bind"]
    excl = ["./proc", "./sys", "./dev"] + ["." + m["Destination"] for m in binds]
    cmd = ["docker", "exec", container, "tar", "-C", "/", "-cf", "-"]
    cmd += [f"--exclude={e}" for e in excl] + ["."]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    err_lines: list[str] = []
    th = threading.Thread(target=lambda: err_lines.extend(p.stderr.read().decode(errors="replace").splitlines()), daemon=True)
    th.start()
    n = size = 0
    with tarfile.open(fileobj=p.stdout, mode="r|") as t:
        for m in t:
            if not m.isfile():
                if m.issym() and m.linkname.endswith("omnigibson.key"):
                    summary["key_named_links"].append("/" + m.name.lstrip("./"))
                continue
            n += 1; size += m.size
            if os.path.basename(m.name) == "omnigibson.key":
                summary["key_named_files"].append("/" + m.name.lstrip("./"))
            f = t.extractfile(m)
            if f is not None and sc.stream(f.read):
                summary["hits"]["files"].append("/" + m.name.lstrip("./"))
    p.wait()
    th.join(60)
    # a file that changed, vanished or is a socket while tar walked a live container is a race, not a file left unread;
    # anything else tar says (Cannot open, Read error, ...) is a file this scan did not check
    races = [ln for ln in err_lines if any(x in ln for x in TAR_RACES)]
    failed = [ln for ln in err_lines if ln not in races]
    summary["files_changed_during_scan"] = len(races)
    if failed or p.returncode not in (0, 1) or (p.returncode == 1 and not races):
        summary["files_errors"] = [f"tar exited {p.returncode}"] + failed[:20]
    for m in binds:
        src = m["Source"]
        for root, dirs, files in os.walk(src, onerror=lambda e, m=m: summary["unreadable"].append(f"{m['Destination']} (walk: {e})")):
            for fn in files:
                fp = os.path.join(root, fn)
                if fn == "omnigibson.key":
                    summary["key_named_files"].append(m["Destination"] + fp[len(src):])
                try:
                    if os.path.islink(fp) or not os.path.isfile(fp):
                        continue
                    with open(fp, "rb") as f:
                        n += 1; size += os.path.getsize(fp)
                        if sc.stream(f.read):
                            summary["hits"]["files"].append(m["Destination"] + fp[len(src):])
                except OSError:
                    summary["unreadable"].append(m["Destination"] + fp[len(src):])
    summary["files_scanned"] = n
    summary["bytes_scanned"] = size
    summary["binds"] = [f'{m["Destination"]} (ro={not m.get("RW", True)})' for m in binds]
    summary["volumes"] = [m["Destination"] for m in ms if m.get("Type") != "bind"]


def scan_env(container: str, sc: Scanner, summary: dict) -> None:
    env = json.loads(docker("inspect", "-f", "{{json .Config.Env}}", container, check=True).stdout) or []
    if sc.stream(_reader("\n".join(env).encode())):
        summary["hits"]["env"].append("docker inspect Config.Env")
    if any("omnigibson.key" in e for e in env):
        summary["hits"]["env"].append("Config.Env names omnigibson.key")
    out = docker("exec", container, "sh", "-c",
                 "for p in /proc/[0-9]*; do printf '\\n@@%s\\n' \"$p\"; cat \"$p/environ\" \"$p/cmdline\" 2>/dev/null; done").stdout
    procs = out.split(b"\n@@")[1:]
    summary["processes"] = len(procs)
    for blk in procs:
        pid, _, body = blk.partition(b"\n")
        if sc.stream(_reader(body)) or b"omnigibson.key" in body:
            summary["hits"]["env"].append(pid.decode(errors="replace") + " environ/cmdline")


def _reader(b: bytes):
    it = iter([b, b""])
    return lambda n: next(it, b"")


def scan_memory(container: str, sc: Scanner, summary: dict) -> None:
    """Every process's private writable memory, read in main by MEMSCRIPT. Fails (memory_errors) when a process could not
    be opened or read (other than one that exited during the scan), the reader exits non-zero, or a process with more
    than RSS_FLOOR resident memory reads as nothing."""
    errs = summary.setdefault("memory_errors", [])
    py = docker("exec", container, "sh", "-c", "command -v python3 || command -v python").stdout.decode().strip().splitlines()
    if not py:
        errs.append("no python in main: memory not read"); return
    # --privileged: CAP_SYS_PTRACE for this one reader (Yama's ptrace_scope 1 lets a process read only its descendants'
    # memory, and the agent's own processes are descendants of its shell)
    p = subprocess.Popen(["docker", "exec", "--privileged", "-i", container, py[0], "-c", MEMSCRIPT], stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE)
    err_lines: list[str] = []
    t = threading.Thread(target=lambda: err_lines.extend(p.stderr.read().decode(errors="replace").splitlines()), daemon=True)
    t.start()
    total, regions = 0, 0
    hit_pids: set[str] = set()
    pending = b""
    cur = "?"
    while True:
        b = p.stdout.read(CHUNK)
        if not b:
            break
        total += len(b)
        buf = pending + b
        for p_ in sc.pats:
            i = buf.find(p_)
            while i >= 0:
                h = buf.rfind(b"\n@@", 0, i)
                hit_pids.add(buf[h + 3:buf.find(b" ", h + 3)].decode(errors="replace") if h >= 0 else cur)
                i = buf.find(p_, i + 1)
        h = buf.rfind(b"\n@@")
        if h >= 0:
            cur = buf[h + 3:buf.find(b" ", h + 3)].decode(errors="replace")
            regions += buf.count(b"\n@@")
        pending = buf[-sc.keep:]
    p.wait()
    t.join(60)
    gone, pids, other = [], 0, []
    for ln in err_lines:
        m = re.match(r"^@@(ERR|GONE|PID) (\d+) (.*)$", ln)
        if not m:
            other.append(ln); continue
        kind, pid, what = m.groups()
        if kind == "ERR":
            errs.append(f"pid {pid}: {what}")
        elif kind == "GONE":
            gone.append(pid)
        else:
            pids += 1
            got, rss = (int(x) for x in what.split())
            if got == 0 and rss > RSS_FLOOR:
                errs.append(f"pid {pid}: {rss >> 20} MiB resident, 0 bytes read")
    if p.returncode != 0:
        errs.append(f"the memory reader exited {p.returncode}: {' | '.join(other)[-300:]}")
    if pids == 0 and summary.get("processes", 0) > 1:
        errs.append(f"the memory reader read no process: {' | '.join(other)[-300:]}")
    summary["memory_bytes_scanned"] = total
    summary["memory_regions"] = regions
    summary["memory_processes_read"] = pids
    summary["memory_processes_exited"] = len(gone)   # exited during the scan (short-lived: docker exec, the scan's own)
    summary["hits"]["memory"] = sorted(f"pid {x}" for x in hit_pids)


def scan_image(container: str, sc: Scanner, summary: dict) -> None:
    image = docker("inspect", "-f", "{{.Image}}", container, check=True).stdout.decode().strip()
    summary["image"] = image
    p = subprocess.Popen(["docker", "save", image], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    layers = files = 0
    with tarfile.open(fileobj=p.stdout, mode="r|") as outer:
        for m in outer:
            if not m.isfile():
                continue
            f = outer.extractfile(m)
            if m.name.endswith((".json", "oci-layout", "repositories")) or m.size < 512:
                if f is not None and sc.stream(f.read):
                    summary["hits"]["image"].append(m.name)
                continue
            layers += 1
            try:
                with tarfile.open(fileobj=f, mode="r|*") as inner:
                    for im in inner:
                        if os.path.basename(im.name) == "omnigibson.key":
                            if im.isfile():
                                summary["key_named_files"].append(f"image layer {m.name}: /{im.name}")
                            elif im.issym():   # a link (iSpatialGym's base stage: /data/omnigibson.key -> /bdata/...)
                                summary["key_named_links"].append(f"image layer {m.name}: /{im.name} -> {im.linkname}")
                        if not im.isfile():
                            continue
                        files += 1
                        g = inner.extractfile(im)
                        if g is not None and sc.stream(g.read):
                            summary["hits"]["image"].append(f"{m.name}: /{im.name}")
            except tarfile.ReadError:
                if f is not None and sc.stream(f.read):
                    summary["hits"]["image"].append(m.name)
    p.wait()
    if p.returncode != 0:
        summary["image_errors"] = [f"docker save exited {p.returncode}"]
    summary["image_layers"] = layers
    summary["image_files"] = files


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--container", required=True, help="the trial's main container (running)")
    ap.add_argument("--key", required=True, help="the host path of omnigibson.key (read, never printed)")
    ap.add_argument("--no-image", action="store_true")
    ap.add_argument("--no-memory", action="store_true")
    a = ap.parse_args()
    with open(a.key, "rb") as f:
        key = f.read()
    sc = Scanner(forms(key))
    del key
    t0 = time.time()
    s: dict = {"container": docker("inspect", "-f", "{{.Name}}", a.container, check=True).stdout.decode().strip().lstrip("/"),
               "hits": {"files": [], "env": [], "memory": [], "image": []}, "key_named_files": [], "key_named_links": [],
               "unreadable": []}
    cat = {}
    for kp in KEY_PATHS:
        r = docker("exec", a.container, "cat", kp)
        cat[kp] = "fails" if r.returncode != 0 else "READABLE"
    s["cat_key"] = cat
    scan_env(a.container, sc, s)
    scan_files(a.container, sc, s)
    s["skipped"] = []
    if a.no_memory:
        s["memory"] = "skipped"; s["skipped"].append("memory")
    else:
        scan_memory(a.container, sc, s)
    if a.no_image:
        s["image"] = "skipped"; s["skipped"].append("image")
    else:
        scan_image(a.container, sc, s)
    s["wall_s"] = round(time.time() - t0, 1)
    # ok only for a complete check: every part ran, and read everything it was meant to
    s["ok"] = (all(v == "fails" for v in cat.values()) and not any(s["hits"].values()) and not s["key_named_files"]
               and not s["unreadable"] and not s.get("files_errors") and not s.get("memory_errors") and not s.get("image_errors")
               and not s["skipped"])
    print(json.dumps(s, indent=1))
    return 0 if s["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
