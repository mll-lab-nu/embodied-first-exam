"""Interface probe for a YAM standard task (one live episode, no success expected): spec, cameras (RGB + depth), proprio,
FK / IK round trip, ee_pose moves of both arms, the joint step limit, gripper command. Writes /app/output/probe.json + PNGs."""
import json, sys, time
import numpy as np
sys.path.insert(0, "/opt/tools")
from rcb_client import Robot
from PIL import Image
out = {}; r = Robot(); spec = r.spec()
json.dump(spec, open("/app/output/spec.json", "w"), indent=1, default=str)
ARMS = [a for a in ("left", "right")]
N = spec["action_types"]["joint_position"]["dim"]; hz = float(spec["control_hz"])
out["robot"] = spec.get("robot"); out["control_hz"] = hz; out["dims"] = [N, spec["action_types"]["ee_pose"]["dim"]]
out["world"] = spec.get("world"); out["cameras"] = {c: [v["mounted"], v["resolution"]] for c, v in spec["cameras"].items()}
obs = r.get_obs(depth=True)
for c, im in obs.last.items():
    Image.fromarray(im).save(f"/app/output/start_{c}.png")
    d = obs.last_depth[c]; out.setdefault("depth", {})[c] = [float(d[d > 0].min()) if (d > 0).any() else None, float(d.max()), float((d > 0).mean())]
    dm = np.clip(d / max(1e-6, float(np.percentile(d, 99))), 0, 1); Image.fromarray((dm * 255).astype(np.uint8)).save(f"/app/output/start_depth_{c}.png")
P = obs.meta["proprio"]; lay = P["layout"]; now = np.asarray(P["now"], dtype=np.float64)
out["proprio_len"] = len(lay); out["proprio_groups"] = {k: v[:2] for k, v in spec["proprio_groups"].items()}
q0 = now[:N].copy(); out["q0"] = q0.tolist()
tcp = now[N:N + 14].reshape(2, 7); out["tcp0"] = tcp.tolist()
arm_cols = [i for i, n in enumerate(lay[:N]) if "gripper" not in n]; grip_cols = [i for i in range(N) if i not in arm_cols]
# wall clock of a 10 s hold and a 10 s submit with the default cameras and video (the instruction's timing sentence)
t = time.time(); oh = r.hold(10.0); out["hold10_wall_s"] = round(time.time() - t, 2)
A = np.repeat(q0[None].astype(np.float32), int(10 * hz / 4), axis=0)
t = time.time(); rs_ = r.submit("joint_position", A, dt=4 / hz); out["submit10_wall_s"] = round(time.time() - t, 2); out["submit10_steps"] = rs_.meta.get("control_steps_chunk")
t = time.time(); r.hold(10.0, video="none", cameras=[next(iter(spec["cameras"]))]); out["hold10_novideo_wall_s"] = round(time.time() - t, 2)
out["sec_per_control_step_standard"] = round(max(out["hold10_wall_s"], out["submit10_wall_s"]) / (10 * hz), 4)
# FK / IK round trip (stateless)
fk = r.fk(q0[arm_cols]); out["fk_keys"] = list(fk.get("poses", {}).keys())
fkerr = {}
for i, a in enumerate(ARMS):
    p = np.asarray(fk["poses"][f"{a}_tcp"], dtype=np.float64).ravel()
    fkerr[a] = [float(np.linalg.norm(p[:3] - tcp[i, :3])), p.tolist()]
out["fk_vs_proprio_m"] = fkerr
iks = {}
for i, a in enumerate(ARMS):
    tgt = tcp[i].copy(); tgt[2] += 0.03; tgt[0] += 0.02
    try:
        res = r.ik({f"{a}_tcp": tgt.tolist()}, seed=q0[arm_cols].tolist())
        iks[a] = {k: (v if k != "q" else np.round(v, 4).tolist()) for k, v in res.items()}
        if res.get("ok"):
            back = np.asarray(r.fk(res["q"])["poses"][f"{a}_tcp"], dtype=np.float64).ravel()
            iks[a]["fk_of_ik_err_m"] = float(np.linalg.norm(back[:3] - tgt[:3]))
    except Exception as e:
        iks[a] = {"exception": repr(e)[:300]}
out["ik"] = iks
# ee_pose: both arms 3 cm up and 2 cm along x in 3 rows, then back
rows = []
for s in (1 / 3, 2 / 3, 1.0, 2 / 3, 1 / 3, 0.0):
    row = []
    for i, a in enumerate(ARMS):
        t = tcp[i].copy(); t[2] += 0.03 * s; t[0] += 0.02 * s
        row += t.tolist() + [float(q0[grip_cols[i]])]
    rows.append(row)
