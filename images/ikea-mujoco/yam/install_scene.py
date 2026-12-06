#!/usr/bin/env python3
"""Pin and install the IKEA scenes of the ikea-mujoco-yam image (images/ikea-mujoco/yam/, README.md there).

usage:
  python3 images/ikea-mujoco/yam/install_scene.py pin <generated scene dir> [--task ikea365]
      (repository side, after make_scene.py) copies the scene's code files (scene.xml, scene.py, task.json, layout.json,
      the scene's own modules) into images/ikea-mujoco/yam/scenes/<task>/ and writes the sha256 of every file of the
      generated scene, meshes included, into images/ikea-mujoco/yam/assets.json ("tasks").
  python install_scene.py install <context dir> [--root /opt/ikea/scenes] [--pins-out /opt/ikea/assets.json]
      (in the image build, both Dockerfiles here) replaces /opt/ikea/scenes/<task>/ of the base image with the pinned
      scene: the code from <context>/scenes/<task>/, the part meshes (assets/parts/) kept from the base image, the YAM
      meshes (assets/yam/) from <context>/scenes/<task>/assets/yam/ when staged there (not in git), else downloaded
      from the MuJoCo Menagerie commit of assets.json "upstream". Every file is checked against its pin, and the scene
      must have exactly the pinned files. Then the task's entry of the image's /opt/ikea/assets.json is replaced by
      these pins.
Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import shutil
import sys
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
TOP = ("scene.py", "scene.xml", "task.json", "layout.json", "sw_cutover.json")   # as images/ikea-mujoco/stage_context.py


def sha(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def digest(files: dict) -> str:
    """rcb_ikea.digest: the scene digest every runtime binding names."""
    return hashlib.sha256("".join(f"{k} {files[k]}\n" for k in sorted(files)).encode()).hexdigest()


def code_files(scene: pathlib.Path) -> list[pathlib.Path]:
    out = [scene / n for n in TOP if (scene / n).is_file()]
    return out + sorted(p for p in scene.glob("*.py") if not p.name.startswith("_") and p.name not in TOP)


def all_files(scene: pathlib.Path) -> dict:
    """relative path -> sha256 of every file under the scene, caches excluded (rcb_ikea.scene_files)."""
    return {p.relative_to(scene).as_posix(): sha(p) for p in sorted(scene.rglob("*"))
            if p.is_file() and "__pycache__" not in p.parts}


def cmd_pin(a) -> int:
    src, pins_path = a.scene.resolve(), HERE / "assets.json"
    pins = json.loads(pins_path.read_text())
    files = all_files(src)
    up = pins["upstream"]
    for rel, h in files.items():   # the robot meshes must be the upstream's (fetched in the build), the parts the base's
        if rel.startswith("assets/") and not rel.startswith("assets/parts/") and not any(rel.startswith(p) for p in up):
            raise SystemExit(f"{rel}: an asset that is neither a part mesh nor under an upstream prefix of assets.json")
    dst = HERE / "scenes" / a.task
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    for p in code_files(src):
        shutil.copyfile(p, dst / p.name)
    pins["tasks"][a.task] = {"digest": digest(files), "files": files}
    pins_path.write_text(json.dumps(pins, indent=1, sort_keys=True) + "\n")
    print(f"pinned {a.task}: {len(files)} files, digest {digest(files)[:12]}; code files -> {dst.relative_to(HERE.parents[2])}")
    return 0


def fetch(rel: str, up: dict) -> bytes:
    for pre, u in up.items():
        if rel.startswith(pre):
            name = rel[len(pre):]
            if not re.fullmatch(r"[0-9a-f]{40}", u["commit"]):
                raise SystemExit(f"assets.json upstream {pre}: commit {u['commit']!r} is not a full commit id")
            path = u["LICENSE"] if name == "LICENSE" else u["path"] + name
            return urllib.request.urlopen(f"https://raw.githubusercontent.com/{u['repo']}/{u['commit']}/{path}", timeout=60).read()
    raise SystemExit(f"{rel}: no source (not in the context, not in the base image, no upstream prefix)")


def cmd_install(a) -> int:
    ctx, root = a.context.resolve(), a.root
    pins = json.loads((ctx / "assets.json").read_text())
    for task, rec in sorted(pins["tasks"].items()):
        want, old, code = rec["files"], root / task, ctx / "scenes" / task
        if not old.is_dir():
            raise SystemExit(f"{old}: the base image has no scene {task}")
        new = root / f".{task}.new"
        if new.exists():
            shutil.rmtree(new)
        n_ctx = n_base = n_up = 0
        for rel, h in sorted(want.items()):
            for src in (code / rel, old / rel):       # the context (code, staged meshes), then the base image (parts)
                if src.is_file() and sha(src) == h:
                    data = src.read_bytes()
                    if src.is_relative_to(code):
                        n_ctx += 1
                    else:
                        n_base += 1
                    break
            else:
                if not rel.startswith("assets/"):
                    raise SystemExit(f"{task}/{rel}: not in the context with its pinned sha256")
                data = fetch(rel, pins["upstream"])
                n_up += 1
            if hashlib.sha256(data).hexdigest() != h:
                raise SystemExit(f"{task}/{rel}: sha256 differs from assets.json")
            (new / rel).parent.mkdir(parents=True, exist_ok=True)
            (new / rel).write_bytes(data)
        got = all_files(new)
        if got != want or digest(got) != rec["digest"]:
            raise SystemExit(f"{task}: the installed files differ from assets.json")
        shutil.rmtree(old)
        new.rename(old)
        print(f"{task}: {len(got)} files ({n_ctx} from the context, {n_base} kept from the base image, {n_up} downloaded), "
              f"digest {rec['digest'][:12]}")
        if a.pins_out:
            image_pins = json.loads(a.pins_out.read_text())
            image_pins["tasks"][task] = rec
            image_pins["note"] = (image_pins.get("note", "").split(" | ")[0] + " | replaced in efe:ikea-mujoco-yam: "
                                  + ", ".join(sorted(pins["tasks"])) + " (two I2RT YAM arms, images/ikea-mujoco/yam)")
            a.pins_out.write_text(json.dumps(image_pins, indent=1, sort_keys=True) + "\n")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pin")
    p.add_argument("scene", type=pathlib.Path)
    p.add_argument("--task", default="ikea365")
    i = sub.add_parser("install")
    i.add_argument("context", type=pathlib.Path)
    i.add_argument("--root", type=pathlib.Path, default=pathlib.Path("/opt/ikea/scenes"))
    i.add_argument("--pins-out", type=pathlib.Path, default=None)
    a = ap.parse_args()
    return cmd_pin(a) if a.cmd == "pin" else cmd_install(a)


if __name__ == "__main__":
    sys.exit(main())
