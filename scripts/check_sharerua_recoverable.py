#!/usr/bin/env python3
"""check_sharerua_recoverable.py: does a finished trial's record rebuild into ShareRUA rows?

Owner rule (2026-12-13): every agent trial saves logs that rebuild into ShareRUA's upload format ("Unified Superset
Chat-JSON v2", https://github.com/rua-index/ShareRUA, datakit/docs/data-format.md): one row per policy context window
(sub-agent sidechains are rows of their own), system / user / assistant / tool roles, assistant tool_calls with
reasoning_content, image bytes in user and tool messages, the `tools` declarations, API retries (429 / 529 / 5xx)
identifiable so they can be stripped. This check reads the trial's own record (agent/, gateway/, result.json) the way a
converter does, rebuilds the rows in memory, and reports per requirement where the content comes from and whether it is
kept, reference-only or lost (docs/protocol/running.md "Agent logs"). Runner-side tool (not task code); stdlib only.

    scripts/check_sharerua_recoverable.py <trial | job | jobs dir>... [--write] [--json] [--quiet] [--converter conv.py]

A trial passes when the rebuilt main row has a user turn and an assistant turn, every tool result answers an earlier
call, the system prompt is recoverable, the tool declarations are recoverable whenever the agent called tools, and every
image the model was shown has its bytes in the record, in every context window (main, compaction windows, sub-agent
sidechains): a tool call that reads an image file (Read / view_file / view_image / read_image on a .png/.jpg/...) whose
result carries no image bytes in the harness log, nor in the gateway raw capture under the same tool call id, fails the
trial and names the context. Warnings do not fail: reasoning kept only encrypted, no token
usage, a sub-agent row without its link. --write puts the report at <trial>/sharerua_check.json. Exit 1 if any trial
fails, 0 otherwise. --converter <path to the ShareRUA conversion's conv.py> also runs that converter on each trial
and fails a trial it cannot convert (needs the converter's own environment).

Sources, by harness (detected from the files, else result.json agent_info.name):
  claude-code      agent/sessions/projects/<slug>/<session>.jsonl, sidechains in <session>/subagents/agent-*.jsonl
  codex            agent/sessions/**/rollout-*.jsonl (reasoning: summaries in plain text, the rest encrypted)
  antigravity-cli  agent/trajectory.json (ATIF), agent/antigravity-cli.trajectory.jsonl; images: agent/images/,
                   agent/agy-media/index.tsv (scripts/collect_agent_media.sh), the gateway's raw capture, or (the
                   images still in the last stored prompt only) agent/antigravity-conversation.db[-wal] gen_metadata
  dsh / deepseek-harness  agent/trajectory.json (ATIF) + agent/dsh-sessions/**/session.v*.jsonl attachment ids; images:
                   agent/dsh-attachments/index.tsv or the gateway's raw capture (matched by sha256)
  pi-embodied      agent/pi-embodied/sessions/*.jsonl
  any other        agent/trajectory.json (ATIF)
  every harness    gateway/raw.jsonl.xz|gz (scripts/usage_gateway/rawlog.py): the requests as the model got them, the
                   backstop for the system prompt, the tools and image bytes; gateway/usage.jsonl for retries and tokens
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import pathlib
import re
import shutil
import sqlite3
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "usage_gateway"))
import rawlog  # noqa: E402

B64URL = re.compile(r"data:(image/[a-zA-Z+.-]+);base64,([A-Za-z0-9+/=]+)")
AGY_REF = re.compile(r"(?:file://)?(/[^\s\"'<>()\\]*?/brain/[^\s\"'/\\]+/\.tempmediaStorage/[^\s\"'<>()\\]+)")
DSH_ID = re.compile(r"sha256:([0-9a-f]{64})")
RETRY_STATUS = {429, 529, 500, 502, 503, 504}
IMG_EXT = re.compile(r"\.(?:png|jpe?g|webp|gif|bmp)\b", re.I)
IMG_READ_TOOLS = {"read", "read_file", "readfile", "view_file", "view", "view_image", "read_image", "readimage", "image"}
IMG_ONLY_TOOLS = {"view_image", "read_image", "readimage"}
TOOL_ERROR = re.compile(r"(?i)(no such file|does not exist|not found|enoent|permission denied|exit code [1-9]|"
                        r"<tool_use_error>|error:|failed to|cannot read|could not read|is a directory|not a valid)")


def image_read(name, args) -> bool:
    """Does this tool call read an image file (so its result should carry image bytes)?"""
    n = str(name or "").lower().split("__")[-1]
    if n not in IMG_READ_TOOLS:
        return False
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {"input": args}
    if not isinstance(args, dict):
        return n in IMG_ONLY_TOOLS
    paths = [v for k, v in args.items() if isinstance(v, str) and k.lower() in
             ("file_path", "path", "absolutepath", "image_path", "filepath", "file", "target_file", "input")]
    return any(IMG_EXT.search(p) for p in paths) or (n in IMG_ONLY_TOOLS and bool(paths))


def jl(path: pathlib.Path):
    try:
        with open(path, errors="replace") as f:
            for line in f:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


def jload(path: pathlib.Path):
    try:
        return json.loads(path.read_text(errors="replace"))
    except (OSError, ValueError):
        return None


def sha_b64(b64: str) -> str | None:
    try:
        return hashlib.sha256(base64.b64decode(b64, validate=False)).hexdigest()
    except (ValueError, TypeError):
        return None


class Msg(dict):
    """role, text, images [("sha", hex) | ("file", path) | ("agy", ref) | ("dsh", hex) | ("wire", hex) | ("lost", why)],
    tool_calls [(id, name)], image_reads [ids of tool_calls that read an image file], tool_call_id, reasoning (text),
    reasoning_encrypted (bool)."""


def M(role, **kw) -> Msg:
    m = Msg(role=role, text="", images=[], tool_calls=[], image_reads=[], tool_call_id=None, reasoning="",
            reasoning_encrypted=False)
    m.update(kw)
    return m


def parts(x, out: Msg) -> None:
    """Text and images of any vendor's content shape into out."""
    if x is None:
        return
    if isinstance(x, str):
        for mime, b in B64URL.findall(x):
            out["images"].append(("sha", sha_b64(b)))
        out["text"] += B64URL.sub("<image>", x)
        return
    if isinstance(x, dict):
        x = [x]
    if not isinstance(x, list):
        return
    for p in x:
        if isinstance(p, str):
            parts(p, out)
            continue
        if not isinstance(p, dict):
            continue
        ty = p.get("type")
        src = p.get("source") if isinstance(p.get("source"), dict) else None
        if ty in ("text", "input_text", "output_text"):
            parts(p.get("text"), out)
        elif ty == "image" and src is not None and src.get("data"):                    # Anthropic
            out["images"].append(("sha", sha_b64(src["data"])))
        elif ty == "image" and src is not None and src.get("path"):                    # ATIF
            out["images"].append(("file", src["path"]))
        elif ty == "image" and isinstance(p.get("attachment"), dict):                  # dsh session
            m = DSH_ID.search(str(p["attachment"].get("attachmentId") or ""))
            out["images"].append(("dsh", m.group(1)) if m else ("lost", "attachment without a sha256 id"))
        elif ty == "image" and p.get("data"):                                          # pi
            out["images"].append(("sha", sha_b64(p["data"])))
        elif ty in ("input_image", "image_url"):
            u = p.get("image_url")
            u = u.get("url") if isinstance(u, dict) else u
            m = B64URL.match(u or "")
            out["images"].append(("sha", sha_b64(m.group(2))) if m else ("lost", "image by address"))
        elif isinstance(p.get("inlineData"), dict):                                   # Gemini
            out["images"].append(("sha", sha_b64(p["inlineData"].get("data") or "")))
        elif ty == "tool_result":
            parts(p.get("content"), out)
        elif "text" in p:
            parts(p.get("text"), out)
        elif "content" in p:
            parts(p.get("content"), out)


