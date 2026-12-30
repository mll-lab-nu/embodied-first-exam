"""python <this folder> up | attach | drop | broker   (README.md; each has --help)

    up      start the broker of a state directory unless one answers there; prints `up` or `started <pid>`
    attach  rewrite a copy of a task: its `sim` service becomes a proxy to a session in a shared container
    drop    the trial is over: end its session and remove its files
    broker  the broker itself, in the foreground"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from pathlib import Path


def _state(p: argparse.ArgumentParser) -> None:
    p.add_argument("--state", default=os.environ.get("SIMSHARE_STATE"), required=not os.environ.get("SIMSHARE_STATE"),
                   help="the broker's directory on this host (SIMSHARE_STATE)")


def main(argv: list[str]) -> int:
    pkg = __package__
    if not pkg:                                             # run as `python <folder>`, whatever the folder is called
        here = Path(__file__).resolve().parent
        sys.path[0] = str(here.parent)
        pkg = here.name
        importlib.import_module(pkg)
    if argv[:1] == ["broker"]:
        importlib.import_module(f"{pkg}.broker").main(argv[1:])
        return 0
    at = importlib.import_module(f"{pkg}.attach")
    ap = argparse.ArgumentParser(prog="simshare", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="op", required=True)
    p = sp.add_parser("up")
    _state(p)
    p.add_argument("--engine", default="podman", help="podman | docker")
    p.add_argument("--gpu", default="", help="the card of the simulators that need one")
    p.add_argument("--cpus", default="", help="CPUs of one shared container")
    p.add_argument("--lease-s", default="", help="how long a lease lasts, used or not (default: 2 h unused, 24 h in all)")
    p = sp.add_parser("attach")
    p.add_argument("copy", help="a copy of the task directory: it is changed")
    _state(p)
    p.add_argument("--trial-id", required=True)
    p.add_argument("--pool", action="store_true", help="the copy is run several times: every run gets a session of its own")
    p.add_argument("--reuse", default=os.environ.get("SIMSHARE_REUSE", ""), choices=["", "0", *at.LEVELS],
                   help="start sessions from a simulator process that stays open (SIMSHARE_REUSE)")
    p = sp.add_parser("drop")
    _state(p)
    p.add_argument("--trial-id", required=True)
    a = ap.parse_args(argv)
    state = Path(a.state).resolve()
    try:
        if a.op == "up":
            pid = at.up(state, a.engine, gpu=a.gpu, cpus=a.cpus, lease_s=a.lease_s)
            print(f"started {pid}" if pid else "up")
        elif a.op == "attach":
            print(json.dumps(at.attach(Path(a.copy), state, a.trial_id, pool=a.pool, reuse=a.reuse), indent=1))
        else:
            at.drop(state, a.trial_id)
    except (at.CannotShare, RuntimeError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
