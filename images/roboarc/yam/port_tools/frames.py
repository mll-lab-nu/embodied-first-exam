"""Replay a trajectory and save camera frames (all standard cameras tiled) at evenly spaced rows + per-row tool/object log.
  python frames.py --family F --instance I --traj T --out DIR [--n 12] [--rows a,b,c]"""
import argparse, json, os, sys
import numpy as np
ap = argparse.ArgumentParser()
ap.add_argument("--family", required=True); ap.add_argument("--instance", required=True); ap.add_argument("--traj", required=True)
ap.add_argument("--out", required=True); ap.add_argument("--n", type=int, default=12); ap.add_argument("--rows", default="")
a = ap.parse_args()
os.makedirs(a.out, exist_ok=True); os.environ.setdefault("RCB_SESSION_LOG", "")
from rcb_topogym import Session, load_trajectory

def _frozen(instance):      # a rope instance carries its volume mesh (instance_assets/frozen_assets): install it as a bound load does
    import json as _json, pathlib as _pathlib, rcb_topogym as _tooling
    _dir = _pathlib.Path(instance).resolve().parent
    _tooling._install_frozen_assets(_dir, _json.loads((_dir / "instance.json").read_text()).get("asset_identity") or {})
from PIL import Image
inst = json.load(open(a.instance))
acts, _ = load_trajectory(a.traj, a.family, int(inst["action_dim"]), layout=inst["action_layout"])
_frozen(a.instance)
s = Session(a.family, instance=a.instance); s.reset()
cams = list(s.VIDEO_CAMERAS)
rows = [int(x) for x in a.rows.split(",")] if a.rows else np.linspace(0, len(acts), a.n).astype(int).tolist()
def shot(i):
    ims = [np.asarray(s.render_frame(c)) for c in cams]
    h = min(im.shape[0] for im in ims)
    ims = [im[:h] for im in ims]
    half = (len(ims) + 1) // 2
    top = np.concatenate(ims[:half], axis=1); bot = np.concatenate(ims[half:], axis=1) if len(ims) > half else None
    if bot is not None:
        if bot.shape[1] < top.shape[1]:
            bot = np.concatenate([bot, np.zeros((bot.shape[0], top.shape[1] - bot.shape[1], 3), np.uint8)], axis=1)
        top = np.concatenate([top, bot[:, :top.shape[1]]], axis=0)
    Image.fromarray(top).save(os.path.join(a.out, f"row{i:05d}.png"))
log = []
if 0 in rows: shot(0)
for i, row in enumerate(np.asarray(acts, np.float32), 1):
    done = s.step(row)
    if i in rows or done or i == len(acts):
        shot(i)
        log.append(dict(row=i, status={k: s.status().get(k) for k in ("success", "episode_end")}, in_hand={arm: s.object_in_hand(arm) for arm in s.robot.arms}))
    if done: break
st = s.status()
json.dump(dict(cams=cams, rows=log, final={k: st.get(k) for k in ("success", "episode_end", "state_sha", "review", "forcing")}), open(os.path.join(a.out, "frames.json"), "w"), indent=1, default=str)
print(json.dumps(dict(cams=cams, final={k: st.get(k) for k in ("success", "episode_end", "state_sha")}), default=str))
