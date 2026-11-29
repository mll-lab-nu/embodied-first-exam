#!/usr/bin/env python3
"""ROS modules of the code each tool call runs (pilot-hl/PLAN.md "ROS 工具分析" R1, R2, R4): data/tooluse_ros.csv and
data/tooluse_ros_terms.csv.

usage: tools/tooluse_ros.py                  # every trial of data/tooluse.csv whose raw trajectory is in $XB_RAW
       tools/tooluse_ros.py --sample 50      # R3: 50 random code calls with their modules -> data/tooluse_ros_sample.jsonl
       tools/tooluse_ros.py --dev PATH ...   # rule work: raw trial dirs or atif event .jsonl files -> summary on stdout

R1 the code of a call. Only calls that run code count: tooluse groups run_python and robot_api ("code calls"). Their
   code = the call text (the command with its heredoc bodies and -c snippets, or the input typed into a running python)
   plus the source of each .py file the call runs and of each module those files import, taken from the files the trial
   itself wrote (Write/Edit, write_to_file/replace_file_content, apply_patch, a heredoc or redirect into a file). An edit
   whose old text is unknown adds its new text to the file, so removed lines may still count. Files the agent did not
   write (the benchmark's /opt/tools) add only their command line.
R2 modules: the ten functional modules of ROS (refs/frameworks/ros-capability-axes.md). Each module is a list of named
   terms (TERMS); a call is in every module one of whose terms its code matches, so a call can be in several modules or
   in none. Libraries: top-level imports that are neither in the standard library nor files the trial wrote.
R4 rows: per trial, its calls, code calls and code calls per module; terms file: per trial and term or library, the code
   calls that use it. Counts follow the log; the rules are not a reading of what the code is for.
"""
from __future__ import annotations
import argparse, json, os, random, re, sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import atif
from common import RAW, read_csv, write_csv
from tooluse import SHELL_TOOL, shell_text, split_heredocs, trial_calls

MODULES = [("perception", "感知"), ("computer_vision", "计算机视觉"), ("motion_planning", "运动规划"),
           ("robot_control", "机器人控制"), ("simulation", "仿真"), ("communication", "通信"),
           ("machine_learning", "机器学习"), ("data_logging", "数据记录"), ("visualization", "可视化"),
           ("hardware_drivers", "硬件驱动")]
M = [m for m, _ in MODULES]
CODE_GROUPS = ("run_python", "robot_api")

