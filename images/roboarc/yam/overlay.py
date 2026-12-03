#!/usr/bin/env python3
"""The YAM overlay of RoboARC's simulator source (images/roboarc/yam/topogym/): apply it to an installed tree and keep
the tree's identity honest. Standard library only.

usage:
  python overlay.py apply <overlay dir> <root>     in the image build: <root> = /opt/topogym. Checks that <root> is the
                                                   base OVERLAY.json names (every file, and the files the overlay
                                                   replaces), copies <overlay dir>/topogym/ over <root>/topogym/, writes
                                                   <root>/SOURCE.json and checks it against OVERLAY.json "result"
  python overlay.py pin <overlay dir> <base root>  maintainers: write <overlay dir>/OVERLAY.json from a copy of the base
                                                   image's /opt/topogym (the tree is not changed)
  python overlay.py show <overlay dir>             print OVERLAY.json's summary

The source identity is the one topogym/simulator/frozen_binding.py installed_runtime() computes and every runtime
binding names: sha256 over the sorted {"topogym/<path>": <sha256 of the file>} map of the tree, __pycache__ left out.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path


def file_sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def tree(root: Path) -> dict[str, str]:
    out = {}
    for p in sorted((root / "topogym").rglob("*")):
        if "__pycache__" in p.parts:
            continue
        if p.is_symlink():
            raise SystemExit(f"symlink in the source tree: {p}")
        if p.is_file():
            out["topogym/" + p.relative_to(root / "topogym").as_posix()] = file_sha(p)
    return out


def identity(files: dict[str, str]) -> dict:
    return {"sha256": hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(), "files": len(files)}


def overlay_files(ov: Path) -> dict[str, str]:
    files = tree(ov)
    if not files:
        raise SystemExit(f"no overlay files under {ov / 'topogym'}")
    return files


def plan(ov: Path, base: dict[str, str]) -> dict:
    new = overlay_files(ov)
    return {"base": identity(base), "result": identity({**base, **new}),
            "added": sorted(k for k in new if k not in base),
            "changed": {k: base[k] for k in sorted(new) if k in base and base[k] != new[k]},
            "overlay": new}


def pin(ov: Path, base_root: Path) -> int:
    base = tree(base_root)
    recorded = json.loads((base_root / "SOURCE.json").read_text())
    if identity(base) != recorded:
        raise SystemExit(f"{base_root} does not match its own SOURCE.json")
    p = plan(ov, base)
    same = sorted(k for k, v in p["overlay"].items() if base.get(k) == v)
    if same:
        raise SystemExit(f"overlay files identical to the base (remove them): {same}")
    (ov / "OVERLAY.json").write_text(json.dumps(p, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: p[k] for k in ("base", "result", "added")} | {"changed": sorted(p["changed"])}, indent=1))
    return 0


def apply(ov: Path, root: Path) -> int:
    want = json.loads((ov / "OVERLAY.json").read_text())
    base = tree(root)
    recorded = json.loads((root / "SOURCE.json").read_text())
    if identity(base) != recorded or recorded != want["base"]:
        raise SystemExit(f"{root} is not the base this overlay was made for: {recorded} (tree {identity(base)}), "
                         f"expected {want['base']}")
    new = overlay_files(ov)
    if new != want["overlay"]:
        raise SystemExit("the overlay files differ from OVERLAY.json (run `overlay.py pin`)")
    for rel, sha in want["changed"].items():
        if base.get(rel) != sha:
            raise SystemExit(f"{rel}: the base file is not the one the overlay replaces")
    for rel in new:
        src, dst = ov / rel, root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        for pyc in (dst.parent / "__pycache__").glob(dst.stem + ".*.pyc"):   # never a stale compiled copy of a replaced file
            pyc.unlink()
    got = identity(tree(root))
    if got != want["result"]:
        raise SystemExit(f"the overlaid tree is {got}, expected {want['result']}")
    (root / "SOURCE.json").write_text(json.dumps(got, indent=1))
    print(f"ok overlay: {want['base']['sha256'][:12]} ({want['base']['files']} files) -> {got['sha256'][:12]} "
          f"({got['files']} files): {len(want['added'])} added, {len(want['changed'])} changed")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 3 and argv[0] == "apply":
        return apply(Path(argv[1]), Path(argv[2]))
    if len(argv) == 3 and argv[0] == "pin":
        return pin(Path(argv[1]), Path(argv[2]))
    if len(argv) == 2 and argv[0] == "show":
        w = json.loads((Path(argv[1]) / "OVERLAY.json").read_text())
        print(json.dumps({k: w[k] for k in ("base", "result", "added")} | {"changed": sorted(w["changed"])}, indent=1))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
