"""eai-standard/3.0 client of the practice simulator (a `-realtime-sim` task; installed at /opt/tools/practice_client.py,
on PYTHONPATH). docs/protocol/eai-standard.md "Practice service".

    from practice_client import Robot, EpisodeOver
    p = Robot()            # the practice copy (http://localhost:8001 or PRACTICE_URL), waits until it is ready

The practice copy is a perturbed copy of the task's scene on the standard mode's service: time passes only inside
submit() and hold(), which answer when their rows have run (with the video); between calls the world is frozen;
reset() starts a new practice episode as often as you like. It is never graded, and it closes when the live
episode's clock first starts: every call then raises EpisodeOver ("practice_closed").

The calls and the Result are the standard client's (/opt/tools/practice/rcb_client.py; `help(practice_client.Robot)`).
This module connects only to the practice copy, never to the live robot.
"""
from __future__ import annotations

import importlib.util
import os
import sys
import time

PRACTICE_URL = os.environ.get("PRACTICE_URL") or "http://localhost:8001"
_HERE = os.path.dirname(os.path.abspath(__file__))
_PATH = os.path.join(_HERE, "practice", "rcb_client.py")    # the standard (sidecar) client, unchanged
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)                               # its rcb1.py
_spec = importlib.util.spec_from_file_location("practice_rcb_client", _PATH)
_client = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_client)

EpisodeOver = _client.EpisodeOver
Result = getattr(_client, "Result", None)


class Robot(_client.Robot):
    """The standard client's Robot, on the practice copy only (no fallback to the live service's address)."""

    def __init__(self, base: str | None = None, timeout: float = 600.0):
        import requests
        base = (base or PRACTICE_URL).rstrip("/")
        t0, last = time.time(), None
        while time.time() - t0 < timeout:
            try:
                r = requests.get(base + "/spec", timeout=(5, 60))
                if r.status_code == 503:
                    last = "warming up"
                elif r.status_code == 409:
                    raise EpisodeOver(_client._over(r))
                else:
                    r.raise_for_status()
                    self.base, self._spec = base, r.json()
                    return
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
                last = e
            time.sleep(2)
        raise RuntimeError(f"practice simulator unavailable: {last}")