# (module, term, pattern). A term is what the word cloud shows; patterns are matched on the code of one call.
TERMS = [(m, t, re.compile(p)) for m, t, p in (
    ("perception", "深度图", r"\bdepth\b|last_depth|depth\s*=\s*['\"]?(True|frames)"),
    ("perception", "相机内参", r"intrinsic|\bfovy\b|focal_length|\bcam_?K\b"),
    ("perception", "相机外参", r"extrinsic|cam2world|world2cam|world_to_cam|cam_to_world|camera_pose|cam_xmat"),
    ("perception", "反投影", r"(?i)deproject|unproject|backproject|pixel_to_world|pix2world|depth_to_points?|pixel_to_3d"),
    ("perception", "点云", r"(?i)point.?cloud|\bpcd\b|open3d|\bo3d\."),
    ("perception", "位姿估计", r"solvePnP|(?i:estimate_pose|pose_estimat)|registration_icp|\bicp\("),
    ("perception", "分割", r"(?i)segmentation|\bseg_?mask|\bsegment_\w+\("),
    ("perception", "状态估计", r"(?i)kalman|particle.?filter|\bekf\b"),
    ("computer_vision", "OpenCV", r"\bcv2\."),
    ("computer_vision", "scikit-image", r"\bskimage\b"),
    ("computer_vision", "颜色阈值", r"(?i)\bhsv\b|inRange|rgb_to_hsv|rgb2hsv"),
    ("computer_vision", "连通域与轮廓", r"findContours|connectedComponents|ndimage\.label|regionprops|measure\.label"),
    ("computer_vision", "边缘与直线", r"\bCanny\b|(?i:sobel)|HoughLines|HoughCircles"),
    ("computer_vision", "特征匹配", r"matchTemplate|\bORB_create|\bSIFT_create|BFMatcher|optical_?flow|calcOpticalFlow"),
    ("motion_planning", "逆运动学", r"mj_jac\w*|(?i:jacobian)|inverse_kin|\bsolve_ik\b|\bik_\w+|\w+_ik\b|\bik\(|damped.?least|"
                               r"\bdls\b|pinocchio|ikpy|curobo|\bmink\b|calculateInverseKinematics"),
    ("motion_planning", "正运动学", r"\bfk\b|\w+_fk\b|\bfk_\w+|forward_kin|mj_kinematics|\.fk\("),
    ("motion_planning", "路点插值", r"(?i)waypoint|keyframe|key_frame|\binterp\w*\(|slerp|min.?jerk|cubic.?spline|quintic"),
    ("motion_planning", "路径规划", r"\brrt\w*|\bprm\b|\bompl\b|(?i:motion.?plan)|plan_path|path_plan|a_star|astar|mplib"),
    ("motion_planning", "轨迹优化", r"\bmpc\b|(?i:model.?predictive)|\bilqr\b|\blqr\b|trajopt|(?i:trajectory.?optim)|\bmppi\b|\bddp\b"),
    ("motion_planning", "碰撞检测", r"mj_collision|(?i:collision_check|check_collision|in_collision)|getContactPoints|signed_distance"),
    ("robot_control", "提交动作序列", r"\.submit\("),
    ("robot_control", "步进动作", r"\.step\("),
    ("robot_control", "PD 控制", r"\bkp\b|\bkd\b|p_gain|d_gain|\bpid\b|(?i:pd_control)|impedance"),
    ("robot_control", "执行器指令", r"\.ctrl\b|set_action|apply_action|send_action|set_joint_target|\bact\("),
    ("robot_control", "夹爪", r"(?i)gripper"),
    ("robot_control", "力与力矩", r"(?i)torque|xfrc_applied|qfrc_applied"),
    ("simulation", "MuJoCo", r"\bmujoco\b|\bmj_[a-z]\w*|MjModel|MjData"),
    ("simulation", "其他物理引擎", r"\bsapien\b|pybullet|\bisaac\w*|\bgenesis\b|omnigibson|\bbrax\b|\bmjx\b|robosuite|dm_control|mani_skill"),
    ("simulation", "gym 环境", r"\bgym(nasium)?\.make\("),
    ("simulation", "基准仿真会话", r"\bSession\(|\b(from|import)\s+rcb_(?!client\b)\w+"),
    ("simulation", "仿真内部状态", r"\bdata\.(qpos|qvel|xpos|xquat|site_xpos|sensordata|contact)\b|\bmodel\.(body|geom|site|jnt|actuator)\w*|"
                               r"(qpos|qvel)\[[^\]\n]*\]\s*=(?!=)|set_state\(|\.set_qpos"),
    ("simulation", "重放", r"\breplay\b"),
    ("communication", "rcb_client", r"rcb_client|\bRobot\(\)"),
    ("communication", "HTTP", r"requests\.(get|post|put)|urlopen|http\.client|\bhttpx\b|\bcurl\b|\bwget\b|urllib\.request"),
    ("communication", "socket 与 RPC", r"\bsocket\.|\bzmq\b|\bgrpc\b|websocket|xmlrpc|multiprocessing\.connection"),
    ("communication", "ROS", r"\brospy\b|\brclpy\b"),
    ("machine_learning", "PyTorch", r"\btorch\b"),
    ("machine_learning", "JAX", r"\bjax\b|\bflax\b|\boptax\b"),
    ("machine_learning", "TensorFlow", r"tensorflow|\bkeras\b"),
    ("machine_learning", "scikit-learn", r"\bsklearn\b"),
    ("machine_learning", "强化学习", r"stable_baselines3|\bppo\b|\bPPO\b|\bSAC\(|\btd3\b|replay_buffer|policy_net|(?i:actor.?critic)|rsl_rl|brax\.training"),
    ("machine_learning", "进化策略与 CEM", r"\bcma\b|cmaes|(?i:cross.?entropy)|\bcem\b|\bCEM\b|optuna|nevergrad|differential_evolution"),
    ("data_logging", "保存数组", r"np\.save\w*\(|\bsavez\w*\("),
    ("data_logging", "JSON 或 pickle 落盘", r"json\.dump\(|pickle\.dump\(|joblib\.dump\("),
    ("data_logging", "CSV", r"csv\.writer|csv\.DictWriter|\.to_csv\("),
    ("data_logging", "日志", r"\blogging\.|\blogger\.|log_file|\.log['\"]"),
    ("data_logging", "保存轨迹", r"save_trajectory|\bres\.save\(|\.save\(\s*['\"]/app/runs"),
    ("visualization", "matplotlib", r"matplotlib|\bplt\."),
    ("visualization", "存图片", r"imwrite|Image\.fromarray|\.save\([^)\n]*\.(png|jpe?g)"),
    ("visualization", "画标注", r"ImageDraw|cv2\.(circle|putText|rectangle|line|arrowedLine)\("),
    ("visualization", "视频", r"\bimageio\b|mimsave|mimwrite|get_writer|VideoWriter|ffmpeg|mediapy|\.mp4\b"),
    ("visualization", "渲染", r"Renderer\(|\.render\(|\bmjv_\w+"),
    ("visualization", "3D 可视化", r"meshcat|\brerun\b|open3d\.visualization|\bviser\b|pyvista"),
    ("hardware_drivers", "硬件驱动", r"pyrealsense2|ur_rtde|rtde_control|libfranka|frankx|dynamixel_sdk|\bimport serial\b|serial\.Serial\(|"
                                  r"/dev/tty|can\.interface|cv2\.VideoCapture\(\s*\d"),
)]

