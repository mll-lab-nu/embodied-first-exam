"""fit_check.py <YAM instance.json> [--family F --traj T [--every N]] [--margin 0.01] [--out result.json]

Does the whole puzzle lie on the YAMLab station's table top, 1 cm inside its edge (station_fit.py)?
  without --traj   the start state, read from instance.json alone (no simulator; runs anywhere with numpy)
  with --traj      also replays the trajectory in the simulator image (tooling on PYTHONPATH) and checks every row
                   (--every N: every N-th row and the last one), then the end state
Checked: every corner of every object's world box (rigid parts, fixtures, the goal region), every rope / cloth point;
and that the station itself (cabinet and table) stands inside the room, clear of the walls and the rear storage.
Exit 0: fits at the start (and on every checked row and at the end). Exit 1: something leaves the table top. The
result names what leaves, by how much, and the first row.
"""
import argparse, json, os, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import station_fit as fit

ap = argparse.ArgumentParser()
ap.add_argument("instance"); ap.add_argument("--family", default=""); ap.add_argument("--traj", default="")
ap.add_argument("--every", type=int, default=1); ap.add_argument("--margin", type=float, default=fit.MARGIN); ap.add_argument("--out", default="")
a = ap.parse_args()
inst = json.load(open(a.instance))
start = fit.start_fit(inst, a.margin)
res = dict(instance=a.instance, mount=start["mount"], table=start["table"], table_recorded_in_instance=start["table_recorded_in_instance"],
           margin_m=a.margin, fits_start=start["fits"], start=start["words"], station_in_room=start["station_in_room"],
           fits=bool(start["fits"] and start["station_in_room"]))
if a.traj:
    if not a.family:
        sys.exit("--traj needs --family")
    os.environ.setdefault("RCB_SESSION_LOG", "")
    import pathlib
    import rcb_topogym as tooling
    from rcb_topogym import Session, load_trajectory
    folder = pathlib.Path(a.instance).resolve().parent
    if not (folder / "runtime_binding.json").is_file():       # an unbound rope instance: its frozen mesh, as a bound session installs it
        tooling._install_frozen_assets(folder, inst.get("asset_identity") or {})
    acts, _ = load_trajectory(a.traj, a.family, int(inst["action_dim"]), layout=inst["action_layout"])
    s = Session(a.family, instance=a.instance); s.reset()
    mount, table = start["mount"], start["table"]
    snap = lambda: fit.check(fit.scene_points(s.objects(), s._soft_state()), mount, table, a.margin)
    first = snap()
    lo, hi, worst, first_out, rows = np.array(first["lo"]), np.array(first["hi"]), dict(first["over"]), (0 if not first["fits"] else None), 0
    for i, row in enumerate(np.asarray(acts, np.float32), 1):
        s.step(row); rows = i
        if i % a.every == 0 or i == len(acts) or s.episode_end is not None:
            r = snap()
            lo, hi = np.minimum(lo, r["lo"]), np.maximum(hi, r["hi"])
            if first_out is None and not r["fits"]:
                first_out = i
            for k, v in r["over"].items():
                worst[k] = max(worst.get(k, 0.0), v)
        if s.episode_end is not None:
            break
    end = snap(); st = s.status()
    during = dict(fits=not worst, lo=[round(float(v), 4) for v in lo], hi=[round(float(v), 4) for v in hi], over=worst)
    res.update(rows=rows, checked_every=a.every, success=bool(st.get("success")), final_state_sha=st.get("state_sha"),
               fits_live_start=first["fits"], fits_during=during["fits"], during=fit.words(during, table, a.margin),
               first_row_out=first_out, fits_end=end["fits"], end=fit.words(end, table, a.margin))
    res["fits"] = bool(start["fits"] and start["station_in_room"] and first["fits"] and during["fits"] and end["fits"])
if a.out:
    json.dump(res, open(a.out, "w"), indent=1)
print("FIT", json.dumps(res))
sys.exit(0 if res["fits"] else 1)
