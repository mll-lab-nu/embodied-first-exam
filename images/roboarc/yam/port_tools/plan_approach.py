"""plan_approach.py <family> <instance> <trace> <arm> <flip> <from row> <to row>: IK backwards from <from row> (a held row) to <to row> on one branch at the instance mount;
per 10 rows: reached, collisions (real finger opening, self-contacts), joints. Then home -> q(row) straight joint segments: hits for each candidate start row."""
import sys, os, json, numpy as np
os.environ.setdefault("RCB_SESSION_LOG", "")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rcb_topogym import Session
import yamkin as Y
fam, inst, trace, ya, flip, r1, r0 = sys.argv[1:8]; flip, r1, r0 = int(flip), int(r1), int(r0)
tr = np.load(trace, allow_pickle=True); sa = "arm"; s = Session(fam, instance=inst); s.reset(); K = Y.Kin(s)
P = tr[f"{sa}__tcp_pos"]; F = Y.FLIP if flip else np.eye(3); SHIFT = np.array([0., 0., -0.0062]); rng = np.random.default_rng(0)
W = lambda i: float(tr[f"{sa}__gripper_width"][i]) / 2.
# forward branch as retarget does (from r1-80), to get the branch at r1
prev = None
for i in range(r1 - 80, r1 + 1):
    Rs = Y.source_tool(tr, sa, i); q = K.ik(ya, P[i] + Rs @ SHIFT, Rs @ F, K.seeds(ya, P[i], prev, rng if prev is None else None), iters=80 if prev is None else 40)
    if q is not None: prev = q
qs = {r1: prev}
for i in range(r1 - 1, r0 - 1, -1):
    Rs = Y.source_tool(tr, sa, i); q = K.ik(ya, P[i] + Rs @ SHIFT, Rs @ F, [prev], iters=60)
    if q is None:
        print("row", i, "IK FAILED (stop)"); break
    prev = q; qs[i] = q
    if i % 10 == 0:
        cs = K.collisions({ya: q}, fingers={ya: W(i)})
        print("row", i, "q", q.round(2), "margin %.2f" % float(np.min(np.minimum(q - K.lo[ya], K.hi[ya] - q))), "hits", {f"{a.split(chr(47))[-1]} x {b.split(chr(47))[-1]}": round(d * 1e3, 1) for a, b, d in cs})
def seg(qa, qb, w, n=30): return sum(bool(K.collisions({ya: qa + (qb - qa) * u}, fingers={ya: w})) for u in np.linspace(0., 1., n))
for i in sorted(qs)[::20]:
    q1 = qs[i]; p1, R1 = K.fk(ya, q1); best = [("direct", seg(K.home[ya], q1, W(i)))]
    for back in (0.0, 0.05, 0.10, 0.15):
        for lift in (0.05, 0.10, 0.15, 0.20):
            qv = K.ik(ya, p1 - back * R1[:, 2] + np.array([0., 0., lift]), R1, [q1], iters=60)
            if qv is not None: best.append((f"back {back} lift {lift}", seg(K.home[ya], qv, W(i)) + seg(qv, q1, W(i), 12)))
    best.sort(key=lambda o: o[1]); print("start row", i, "best approaches", best[:3])