# ------------------------------------------------------------------------------------------------ harness parsers
def claude_feed(rows: list, r: dict, cur):
    m = r["message"]
    c = m.get("content")
    if r["type"] == "assistant":
        mid = m.get("id")
        if cur is None or cur[0] != mid:
            rows.append(M("assistant"))
            cur = (mid, rows[-1])
        tgt = cur[1]
        for b in c if isinstance(c, list) else [{"type": "text", "text": c or ""}]:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                tgt["text"] += b.get("text") or ""
            elif b.get("type") == "thinking":
                tgt["reasoning"] += b.get("thinking") or ""
            elif b.get("type") == "redacted_thinking":
                tgt["reasoning_encrypted"] = True
            elif b.get("type") == "tool_use":
                tgt["tool_calls"].append((b.get("id"), b.get("name")))
                if image_read(b.get("name"), b.get("input")):
                    tgt["image_reads"].append(b.get("id"))
        return cur
    plain = []
    for b in c if isinstance(c, list) else [c]:
        if isinstance(b, dict) and b.get("type") == "tool_result":
            t = M("tool", tool_call_id=b.get("tool_use_id"))
            parts(b.get("content"), t)
            rows.append(t)
        else:
            plain.append(b)
    if plain:
        u = M("user")
        parts(plain, u)
        rows.append(u)
    return None


