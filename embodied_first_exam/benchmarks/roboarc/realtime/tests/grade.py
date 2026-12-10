"""RoboARC realtime / realtime-sim verifier: the shared sidecar grader (standard-files /sidecar/grade.py, copied to
/tests/rcb_grade.py) with RoboARC's review rule, as the standard RoboARC grader applies it (standard/grade.py).

A success whose live episode had review events (a deep task contact, rcb_topogym.CONTACT_RULE) is held for review,
not credited automatically: the adapter's live_verdict() leaves it uncredited (final.json success false) and records
final.json `task_review` ({"reason": "deep_task_contact", "review": ...}). reward.json then also has
held_for_review = 1, held_reason_code = 2 and, as the standard grader writes them, success_pending_review = 1,
review_events and review_max_depth_mm; /logs/verifier/review.json keeps the evidence with held_reason "task_review".
held_reason_code: 0 nothing held, 1 an adapter "infra" end after the agent's first command (final.json infra_suspect,
the shared grader's held_for_review), 2 task_review. Everything else is the shared grader's, unchanged.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rcb_grade as G  # noqa: E402

HELD_REASON = {"infra_suspect": 1, "task_review": 2}
_write = G.write


def final() -> dict:
    try:
        with open(os.path.join(G.DATA, "final.json")) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write(ok: bool, out: dict) -> None:
    d = final()
    out = {**out, "held_reason_code": 0, "success_pending_review": 0, "review_events": 0, "review_max_depth_mm": 0.0}
    if out.get("held_for_review"):
        out["held_reason_code"] = HELD_REASON["infra_suspect"]
    tr = d.get("task_review")
    infra = bool(out.get("infra_error"))
    if isinstance(tr, dict) and not infra and d.get("reason") != "error":
        review = tr.get("review") if isinstance(tr.get("review"), dict) else {}
        out.update(held_for_review=1, held_reason_code=HELD_REASON["task_review"], success_pending_review=1,
                   review_events=int(G.num(review.get("count"))), review_max_depth_mm=G.num(review.get("max_depth_mm")))
        try:
            with open(os.path.join(G.LOG, "review.json"), "w") as f:
                json.dump({"held_reason": "task_review", "pending": True, "task_review": tr,
                           "forcing": d.get("forcing")}, f, indent=1)
        except OSError as exc:
            print(f"review evidence copy failed: {exc}")
    _write(ok, out)


G.write = write

if __name__ == "__main__":
    G.main()
