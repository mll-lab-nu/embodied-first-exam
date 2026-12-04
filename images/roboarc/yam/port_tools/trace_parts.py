"""trace_parts.py <family> <source instance.json> <source trajectory.npz> <out.npz>: replay the SOURCE reference on its own robot and record, after
every action row (row 0 = start), pose of every non-robot body, the full qpos, and the joint names. For closed-loop ports that need
the source PART path (not only the source hand path)."""
import sys, os, json, numpy as np, mujoco
os.environ.setdefault("RCB_SESSION_LOG", "")
from rcb_topogym import Session, load_trajectory
fam, inst, traj, out = sys.argv[1:5]
I = json.load(open(inst)); acts, _ = load_trajectory(traj, fam, int(I["action_dim"]), layout=I["action_layout"])
s = Session(fam, instance=inst); s.reset(); m, d = s.env._world.model, s.env._world.data
arms = tuple(a + "/" for a in s.robot.arms)
bn = [mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_BODY, b) or "" for b in range(m.nbody)]
rb = set()
for b in range(m.nbody):      # robot bodies: descendants of body "robot"
    p = b
    while p > 0:
        if bn[p] == "robot": rb.add(b); break
        p = m.body_parentid[p]
keep = [b for b in range(1, m.nbody) if b not in rb and m.body_weldid[b] != 0]
if len(keep) > 400: keep = keep[:: max(1, len(keep) // 400)]
jn = [mujoco.mj_id2name(m, mujoco.mjtObj.mjOBJ_JOINT, j) or "" for j in range(m.njnt)]
P, Q, QP, H = [], [], [], []
def grab():
    P.append(d.xpos[keep].copy()); Q.append(d.xquat[keep].copy()); QP.append(d.qpos.copy())
    g = (s.env._world.read_state().get("grasp") or {}).get("hands") or {}
    H.append("|".join(str(((g.get(a) or {}).get("binding") or {}).get("target") or "") for a in s.robot.arms))
grab()
for row in np.asarray(acts, np.float32):
    done = s.step(row); grab()
    if done: break
st = s.status()
np.savez_compressed(out, bodies=np.array([bn[b] for b in keep]), pos=np.asarray(P), quat=np.asarray(Q), qpos=np.asarray(QP, np.float64), joints=np.array(jn),
                    jnt_qposadr=m.jnt_qposadr.copy(), jnt_type=m.jnt_type.copy(), held=np.array(H), success=bool(st.get("success")))
print("rows", len(P), "bodies", len(keep), "success", st.get("success"), st.get("episode_end"), st.get("state_sha"))