def parse_claude(agent: pathlib.Path, info: dict) -> list:
    segs, links, seen = [], {}, set()
    for f in sorted(agent.glob("sessions/projects/*/*.jsonl")):
        rows, cur, window = [], None, 0
        for r in jl(f):
            if r.get("type") == "system" and r.get("subtype") == "compact_boundary":
                window += 1
            if r.get("isSidechain") or r.get("type") not in ("user", "assistant") or not isinstance(r.get("message"), dict):
                continue
            if r.get("uuid") in seen:
                continue
            seen.add(r.get("uuid"))
            tur = r.get("toolUseResult")
            if isinstance(tur, dict) and tur.get("agentId"):
                for b in r["message"].get("content") or []:
                    if isinstance(b, dict) and b.get("type") == "tool_result":
                        links[str(tur["agentId"])] = b.get("tool_use_id")
            cur = claude_feed(rows, r, cur)
        if rows:
            segs.append({"kind": "main", "file": str(f.relative_to(agent)), "msgs": rows, "windows": window + 1})
    for f in sorted(agent.glob("sessions/projects/*/*/subagents/*.jsonl")):
        rows, cur = [], None
        for r in jl(f):
            if r.get("type") in ("user", "assistant") and isinstance(r.get("message"), dict):
                cur = claude_feed(rows, r, cur)
        if rows:
            aid = f.stem.replace("agent-", "")
            segs.append({"kind": "sub", "file": str(f.relative_to(agent)), "msgs": rows, "linked": aid in links})
    return segs


def codex_item(rows: list, p: dict) -> None:
    ty = p.get("type")
    if ty == "message":
        role = {"developer": "system"}.get(p.get("role"), p.get("role"))
        m = M(role)
        parts(p.get("content"), m)
        rows.append(m)
    elif ty in ("function_call", "custom_tool_call", "local_shell_call"):
        if not rows or rows[-1]["role"] != "assistant":
            rows.append(M("assistant"))
        rows[-1]["tool_calls"].append((p.get("call_id"), p.get("name", ty)))
        if image_read(p.get("name", ty), p.get("arguments") if ty == "function_call" else p.get("input", p.get("action"))):
            rows[-1]["image_reads"].append(p.get("call_id"))
    elif ty in ("function_call_output", "custom_tool_call_output", "local_shell_call_output"):
        o = p.get("output")
        if isinstance(o, dict):
            o = o.get("content") or o.get("output") or json.dumps(o)
        t = M("tool", tool_call_id=p.get("call_id"))
        parts(o, t)
        rows.append(t)
    elif ty == "reasoning":
        s = " ".join(x.get("text", "") for x in (p.get("summary") or []) + (p.get("content") or []) if isinstance(x, dict))
        if not rows or rows[-1]["role"] != "assistant" or rows[-1]["tool_calls"] or rows[-1]["text"]:
            rows.append(M("assistant"))
        rows[-1]["reasoning"] += s
        rows[-1]["reasoning_encrypted"] |= bool(p.get("encrypted_content")) and not s.strip()


def parse_codex(agent: pathlib.Path, info: dict) -> list:
    segs = []
    for f in sorted(agent.glob("sessions/**/rollout-*.jsonl")):
        rows, window = [], 0
        for r in jl(f):
            t, p = r.get("type"), r.get("payload") or {}
            if t == "session_meta":
                bi = p.get("base_instructions") or p.get("instructions")
                bi = bi.get("text") if isinstance(bi, dict) else bi
                if bi:
                    rows.append(M("system", text=bi))
                info["harness_version"] = p.get("cli_version")
            elif t == "compacted":
                window += 1
            elif t == "response_item":
                codex_item(rows, p)
        if rows:
            segs.append({"kind": "main", "file": str(f.relative_to(agent)), "msgs": rows, "windows": window + 1})
    return segs


def parse_pi(agent: pathlib.Path, info: dict) -> list:
    segs = []
    for f in sorted(agent.glob("pi-embodied/sessions/*.jsonl")):
        rows = []
        for r in jl(f):
            if r.get("type") != "message":
                if isinstance(r.get("tools"), list):
                    info.setdefault("session_tools", r["tools"])
                continue
            m, = [r.get("message") or {}]
            role, c = m.get("role"), m.get("content")
            if role == "system":
                txt = "\n\n".join(str(v) for v in m["sections"].values()) if m.get("sections") else (c or "")
                rows.append(M("system", text=txt if isinstance(txt, str) else json.dumps(txt)))
            elif role == "user":
                u = M("user")
                parts(c, u)
                rows.append(u)
            elif role == "assistant":
                a = M("assistant")
                for b in c if isinstance(c, list) else [{"type": "text", "text": c}]:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "text":
                        a["text"] += b.get("text") or ""
                    elif b.get("type") == "thinking":
                        a["reasoning"] += b.get("thinking") or ""
                        a["reasoning_encrypted"] |= bool(b.get("thinkingSignature") or b.get("redacted")) and not b.get("thinking")
                    elif b.get("type") == "toolCall":
                        a["tool_calls"].append((b.get("id"), b.get("name")))
                        if image_read(b.get("name"), b.get("arguments")):
                            a["image_reads"].append(b.get("id"))
                rows.append(a)
            elif role == "toolResult":
                t = M("tool", tool_call_id=m.get("toolCallId"))
                parts(c, t)
                rows.append(t)
        if rows:
            segs.append({"kind": "main", "file": str(f.relative_to(agent)), "msgs": rows, "windows": 1})
    return segs


