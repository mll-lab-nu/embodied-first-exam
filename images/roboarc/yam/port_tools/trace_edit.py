"""trace_edit.py IN.npz OUT.npz --stop K:B [--back ARM:R0:R1 ...] [--lift ARM:ROW:DZ]
Ends a source motion early: from source row K to row B every arm's tool pose stays at its row-K pose (the hands stop where they
are at K, grippers keep the source command by row). After B each arm's path is the source path moved by (P[K] - P[B]) (it carries on
from where it stopped); with --back ARM:R0:R1 that arm's offset fades to zero over rows R0..R1 (smoothstep), so it returns to its own
source path (an arm that has let go and goes elsewhere). Tool orientation after B is the source one. Nothing else changes."""
import argparse, numpy as np
ap = argparse.ArgumentParser(); ap.add_argument("inp"); ap.add_argument("out")
ap.add_argument("--stop", required=True); ap.add_argument("--back", action="append", default=[]); ap.add_argument("--arms", default="", help="comma list: only these source arms stop (default all)")
a = ap.parse_args()
tr = np.load(a.inp, allow_pickle=True); d = {k: tr[k] for k in tr.files}
K, B = (int(x) for x in a.stop.split(":")); N = len(d["t"])
back = {x.split(":")[0]: (int(x.split(":")[1]), int(x.split(":")[2])) for x in a.back}
sm = lambda u: np.clip(u, 0, 1) ** 2 * (3 - 2 * np.clip(u, 0, 1))
for arm in [str(x) for x in d["arms"] if not a.arms or str(x) in a.arms.split(",")]:
    P = np.array(d[f"{arm}__tcp_pos"], float); Q = np.array(d[f"{arm}__tcp_quat_wxyz"], float)
    off = P[K] - P[B]
    P2, Q2 = P.copy(), Q.copy()
    P2[K:B + 1] = P[K]; Q2[K:B + 1] = Q[K]
    i = np.arange(B + 1, N)
    w = np.ones(len(i)) if arm not in back else 1. - sm((i - back[arm][0]) / max(1, back[arm][1] - back[arm][0]))
    P2[B + 1:] = P[B + 1:] + w[:, None] * off[None, :]
    d[f"{arm}__tcp_pos"] = P2; d[f"{arm}__tcp_quat_wxyz"] = Q2
    print(arm, "offset after B (m):", off.round(4).tolist(), "back" if arm in back else "kept")
d["trace_edit"] = np.array((str(d["trace_edit"]) + "; " if "trace_edit" in d else "") + f"stop {a.stop} arms {a.arms or all} back {a.back}")
np.savez(a.out, **d); print("WROTE", a.out)