# ---------------------------------------------------------------------------------------------------------------
# R1: the trial's own files, rebuilt from its write records, and the code each call runs.

PATCH_FILE = re.compile(r"^\*\*\* (Add|Update) File: (.+)$", re.M)
REDIRECT = re.compile(r"(?:\bcat|\btee(?:\s+-a)?)\s*(?:>>?\s*)?([\w./~-]+\.py)\b[^\n]*?(__HD\d+__)|(__HD\d+__)[^\n]*?>>?\s*([\w./~-]+\.py)\b")
COPY = re.compile(r"\b(?:cp|mv)\s+(?:-\w+\s+)*([\w./~-]+\.py)\s+([\w./~-]+\.py)\b")
PY_FILE = re.compile(r"[\w./~-]*[\w-]\.py\b")
PY_MODULE = re.compile(r"\s-m\s+([\w.]+)")
IMPORT = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+(?:\s*,\s*[\w.]+)*))", re.M)
STDLIB = frozenset(getattr(sys, "stdlib_module_names", ())) | {"__future__"}
MAX_CODE = 400_000


def _json(text: str) -> dict:
    try:
        d = json.loads(text)
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _put(files: dict, path: str, body: str, replace: bool) -> None:
    name = os.path.basename(path.strip().strip("'\""))
    if name.endswith(".py") and body:
        files[name] = body if replace or name not in files else files[name] + "\n" + body