def parse_atif(agent: pathlib.Path, info: dict) -> list:
    d = jload(agent / "trajectory.json")
    if not isinstance(d, dict):
        return []
    tools = ((d.get("agent") or {}).get("tool_definitions"))
    if tools:
        info["session_tools"] = tools
    main, subs = [], {}
    for s in d.get("steps") or []:
        src = s.get("source")
        side = (s.get("extra") or {}).get("is_sidechain")
        rows = subs.setdefault("sidechain", []) if side else main
        if src in ("system", "user"):
            m = M(src)
            parts(s.get("message"), m)
            rows.append(m)
            continue
        a = M("assistant", reasoning=s.get("reasoning_content") or "")
        parts(s.get("message"), a)
        a["images"] = []                                  # an assistant message carries no observation
        a["tool_calls"] = [(tc.get("tool_call_id"), tc.get("function_name")) for tc in s.get("tool_calls") or []]
        a["image_reads"] = [tc.get("tool_call_id") for tc in s.get("tool_calls") or []
                            if image_read(tc.get("function_name"), tc.get("arguments"))]
        rows.append(a)
        for res in (s.get("observation") or {}).get("results") or []:
            t = M("tool", tool_call_id=res.get("source_call_id"))
            parts(res.get("content"), t)
            rows.append(t)
    segs = [{"kind": "main", "file": "trajectory.json", "msgs": main, "windows": 1}] if main else []
    segs += [{"kind": "sub", "file": "trajectory.json (is_sidechain steps)", "msgs": v, "linked": False} for v in subs.values()]
    return segs


def text_of_tree(agent: pathlib.Path, globs: list) -> str:
    out = []
    for g in globs:
        for f in agent.glob(g):
            try:
                if f.is_file() and f.stat().st_size < 512 << 20:
                    out.append(f.read_text(errors="replace"))
            except OSError:
                pass
    return "\n".join(out)


def detect(trial: pathlib.Path) -> str:
    a = trial / "agent"
    if any(a.glob("sessions/projects/*/*.jsonl")):
        return "claude-code"
    if any(a.glob("sessions/**/rollout-*.jsonl")):
        return "codex"
    if any(a.glob("pi-embodied/sessions/*.jsonl")):
        return "pi-embodied"
    if (a / "dsh-sessions").is_dir():
        return "dsh"
    if any(a.glob("antigravity*")) or (a / "agy-media").is_dir():
        return "antigravity-cli"
    r = jload(trial / "result.json") or {}
    return ((r.get("agent_info") or {}).get("name")) or "atif"


# ------------------------------------------------------------------------------------------------ gateway raw capture
def wire(trial: pathlib.Path) -> dict:
    """What the gateway's raw capture holds: the image bytes (sha256 set), the system prompt and the tool declarations
    of the main loop's requests, statuses; and usage.jsonl's retries and token totals."""
    w = {"present": False, "requests": 0, "image_shas": set(), "system": None, "tools": None, "tool_shape": None,
         "retries": 0, "statuses": {}, "agent_ids": set(), "call_images": {}}
    g = trial / "gateway"
    log = rawlog.log_of(g) if g.is_dir() else None
    if log is not None:
        w["present"] = True
        best = 0
        for rec in rawlog.read(log):
            w["requests"] += 1
            st = (rec.get("response") or {}).get("status")
            w["statuses"][str(st)] = w["statuses"].get(str(st), 0) + 1
            q = rec.get("request") or {}
            aid = {k.lower(): v for k, v in (q.get("headers") or {}).items()}.get("x-claude-code-agent-id")
            if aid:
                w["agent_ids"].add(aid)
            body = q.get("body") or ""
            for b in re.finditer(r'"(?:data|url)"\s*:\s*"(?:data:image/[a-zA-Z+.-]+;base64,)?([A-Za-z0-9+/=]{256,})"', body):
                h = sha_b64(b.group(1))
                if h:
                    w["image_shas"].add(h)
            try:
                d = json.loads(body)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            wire_call_images(d, w["call_images"])
            tools = list(d.get("tools") or [])
            for it in d.get("input") or []:
                if isinstance(it, dict) and isinstance(it.get("tools"), list):
                    tools += it["tools"]
            if len(tools) >= best and tools:
                best, w["tools"] = len(tools), tools
            sysp = d.get("system") or d.get("instructions") or d.get("systemInstruction")
            for m in (d.get("messages") or d.get("input") or []) if not sysp else []:
                if isinstance(m, dict) and m.get("role") in ("system", "developer"):
                    sysp = m.get("content")
                    break
            if sysp and not w["system"] and not aid:
                w["system"] = sysp if isinstance(sysp, str) else json.dumps(sysp)
    for r in jl(g / "usage.jsonl"):
        if r.get("status") in RETRY_STATUS or r.get("upstream_failure") or r.get("retried"):
            w["retries"] += 1
    w["totals"] = jload(g / "totals.json")
    # pi-embodied's own request log (HumanCLAW): one line per model request, attempts and usage, no bodies
    pi = trial / "agent" / "pi-embodied" / "model-requests.jsonl"
    if pi.is_file():
        w["pi_requests"] = 0
        for r in jl(pi):
            w["pi_requests"] += 1
            if (r.get("attempt") or 1) > 1 or r.get("upstream_status") in RETRY_STATUS:
                w["retries"] += 1
    return w


