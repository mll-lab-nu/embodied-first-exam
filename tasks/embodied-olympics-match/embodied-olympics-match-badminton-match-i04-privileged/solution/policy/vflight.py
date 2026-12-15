"""Vectorised shuttle flights (the simulator's 1 ms semi-implicit Euler, numpy over candidates)."""
import numpy as np

K_DRAG = 9.81 / 6.8 ** 2
G, DT = 9.81, 1e-3
NET_TOP, POST_X = 1.524, 1.22


def flights(p0, V0, n_max=3000, dt=2e-3):
    """p0 (3,) or (N,3), V0 (N,3). Returns dict: S (N,M,3) positions sampled every 10 steps (after step 10, 20, ...),
    Sv (N,M,3) velocities there, alive (N,M) bool (before landing / net), land (N,2), t_land (N,), net (N,) bool."""
    V = np.array(V0, float)
    N = len(V)
    P = np.broadcast_to(np.asarray(p0, float), (N, 3)).copy()
    alive = np.ones(N, bool)
    net = np.zeros(N, bool)
    land = np.full((N, 2), np.nan)
    tl = np.full(N, np.nan)
    DT = dt
    every = int(round(0.01 / dt))
    n_steps = int(n_max * 1e-3 / dt)
    M = n_steps // every
    S = np.zeros((N, M, 3)); Sv = np.zeros((N, M, 3)); A = np.zeros((N, M), bool)
    for i in range(n_steps):
        sp = np.sqrt((V * V).sum(1))
        c = (K_DRAG * DT) * sp
        V[:, 0] -= c * V[:, 0]
        V[:, 1] -= c * V[:, 1]
        V[:, 2] -= G * DT + c * V[:, 2]
        P1 = P + V * DT
        cr = alive & ((P[:, 1] > 0) != (P1[:, 1] > 0)) & (P[:, 1] != P1[:, 1])
        if cr.any():
            f = P[cr, 1] / (P[cr, 1] - P1[cr, 1])
            z = P[cr, 2] + f * (P1[cr, 2] - P[cr, 2]); x = P[cr, 0] + f * (P1[cr, 0] - P[cr, 0])
            bad = (z < NET_TOP) & (np.abs(x) <= POST_X)
            ids = np.nonzero(cr)[0][bad]
            net[ids] = True
            alive[ids] = False
            land[ids] = P1[ids, :2]; tl[ids] = (i + 1) * DT
        P = P1
        ld = alive & (P[:, 2] <= 0.0)
        if ld.any():
            land[ld] = P[ld, :2]; tl[ld] = (i + 1) * DT
            alive &= ~ld
        if (i + 1) % every == 0:
            m = (i + 1) // every - 1
            S[:, m] = P; Sv[:, m] = V; A[:, m] = alive | ld
        if not alive.any():
            M = (i + 1) // every
            break
    return {"S": S[:, :M], "Sv": Sv[:, :M], "alive": A[:, :M], "land": land, "t_land": tl, "net": net}