def record_write(files: dict, name: str, text: str) -> None:
    """Update {basename: source} with one write call (any harness)."""
    n = name.lower()
    if "*** Begin Patch" in text or n == "apply_patch":
        parts = PATCH_FILE.split(text)
        for i in range(1, len(parts) - 2, 3):
            added = "\n".join(l[1:] for l in parts[i + 2].split("\n") if l.startswith("+"))
            _put(files, parts[i + 1], added, parts[i] == "Add")
        return
    d = _json(text) if text.lstrip().startswith("{") else {}
    if d:
        path = d.get("TargetFile") or d.get("file_path") or d.get("path") or d.get("AbsolutePath") or ""
        chunks = d.get("ReplacementChunks") or d.get("edits") or []
        body = d.get("CodeContent") or d.get("content") or d.get("new_string") or d.get("ReplacementContent") or \
            "\n".join(str(c.get("ReplacementContent") or c.get("new_string") or "") for c in chunks if isinstance(c, dict))
        _put(files, str(path), str(body), n in ("write", "write_to_file", "create_file"))
        return
    path, _, body = text.partition("\n")                        # Claude Code Write/Edit: "path\ncontent" (atif)
    _put(files, path, body, n == "write")


def record_shell(files: dict, cmd: str) -> None:
    """A heredoc written into a .py file (cat > x.py <<EOF, tee x.py <<EOF) and a .py copied or moved (cp a.py b.py)."""
    head, bodies = split_heredocs(cmd)
    for m in REDIRECT.finditer(head):
        path, tag = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        _put(files, path, bodies.get(tag, ""), True)
    for src, dst in COPY.findall(head):
        src = os.path.basename(src)
        if src in files:
            _put(files, dst, files[src], True)


def code_of(text: str, files: dict) -> str:
    """The call text plus the trial's own source of every .py it runs and every local module that source imports."""
    head = split_heredocs(text)[0]
    todo = [os.path.basename(p) for p in PY_FILE.findall(head)] + [m.split(".")[-1] + ".py" for m in PY_MODULE.findall(head)]
    todo += [n.split(".")[0] + ".py" for n in imports(text)]
    parts, seen = [text], set()
    while todo:
        f = todo.pop()
        if f in seen or f not in files:
            continue
        seen.add(f)
        parts.append(files[f])
        todo += [n.split(".")[0] + ".py" for n in imports(files[f])]
    return "\n".join(parts)[:MAX_CODE]


def imports(code: str) -> list[str]:
    out = []
    for m in IMPORT.finditer(code):
        for x in (m.group(1) or m.group(2)).split(","):
            x = x.strip()
            if x and not x.startswith("."):
                out.append(x)
    return out


def classify(code: str, files: dict) -> tuple[set, set, set]:
    """(modules, terms, libraries) of one call's code."""
    terms = {(m, t) for m, t, rx in TERMS if rx.search(code)}
    libs = {n.split(".")[0] for n in imports(code)} - STDLIB
    libs = {x for x in libs if x + ".py" not in files and not x.startswith("_")}
    return {m for m, _ in terms}, terms, libs


def code_calls(ev: list[dict]) -> tuple[int, list[tuple[str, set, set, set]]]:
    """(all calls, [(code, modules, terms, libraries)] for each code call), files rebuilt in log order. A library whose
    .py file the trial names anywhere (written by a way R1 does not follow, e.g. from python) is the trial's own module,
    except the benchmark's tooling (rcb_*)."""
    files, out, memo, named = {}, [], {}, set()
    calls = trial_calls(ev)
    for _, g, _, raw in calls:
        named.update(os.path.basename(p)[:-3] for p in PY_FILE.findall(raw) if not os.path.basename(p).startswith("rcb"))
        name, _, text = raw.partition(": ")
        if g == "write" or "apply_patch" in name:
            record_write(files, name, text)
        if name.lower() in SHELL_TOOL or name == "exec":
            record_shell(files, shell_text(text))
        if g in CODE_GROUPS:
            code = code_of(shell_text(text) if text.lstrip().startswith("{") else text, files)
            key = hash(code)
            if key not in memo:
                memo[key] = classify(code, files)
            out.append((code, *memo[key]))
    return len(calls), [(c, ms, ts, ls - named) for c, ms, ts, ls in out]


# ---------------------------------------------------------------------------------------------------------------
# R4: rows per trial.