def _img_shas(content) -> list:
    m = M("x")
    parts(content, m)
    return [v for k, v in m["images"] if k == "sha" and v]


def wire_call_images(body: dict, out: dict) -> None:
    """tool call id -> sha256s of the images its result carried in this request (Anthropic tool_result, Responses
    *_call_output input_image, Chat Completions tool message or the user message of images right after it)."""
    prev_tool = None
    for m in (body.get("messages") or body.get("input") or []):
        if not isinstance(m, dict):
            continue
        ty, role = m.get("type"), m.get("role")
        if ty in ("function_call_output", "custom_tool_call_output", "local_shell_call_output"):
            o = m.get("output")
            shas = _img_shas(o) if isinstance(o, list) else []
            if shas:
                out.setdefault(m.get("call_id"), shas)
        elif role == "tool":
            shas = _img_shas(m.get("content")) if isinstance(m.get("content"), list) else []
            if shas:
                out.setdefault(m.get("tool_call_id"), shas)
            prev_tool = m.get("tool_call_id")
            continue
        elif role == "user" and isinstance(m.get("content"), list):
            loose = []
            for b in m["content"]:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    shas = _img_shas(b.get("content"))
                    if shas:
                        out.setdefault(b.get("tool_use_id"), shas)
                elif isinstance(b, dict) and b.get("type") in ("image", "image_url", "input_image"):
                    loose += _img_shas([b])
            if loose and prev_tool:
                out.setdefault(prev_tool, loose)
        prev_tool = None


AGY_NAME = re.compile(rb"\.tempmediaStorage/([A-Za-z0-9_.-]+?\.(?:jpe?g|png|webp|gif))")
MAGIC = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF8")


def agy_db_media(agent: pathlib.Path) -> dict:
    """antigravity-cli keeps each generation's prompt in antigravity-conversation.db (table gen_metadata, protobuf);
    an inline image there is {mime, uri ".../.tempmediaStorage/<file>", data}. -> {<file>: sha256} of the images still in
    a stored prompt (in practice the last one). The -wal file holds the latest pages when sqlite did not checkpoint."""
    db = agent / "antigravity-conversation.db"
    out: dict = {}
    if not db.is_file():
        return out
    with tempfile.TemporaryDirectory() as td:
        try:
            for ext in ("", "-wal", "-shm"):
                if (agent / (db.name + ext)).is_file():
                    shutil.copy2(agent / (db.name + ext), pathlib.Path(td) / ("c.db" + ext))
            con = sqlite3.connect(str(pathlib.Path(td) / "c.db"))
            blobs = [r[0] for r in con.execute("select data from gen_metadata")]
            con.close()
        except (sqlite3.Error, OSError):
            return out
    for b in blobs:
        if not isinstance(b, (bytes, bytearray)) or b"tempmediaStorage" not in b:
            continue
        for m in AGY_NAME.finditer(b):
            name = m.group(1).decode()
            for j in range(m.end(), min(m.end() + 64, len(b))):
                if b[j] & 7 != 2:
                    continue
                n, k, sh = 0, j + 1, 0
                while k < len(b):                         # protobuf varint length
                    n |= (b[k] & 0x7F) << sh
                    sh += 7
                    k += 1
                    if not b[k - 1] & 0x80 or sh > 35:
                        break
                if k + n <= len(b) and b[k:k + n].startswith(MAGIC):
                    out.setdefault(name, hashlib.sha256(b[k:k + n]).hexdigest())
                    break
    return out


def media_index(agent: pathlib.Path, name: str) -> dict:
    """ref -> sha256 of a collect_agent_media.sh index whose bytes are kept."""
    out = {}
    try:
        for line in (agent / name / "index.tsv").read_text(errors="replace").splitlines():
            ref, sha, _n, stored = (line.split("\t") + ["", "", "", ""])[:4]
            if stored and stored != "-" and (agent / name / stored).is_file():
                out[ref] = sha
    except OSError:
        pass
    return out