res = r.submit("ee_pose", np.asarray(rows[:3], dtype=np.float32), video="none")
out["ee_plan_up"] = res.meta.get("plan"); out["ee_clipped_up"] = res.meta.get("clipped"); out["ee_steps_up"] = res.meta.get("control_steps_chunk")
o2 = r.hold(1.0, video="none"); n2 = np.asarray(o2.meta["proprio"]["now"], dtype=np.float64); tcp_up = n2[N:N + 14].reshape(2, 7)
out["ee_reached_err_m"] = [float(np.linalg.norm(tcp_up[i, :3] - (tcp[i, :3] + [0.02, 0, 0.03]))) for i in range(2)]
res = r.submit("ee_pose", np.asarray(rows[3:], dtype=np.float32), video="none"); out["ee_plan_back"] = res.meta.get("plan")
o3 = r.hold(1.0, video="none"); n3 = np.asarray(o3.meta["proprio"]["now"], dtype=np.float64)
out["ee_back_err_m"] = [float(np.linalg.norm(n3[N:N + 14].reshape(2, 7)[i, :3] - tcp[i, :3])) for i in range(2)]
out["joint_back_err_rad"] = float(np.max(np.abs(n3[:N][arm_cols] - q0[arm_cols])))
# joint step limit: one hold row that asks joint 1 of each arm for +0.8 rad at once (dt = one control period)
cmd = n3[:N].copy(); big = cmd.copy()
j1 = [arm_cols[0], arm_cols[6]]; big[j1] += 0.8
res = r.submit("joint_position", np.asarray([big], dtype=np.float32), dt=1 / hz, interpolate="hold", video="none")
out["jump_steps"] = res.meta.get("control_steps_chunk"); out["jump_clipped"] = res.meta.get("clipped")
o4 = r.hold(1.5, video="none"); n4 = np.asarray(o4.meta["proprio"]["now"], dtype=np.float64)
out["jump_reached_err_rad"] = float(np.max(np.abs(n4[:N][j1] - big[j1])))
json.dump(out, open("/app/output/probe.json", "w"), indent=1, default=str)
# the same as a 1 s linear row back: 0.8 rad in 40 steps = 0.02 rad per step, under the limit
res = r.submit("joint_position", np.asarray([(cmd + big) / 2, cmd], dtype=np.float32), dt=0.5, interpolate="linear", video="none")
out["back_steps"] = res.meta.get("control_steps_chunk"); out["back_clipped"] = res.meta.get("clipped")
# a fast wrist row: joints 4-6 of both arms +0.6 rad at once (YAM wrist limit 12.5 rad/s; Cartesian angular limit?)
w = cmd.copy(); wc = arm_cols[3:6] + arm_cols[9:12]; w[wc] += np.array([0.5, 0.5, 0.5] * 2)
res = r.submit("joint_position", np.asarray([w, cmd], dtype=np.float32), dt=0.5, interpolate="hold", video="none")
out["wrist_steps"] = res.meta.get("control_steps_chunk"); out["wrist_clipped"] = res.meta.get("clipped")
# gripper: close then open the left gripper (native command), read the opening
g = cmd.copy(); lim = spec["action_types"]["joint_position"]["limits"]; out["limits"] = lim
g[grip_cols[0]] = 0.0
res = r.submit("joint_position", np.asarray([g] * 2, dtype=np.float32), dt=0.5, interpolate="hold", video="none")
o5 = r.hold(1.0, video="none"); out["opening_closed_m"] = np.asarray(o5.group("gripper_opening", now=True)).tolist() if hasattr(o5, "group") else None
res = r.submit("joint_position", np.asarray([cmd] * 2, dtype=np.float32), dt=0.5, interpolate="hold", video="mp4")
o6 = r.hold(1.0, video="none"); out["opening_open_m"] = np.asarray(o6.group("gripper_opening", now=True)).tolist() if hasattr(o6, "group") else None
out["video_keys"] = {k: len(v) for k, v in (res.video or {}).items()}
out["safety_keys"] = list((res.meta.get("safety") or {}).keys())
obs = r.get_obs()
for c, im in obs.last.items(): Image.fromarray(im).save(f"/app/output/end_{c}.png")
out["grasp_text"] = next((v for k, v in spec.items() if "grasp" in k.lower()), None)
rs = spec["robot_spec"]; out["robot_spec_keys"] = list(rs.keys()); out["joints"] = [[j["name"], j["position_limits"], j["velocity_limit"], j["effort_limit"]] for j in rs["joints"]]
out["tcp_spec"] = rs.get("tcp"); out["base"] = rs.get("base"); out["description"] = rs.get("description")
out["jp_semantics"] = spec["action_types"]["joint_position"]["semantics"]
print("finish:", r.finish())
json.dump(out, open("/app/output/probe.json", "w"), indent=1, default=str)
print(json.dumps(out, default=str)[:6000])