def load_events(path: str) -> list[dict] | None:
    try:
        if path.endswith(".jsonl"):
            return [json.loads(l) for l in open(path)]
        traj = json.load(open(os.path.join(path, "agent/trajectory.json")))
        meta = json.load(open(os.path.join(path, "trial.json")))
        return atif.events(traj, atif.request_times(meta["detail"]))[0]
    except (OSError, ValueError, KeyError):
        return None


def one(row: dict) -> tuple[dict, list[dict]] | None:
    ev = load_events(os.path.join(RAW, row["key"]))
    if ev is None:
        return None
    n, cc = code_calls(ev)
    out = {k: row[k] for k in ("key", "agent", "bench", "mode", "success")} | {"n_calls": n, "code_calls": len(cc)}
    out |= {m: sum(m in mods for _, mods, _, _ in cc) for m in M}
    terms = Counter(x for _, _, ts, _ in cc for x in ts)
    libs = Counter(x for _, _, _, ls in cc for x in ls)
    long = [{"key": row["key"], "kind": "term", "module": m, "name": t, "calls": v} for (m, t), v in sorted(terms.items())]
    long += [{"key": row["key"], "kind": "lib", "module": "", "name": x, "calls": v} for x, v in sorted(libs.items())]
    return out, long


def build() -> int:
    rows = [r for r in read_csv("tooluse.csv") if os.path.isdir(os.path.join(RAW, r["key"]))]
    with ProcessPoolExecutor(int(os.environ.get("XB_JOBS", "12"))) as ex:
        res = [x for x in ex.map(one, rows, chunksize=8) if x]
    write_csv("tooluse_ros.csv", [r for r, _ in res])
    write_csv("tooluse_ros_terms.csv", [l for _, ls in res for l in ls])
    print(f"{len(res)} trials written, {len(rows) - len(res)} without a parsable log; tooluse.csv has {len(read_csv('tooluse.csv'))}")
    return 0


def sample(n: int) -> int:
    """R3: n code calls drawn at random (seed 0) from the trials in tooluse_ros.csv, with their modules and code."""
    rng = random.Random(int(os.environ.get("SEED", "0")))
    keys = [r["key"] for r in read_csv("tooluse_ros.csv") if int(r["code_calls"])]
    out = []
    while len(out) < n:
        key = rng.choice(keys)
        _, cc = code_calls(load_events(os.path.join(RAW, key)))
        i = rng.randrange(len(cc))
        code, mods, terms, libs = cc[i]
        out.append({"id": len(out) + 1, "key": key, "call": i, "modules": sorted(mods), "terms": sorted(t for _, t in terms),
                    "libs": sorted(libs), "code": code[:12000]})
    from common import DATA
    with open(os.path.join(DATA, "tooluse_ros_sample.jsonl"), "w") as f:
        f.writelines(json.dumps(o, ensure_ascii=False) + "\n" for o in out)
    print(f"{len(out)} calls -> {DATA}/tooluse_ros_sample.jsonl")
    return 0


def dev(paths: list[str]) -> int:
    mods, terms, libs, ncc, nt = Counter(), Counter(), Counter(), 0, 0
    for p in paths:
        ev = load_events(p)
        if ev is None:
            continue
        nt += 1
        _, cc = code_calls(ev)
        ncc += len(cc)
        for _, ms, ts, ls in cc:
            mods.update(ms), terms.update(ts), libs.update(ls)
    print(f"{nt} trials, {ncc} code calls")
    for m, zh in MODULES:
        print(f"  {zh:6s} {mods[m]:6d}  " + ", ".join(f"{t} {v}" for (mm, t), v in terms.most_common() if mm == m))
    print("libs:", ", ".join(f"{x} {v}" for x, v in libs.most_common(40)))
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int)
    ap.add_argument("--dev", nargs="+")
    a = ap.parse_args()
    sys.exit(dev(a.dev) if a.dev else sample(a.sample) if a.sample else build())
