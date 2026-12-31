"""Images and files on this machine: finds or builds an environment's image, and lays a task's own files out as a layer."""
from __future__ import annotations

import glob
import hashlib
import json
import os
import shutil
import subprocess
import threading
from collections import defaultdict
from pathlib import Path
from typing import Callable

from .task import Environment, SimSpec, Unsupported, ignored, is_ignored


def run(cmd: list[str], **kw) -> str:
    p = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kw)
    if p.returncode:
        raise RuntimeError(f"{' '.join(map(str, cmd))[:300]}: exit {p.returncode}: {(p.stderr or p.stdout).strip()[-600:]}")
    return p.stdout


def publish(tmp: Path, out: Path) -> None:
    """tmp becomes out; when another process or thread made the same content first, its copy stays."""
    try:
        tmp.rename(out)
    except OSError:
        if not out.is_dir():
            raise
        shutil.rmtree(tmp, ignore_errors=True)


def copy_file(src: Path, dst: Path, mode: int | None = None) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    shutil.copy2(src, dst)
    if mode is not None:
        dst.chmod(mode)


class Store:
    """state/images.json, state/files/<image>/ (the files of a files-only image), state/layers/<hash>/ (a task's files)."""

    def __init__(self, state: Path, engine: str, images: dict[str, str] | None = None, files: Callable[[str, Path], bool] | None = None):
        """files(image, out): may write the content of a files-only image to `out` without pulling it; False: it can't."""
        self.state, self.engine, self.alias, self.files = state, engine, images or {}, files
        self.locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
        for d in ("files", "layers"):
            (state / d).mkdir(parents=True, exist_ok=True)

    def have(self, image: str) -> bool:
        return subprocess.run([self.engine, "image", "inspect", image], capture_output=True).returncode == 0

    def image(self, e: Environment, prebuilt: str = "") -> str:
        """The image of this environment, pulled or built once. prebuilt: an image that was made from its recipe; used when it is here or can be pulled."""
        with self.locks["image " + e.key]:
            if e.key in self.alias:              # the caller knows the prebuilt image of this recipe
                return self.alias[e.key]
            base = self.alias.get(e.base, e.base)
            if not e.recipe:
                if not self.have(base):
                    run([self.engine, "pull", base])
                return base
            tag = f"localhost/simshare-env:{e.key}"
            if not self.have(tag):
                ready = self.alias.get(prebuilt, prebuilt)
                if ready and (self.have(ready) or subprocess.run([self.engine, "pull", ready], capture_output=True).returncode == 0):
                    return ready
                recipe = self.state / f"Dockerfile.{e.key}.{os.getpid()}-{threading.get_ident()}"
                recipe.write_text(e.recipe)
                run([self.engine, "build", "-t", tag, "-f", recipe, e.context])
            return tag

    def command(self, image: str) -> list[str]:
        c = json.loads(run([self.engine, "image", "inspect", image]))[0]["Config"]
        return (c.get("Entrypoint") or []) + (c.get("Cmd") or [])

    def files_of(self, image: str) -> Path:
        """The content of a files-only image: from the caller's hook if it has it, else from the image."""
        name = self.alias.get(image, image)
        if os.path.isdir(name):
            return Path(name)
        with self.locks["files " + image]:
            out = self.state / "files" / hashlib.sha256(image.encode()).hexdigest()[:16]
            if out.is_dir():
                return out
            tmp = out.with_suffix(f".{os.getpid()}-{threading.get_ident()}")
            shutil.rmtree(tmp, ignore_errors=True)
            if not (self.files and self.files(image, tmp)):
                shutil.rmtree(tmp, ignore_errors=True)
                tmp.mkdir()
                if not self.have(name):
                    run([self.engine, "pull", name])
                c = run([self.engine, "create", name, "true"]).strip()
                try:
                    with subprocess.Popen([self.engine, "export", c], stdout=subprocess.PIPE) as export:
                        try:
                            run(["tar", "-x", "-C", tmp], stdin=export.stdout)
                        finally:
                            export.stdout.close()
                        if export.wait():
                            raise RuntimeError(f"export of {name} failed: exit {export.returncode}")
                except Exception:
                    shutil.rmtree(tmp, ignore_errors=True)
                    raise
                finally:
                    run([self.engine, "rm", "-f", c])
            publish(tmp, out)
            return out

    def layer(self, spec: SimSpec) -> Path | None:
        """The task's own files as they lie in its image: one read-only directory, made once per content."""
        todo: list[tuple[Path, str, int | None]] = []
        sim = Path(spec.environment.context or spec.path / "environment/sim")
        for c in spec.copies:
            top = self.files_of(c.image) if c.image else sim
            rules = [] if c.image else ignored(sim)
            for s in c.sources:
                src = os.path.normpath(os.path.join(top, s.lstrip("/")))
                hits = sorted(glob.glob(src)) if any(ch in s for ch in "*?[") else [src]
                if not hits or not all(os.path.exists(h) for h in hits):
                    raise Unsupported(f"{s} is not in {c.image or sim}")
                for h in hits:
                    if os.path.isdir(h):
                        for d, _, names in os.walk(h):
                            for n in names:
                                p = Path(d) / n
                                rel = str(p.relative_to(h))
                                if c.image or not is_ignored(str(p.relative_to(top)), rules):
                                    todo.append((p, c.dest.rstrip("/") + "/" + rel, c.mode))
                    else:
                        todo.append((Path(h), c.dest + os.path.basename(h) if c.dest.endswith("/") else c.dest, c.mode))
        if not todo:
            return None
        files = {dst: (src, mode) for src, dst, mode in todo}               # a later COPY wins
        s = hashlib.sha256()
        for dst, (src, mode) in sorted(files.items()):
            s.update(f"{dst}\0{mode or src.stat().st_mode & 0o777:o}\0".encode() + hashlib.sha256(src.read_bytes()).digest())
        out = self.state / "layers" / s.hexdigest()[:24]
        with self.locks["layer " + out.name]:
            if not out.is_dir():
                tmp = out.with_suffix(f".{os.getpid()}-{threading.get_ident()}")
                shutil.rmtree(tmp, ignore_errors=True)
                for dst, (src, mode) in files.items():
                    copy_file(src, tmp / dst.lstrip("/"), mode)
                publish(tmp, out)
        return out