# ------------------------------------------------------------------------------------------------ the check
def check_trial(trial: pathlib.Path, converter=None) -> dict:
    agent = trial / "agent"
    harness = detect(trial)
    info: dict = {}
    parser = {"claude-code": parse_claude, "codex": parse_codex, "pi-embodied": parse_pi}.get(harness)
    segs = parser(agent, info) if parser else []
    if not segs:
        segs = parse_atif(agent, info)
        src = "trajectory.json (ATIF)" if segs else None
    else:
        src = {"claude-code": "claude session", "codex": "codex rollout", "pi-embodied": "pi session"}[harness]
    w = wire(trial)
    agy = media_index(agent, "agy-media")
    dsh = media_index(agent, "dsh-attachments")
    agy_by_tail = {r.split("/brain/", 1)[-1]: s for r, s in agy.items()}
    agy_db = agy_db_media(agent) if harness == "antigravity-cli" else {}
    dsh_ids = {r.split(":", 1)[-1] for r in dsh} | set(dsh.values())

    # agy writes view_file images into its transcript as paths only: every such path is an image the model saw
    agy_refs = set()
    if harness == "antigravity-cli":
        agy_refs = set(AGY_REF.findall(text_of_tree(agent, ["trajectory.json", "antigravity-cli.trajectory.*",
                                                             "antigravity-stream.jsonl"])))
    # dsh attachment ids per tool call (the ATIF trajectory drops them)
    dsh_att = {}
    if harness in ("dsh", "deepseek-harness"):
        for f in agent.glob("dsh-sessions/**/session.v*.jsonl"):
            for r in jl(f):
                m = (r.get("data") or {}).get("message") or {}
                ids = [DSH_ID.search(str((b.get("attachment") or {}).get("attachmentId"))) for b in m.get("content") or []
                       if isinstance(b, dict) and b.get("type") == "image" and isinstance(b.get("attachment"), dict)]
                if ids:
                    dsh_att.setdefault(m.get("toolCallId"), []).extend(x.group(1) for x in ids if x)
        for s in segs:
            for m in s["msgs"]:
                if m["role"] == "tool" and m["tool_call_id"] in dsh_att and not m["images"]:
                    m["images"] += [("dsh", h) for h in dsh_att[m["tool_call_id"]]]

    # per context: an image read whose result has no bytes in the log takes them from the gateway capture (same tool
    # call id), else it is lost; a tool result whose images only the gateway capture holds counts as via gateway too
    ctx_missing = []
    for s in segs:
        res = {m["tool_call_id"]: m for m in s["msgs"] if m["role"] == "tool" and m["tool_call_id"]}
        reads = {c for m in s["msgs"] if m["role"] == "assistant" for c in m.get("image_reads") or []}
        lost_here = 0
        for cid, t in res.items():
            if t["images"]:
                continue
            if cid in w["call_images"]:
                t["images"] += [("wire", h) for h in w["call_images"][cid]]
            elif cid in reads and harness != "antigravity-cli" and not TOOL_ERROR.search(t["text"][:400]):
                t["images"].append(("lost", f"{s['file']}: image read {cid} returned no image bytes"))
                lost_here += 1
        if lost_here:
            ctx_missing.append({"context": s["file"], "kind": s["kind"], "image_reads_without_bytes": lost_here})

    img = {"total": 0, "kept": 0, "via_gateway": 0, "via_conversation_db": 0, "lost": 0, "lost_examples": [],
           "contexts_missing": ctx_missing}

    def agy_resolve(v) -> str:
        if v.split("/brain/", 1)[-1] in agy_by_tail:
            return "kept"
        if v.rsplit("/", 1)[-1] in agy_db:
            return "db"
        return "gateway" if w["image_shas"] else "lost"

    def resolve(ref) -> str:
        kind, v = ref
        if kind == "sha":
            return "kept" if v else "lost"
        if kind == "wire":
            return "gateway"
        if kind == "file":
            p = pathlib.Path(v)
            if not p.is_absolute() and (agent / p).is_file():
                return "kept"
            if "/.tempmediaStorage/" in v:
                return agy_resolve(v)
            return "lost"
        if kind == "agy":
            return agy_resolve(v)
        if kind == "dsh":
            return "kept" if v in dsh_ids else ("gateway" if v in w["image_shas"] else "lost")
        return "lost"

    def count(ref):
        img["total"] += 1
        r = resolve(ref)
        img["kept" if r == "kept" else "via_gateway" if r == "gateway" else "via_conversation_db" if r == "db" else "lost"] += 1
        if r == "lost" and len(img["lost_examples"]) < 3:
            img["lost_examples"].append(f"{ref[0]}:{str(ref[1])[-80:]}")

    seen_files = set()
    for s in segs:
        for m in s["msgs"]:
            for ref in m["images"]:
                if ref[0] == "file":
                    seen_files.add(ref[1])
                count(ref)
    for ref in sorted(agy_refs - {f for f in seen_files}):
        count(("agy", ref))

    main = [s for s in segs if s["kind"] == "main"]
    subs = [s for s in segs if s["kind"] == "sub"]
    msgs = [m for s in main for m in s["msgs"]]
    allm = [m for s in segs for m in s["msgs"]]
    calls = {c[0] for m in allm for c in m["tool_calls"] if c[0]}
    orphans = sum(1 for m in allm if m["role"] == "tool" and m["tool_call_id"] not in calls)
    n_calls = sum(len(m["tool_calls"]) for m in allm)
    sys_src = "session" if any(m["role"] == "system" and m["text"].strip() for m in msgs) else \
        "gateway raw" if w["system"] else None
    tools_src = "gateway raw" if w["tools"] else "session" if info.get("session_tools") else None
    tool_names = sorted({c[1] for s in segs for m in s["msgs"] for c in m["tool_calls"] if c[1]})
    reasoning_text = sum(1 for m in allm if m["role"] == "assistant" and m["reasoning"].strip())
    reasoning_enc = sum(1 for m in allm if m["role"] == "assistant" and m["reasoning_encrypted"])
    res = jload(trial / "result.json") or {}
    ar = res.get("agent_result") or {}
    tok = "gateway totals" if (w.get("totals") or {}).get("requests") else \
        "result.json" if ar.get("n_input_tokens") is not None else "pi model-requests" if w.get("pi_requests") else None

    def st(ok, src, ref=False):
        return {"status": "kept" if ok else ("reference-only" if ref else "lost"), "source": src}

    req = {
        "system_prompt": st(bool(sys_src), sys_src),
        "tool_declarations": st(bool(tools_src), tools_src, ref=n_calls > 0) if n_calls or tools_src else
        {"status": "n/a", "source": None},
        "user_text": st(any(m["role"] == "user" and m["text"].strip() for m in msgs), src),
        "image_bytes": {"status": "kept" if not img["lost"] else
                        ("reference-only" if img["kept"] + img["via_gateway"] + img["via_conversation_db"] else "lost"),
                        "source": ", ".join(x for x, n in (("record", img["kept"]), ("gateway raw", img["via_gateway"]),
                                                           ("conversation db", img["via_conversation_db"])) if n)
                        or None, **img},
        "assistant_text": st(any(m["role"] == "assistant" and (m["text"].strip() or m["tool_calls"]) for m in msgs), src),
        "reasoning": {"status": "kept" if reasoning_text else ("encrypted-only" if reasoning_enc else "none"),
                      "turns_with_text": reasoning_text, "turns_encrypted_only": reasoning_enc, "source": src},
        "tool_calls_results": {"status": "kept" if n_calls and not orphans else ("n/a" if not n_calls else "broken"),
                               "calls": n_calls, "orphan_results": orphans, "source": src},
        "sidechains": {"status": "separate" if subs else "none", "rows": len(subs),
                       "unlinked": sum(1 for s in subs if not s.get("linked")),
                       "gateway_agent_ids": len(w["agent_ids"])},
        "retries": {"status": "identifiable" if w["present"] or (trial / "gateway" / "usage.jsonl").exists()
                    or w.get("pi_requests") else "not recorded",
                    "count": w["retries"]},
        "token_usage": st(bool(tok), tok),
    }
    fails, warns = [], []
    if not main:
        fails.append("no main context could be rebuilt from the record")
    else:
        if not any(m["role"] == "assistant" for m in msgs):
            fails.append("no assistant turn")
        if req["user_text"]["status"] != "kept":
            fails.append("no user turn")
    if req["system_prompt"]["status"] != "kept":
        fails.append("system prompt not recoverable (no session copy, no gateway raw capture)")
    if n_calls and req["tool_declarations"]["status"] != "kept":
        fails.append(f"tool declarations not recoverable: only the {len(tool_names)} called tool name(s), no schemas "
                     "(no gateway raw capture, none in the harness log)")
    if orphans:
        fails.append(f"{orphans} tool result(s) answer no earlier call")
    if img["lost"]:
        fails.append(f"{img['lost']} of {img['total']} image(s) have no bytes in the record ({'; '.join(img['lost_examples'])})")
    for c in ctx_missing:
        fails.append(f"{c['kind']} context {c['context']}: {c['image_reads_without_bytes']} image read(s) whose result has "
                     "no image bytes (harness log nor gateway raw capture)")
    if img["via_conversation_db"]:
        warns.append(f"{img['via_conversation_db']} antigravity image(s) only in antigravity-conversation.db (the last stored "
                     "prompt), not in agy-media/: run collect_agent_media.sh agy")
    wire_only = sum(1 for s in segs for m in s["msgs"] for k, _ in m["images"] if k == "wire")
    if wire_only:
        warns.append(f"{wire_only} tool-result image(s) only in the gateway raw capture, not in the harness log "
                     "(a converter must take them from there by tool call id)")
        if harness in ("dsh", "deepseek-harness") and img["via_gateway"]:
            warns.append("dsh re-encodes a large image before sending it: the version the model saw may be in the gateway raw "
                         "capture under another sha256; the original is only in dsh's attachment store (collect_agent_media.sh dsh)")
    if req["reasoning"]["status"] == "encrypted-only":
        warns.append("reasoning kept only encrypted (codex: run with reasoning_summary=detailed)")
    if not tok:
        warns.append("no token usage")
    if req["sidechains"]["unlinked"]:
        warns.append(f"{req['sidechains']['unlinked']} sub-agent row(s) without a parent tool call link")
    if not w["present"]:
        warns.append("no gateway raw capture (GATEWAY=1 keeps one as the backstop record)")
    session_imgs = sum(len(m["images"]) for m in allm)
    if w["image_shas"] and not session_imgs:
        warns.append(f"the harness log shows no image but the model got {len(w['image_shas'])} (rebuild them from the gateway raw capture)")
    out = {"schema": "efe.sharerua_check.v1", "trial": trial.name, "harness": harness, "source": src,
           "rows": {"main_windows": sum(s.get("windows", 1) for s in main), "main_files": len(main), "subagents": len(subs)},
           "gateway": {"raw": w["present"], "requests": w["requests"], "images": len(w["image_shas"]), "statuses": w["statuses"]},
           "requirements": req, "ok": not fails, "fail": fails, "warn": warns}
    if converter is not None:
        out["converter"] = run_converter(converter, trial, harness)
        if not out["converter"].get("ok"):
            out["ok"] = False
            fails.append(f"converter: {out['converter'].get('error') or 'no rows'}")
    return out


def run_converter(conv, trial: pathlib.Path, harness: str) -> dict:
    """The ShareRUA conversion's own conv.convert_trial on this trial, frames into a temporary dir."""
    r = jload(trial / "result.json") or {}
    meta = {"agent": {"dsh": "deepseek-harness"}.get(harness, harness), "run": trial.parent.name, "trial": trial.name,
            "task": (r.get("task_name") or "").split("/")[-1], "benchmark": None, "model": (r.get("agent_info") or {}).get("model_info", {}).get("name") if isinstance((r.get("agent_info") or {}).get("model_info"), dict) else None}
    o = {"hk": "check", "suite": "check", "meta": meta}
    try:
        with tempfile.TemporaryDirectory() as td:
            rows, inf = conv.convert_trial(o, str(trial), td, None, 0)
        n_img = sum(1 for row in rows for m in row["messages"] if isinstance(m.get("content"), list)
                    for b in m["content"] if isinstance(b, dict) and b.get("type") == "image")
        return {"ok": bool(rows) and not inf.get("ds_missing"), "rows": len(rows), "images": n_img,
                **{k: inf[k] for k in ("ds_missing", "sub_unlinked", "windows") if k in inf}}
    except Exception as exc:  # noqa: BLE001 -- reported, never raised
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}


def trials_under(p: pathlib.Path):
    if (p / "result.json").is_file() and (p / "agent").is_dir():
        yield p
        return
    for r in sorted(p.rglob("result.json")):
        if (r.parent / "agent").is_dir() and "_superseded" not in r.parts:
            yield r.parent


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+", type=pathlib.Path)
    ap.add_argument("--write", action="store_true", help="write <trial>/sharerua_check.json")
    ap.add_argument("--json", action="store_true", help="print each report as one JSON line")
    ap.add_argument("--quiet", action="store_true", help="print failing trials and the tally only")
    ap.add_argument("--converter", type=pathlib.Path, help="the ShareRUA conversion's conv.py: run it on every trial too")
    a = ap.parse_args()
    conv = None
    if a.converter:
        import importlib.util
        spec = importlib.util.spec_from_file_location("sharerua_conv", a.converter)
        conv = importlib.util.module_from_spec(spec)
        sys.path.insert(0, str(a.converter.resolve().parent))
        spec.loader.exec_module(conv)
    n = bad = 0
    for p in a.paths:
        for t in trials_under(p):
            n += 1
            rep = check_trial(t, conv)
            bad += not rep["ok"]
            if a.write:
                tmp = t / "sharerua_check.json.tmp"
                tmp.write_text(json.dumps(rep, indent=1, default=sorted) + "\n")
                os.replace(tmp, t / "sharerua_check.json")
            if a.json:
                print(json.dumps(rep, default=sorted))
            elif not a.quiet or not rep["ok"]:
                print(f"{'OK  ' if rep['ok'] else 'FAIL'} {t}  [{rep['harness']}] " + "; ".join(rep["fail"] + [f"warn: {x}" for x in rep["warn"]]))
    print(f"{n - bad}/{n} trial(s) rebuild into ShareRUA rows", file=sys.stderr if a.json else sys.stdout)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
