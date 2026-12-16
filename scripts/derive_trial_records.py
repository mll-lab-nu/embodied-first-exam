#!/usr/bin/env python3
"""derive_trial_records.py: the per-call, per-context and per-trial records of one finished trial, derived after the
fact from what the trial keeps (docs/protocol/running.md "Agent logs"). Runner-side tool; stdlib only.

A trial keeps its verbatim record: the harness's native logs under agent/ (Claude Code's session jsonl with
<session>/subagents/agent-*.jsonl, agent-*.meta.json and tool-results/; Codex's rollout-*.jsonl, child threads included;
dsh's and pi's sessions; Harbor's trajectory.json) and the usage gateway's raw capture, gateway/raw.jsonl.xz: the exact
request and response body of every model call (system prompt, tools, thinking signatures, encrypted reasoning, the
context after a compaction). Everything else is derived from those, by this script, when a dataset is exported
(ShareRUA, ATIF, TRL, RL); nothing derived is stored in the trial, so there is one copy of each byte.

    scripts/derive_trial_records.py <trial dir> --out <dir> [--inline]

writes
  calls.jsonl     one line per model call (gateway raw capture): call_id (= the raw log's n), seq, ts, status, model,
                  provider_format (anthropic | openai_responses | openai_chat | gemini), context_id (Claude Code:
                  x-claude-code-agent-id, else "main"; others: the harness's session header), request_class, request
                  params (model, effort / thinking config, max tokens, tool count), usage, retry flags; the request and
                  response bodies themselves with --inline, else raw_ref = n (rawlog.py cat <trial>/gateway -n <n>)
  contexts.jsonl  one line per agent context (main, sub-agent, child thread): context_id, parent_context_id,
                  spawn_tool_call_id, depth, agent_type, model, spawn_prompt, return_content (as the parent saw it),
                  compaction windows (window_index, summary, pre_tokens), source file
  trial.json      task, harness, model, outcome (verdict / reward / success), timings, infra-failure flags
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "usage_gateway"))
sys.path.insert(0, str(HERE))
import rawlog  # noqa: E402
import gateway  # noqa: E402  (usage parsing only: parse_body, normalize)
from check_sharerua_recoverable import detect, jl, jload  # noqa: E402


def fmt_of(path: str, host: str) -> str:
    p = path.split("?")[0]
    if p.endswith("/messages") or p.endswith("/count_tokens"):
        return "anthropic"
    if "/responses" in p:
        return "openai_responses"
    if p.endswith("/chat/completions"):
        return "openai_chat"
    if "googleapis.com" in host or "GenerateContent" in p or ":generateContent" in p:
        return "gemini"
    return "other"


def text(c) -> str:
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(text(x.get("text") if isinstance(x, dict) and "text" in x else x.get("content") if isinstance(x, dict)
                              else x) for x in c if x is not None)
    return "" if c is None else json.dumps(c)


def calls(trial: pathlib.Path, inline: bool):
    g = trial / "gateway"
    log = rawlog.log_of(g) if g.is_dir() else None
    if log is None:
        return
    usage = {r.get("raw"): r for r in jl(g / "usage.jsonl") if r.get("raw")}
    for seq, rec in enumerate(rawlog.read(log)):
        q, resp = rec.get("request") or {}, rec.get("response") or {}
        u = usage.get(rec["n"], {})
        h = {k.lower(): v for k, v in (q.get("headers") or {}).items()}
        try:
            body = json.loads(q.get("body") or "")
        except ValueError:
            body = None
        b = body if isinstance(body, dict) else {}
        tools = list(b.get("tools") or []) + [t for it in b.get("input") or [] if isinstance(it, dict)
                                               for t in it.get("tools") or []]
        ctx = h.get("x-claude-code-agent-id") or (u.get("session") or {}).get("session_id") or \
            (u.get("session") or {}).get("conversation_id") or "main"
        if not u.get("usage") and isinstance(resp.get("body"), str):       # usage.jsonl not at hand: the response itself
            acc: dict = {}
            gateway.parse_body(resp["body"].encode("utf-8", "replace"), acc)
            u = {**u, "usage": gateway.normalize(acc.get("raw") or {}) or None, "model": u.get("model") or acc.get("model")}
        out = {"call_id": rec["n"], "seq": seq, "ts": u.get("ts"), "status": resp.get("status"),
               "model": u.get("model") or b.get("model"), "provider_format": fmt_of(q.get("path") or "", q.get("host") or ""),
               "context_id": ctx, "request_class": h.get("x-claude-code-request-class"),
               "params": {k: b[k] for k in ("model", "reasoning", "thinking", "max_tokens", "max_output_tokens",
                                            "temperature", "generationConfig", "reasoning_effort") if k in b},
               "n_tools": len(tools), "usage": u.get("usage"),
               "retry": bool(u.get("retried") or u.get("upstream_failure") or resp.get("status") in (429, 529, 500, 502, 503, 504))}
        if inline:
            out["request"] = body if body is not None else q.get("body")
            out["response"] = resp.get("body")
        else:
            out["raw_ref"] = rec["n"]
        yield out


def contexts_claude(agent: pathlib.Path):
    found, spawn_owner, returns = [], {}, {}
    for f in sorted(agent.glob("sessions/projects/*/*.jsonl")) + sorted(agent.glob("sessions/projects/*/*/subagents/*.jsonl")):
        sub = f.parent.name == "subagents"
        cid = f.stem.replace("agent-", "") if sub else f.stem
        windows, first_user, model = [{"window_index": 0}], None, None
        for r in jl(f):
            if not sub and r.get("isSidechain"):
                continue
            if r.get("type") == "system" and r.get("subtype") == "compact_boundary":
                cm = r.get("compactMetadata") or {}
                windows.append({"window_index": len(windows), "pre_tokens": cm.get("preTokens"), "trigger": cm.get("trigger"),
                                "summary": None})
            m = r.get("message") if isinstance(r.get("message"), dict) else {}
            if r.get("isCompactSummary") and windows[-1].get("summary") is None:
                windows[-1]["summary"] = text(m.get("content"))
            if r.get("type") == "user" and first_user is None and not r.get("isCompactSummary"):
                first_user = text(m.get("content"))
            if r.get("type") == "assistant":
                model = model or m.get("model")
                for b in m.get("content") or []:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        spawn_owner[b.get("id")] = cid
            for b in m.get("content") or [] if isinstance(m.get("content"), list) else []:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    returns[b.get("tool_use_id")] = text(b.get("content"))
        meta = jload(f.with_suffix(".meta.json")) or {} if sub else {}
        found.append({"context_id": cid, "role": "subagent" if sub else "main", "agent_type": meta.get("agentType"),
                      "spawn_tool_call_id": meta.get("toolUseId"), "model": model, "spawn_prompt": first_user if sub else None,
                      "windows": windows, "source": str(f.relative_to(agent))})
    by = {c["context_id"]: c for c in found}
    for c in found:
        p = spawn_owner.get(c["spawn_tool_call_id"]) if c["spawn_tool_call_id"] else None
        c["parent_context_id"] = p
        c["return_content"] = returns.get(c["spawn_tool_call_id"]) if c["spawn_tool_call_id"] else None
    for c in found:
        d, p = 0, c
        while p.get("parent_context_id") and d < 16:
            d, p = d + 1, by.get(p["parent_context_id"], {})
        c["depth"] = d
    return found


def contexts_codex(agent: pathlib.Path):
    out = []
    for f in sorted(agent.glob("sessions/**/rollout-*.jsonl")):
        c = {"context_id": f.stem, "role": "main", "parent_context_id": None, "depth": 0, "windows": [{"window_index": 0}],
             "model": None, "source": str(f.relative_to(agent)), "spawn_tool_call_id": None, "spawn_prompt": None,
             "return_content": None, "agent_type": None}
        for r in jl(f):
            t, p = r.get("type"), r.get("payload") or {}
            if t == "session_meta":
                c["context_id"] = p.get("id") or c["context_id"]
                src = p.get("source") if isinstance(p.get("source"), dict) else {}
                sub = (src.get("subagent") or {}) if isinstance(src.get("subagent"), dict) else {}
                spawn = sub.get("thread_spawn") or {}
                c["parent_context_id"] = p.get("parent_thread_id") or spawn.get("parent_thread_id")
                c["depth"] = p.get("depth") or spawn.get("depth") or (1 if c["parent_context_id"] else 0)
                c["role"] = "subagent" if c["parent_context_id"] else "main"
                c["agent_type"] = spawn.get("agent_role") or p.get("agent_role")
            elif t == "turn_context":
                c["model"] = c["model"] or p.get("model")
            elif t == "compacted":
                c["windows"].append({"window_index": len(c["windows"]), "summary": p.get("message"),
                                     "replacement_items": len(p.get("replacement_history") or [])})
        out.append(c)
    return out


def contexts_other(agent: pathlib.Path, harness: str):
    srcs = sorted(agent.glob("dsh-sessions/**/session.v*.jsonl")) or sorted(agent.glob("pi-embodied/sessions/*.jsonl")) \
        or ([agent / "trajectory.json"] if (agent / "trajectory.json").is_file() else [])
    return [{"context_id": f.parent.name if f.name.startswith("session.v") else f.stem, "role": "main" if i == 0 else "unknown",
             "parent_context_id": None, "depth": 0, "windows": [{"window_index": 0}], "source": str(f.relative_to(agent)),
             "harness": harness} for i, f in enumerate(srcs)]


def trial_record(trial: pathlib.Path, harness: str) -> dict:
    r = jload(trial / "result.json") or {}
    rw = jload(trial / "verifier" / "reward.json") or {}
    ai = r.get("agent_info") or {}
    ex = (r.get("exception_info") or {}).get("exception_type")
    vr = (r.get("verifier_result") or {}).get("rewards") or {}
    return {"trial": trial.name, "task": (r.get("task_name") or "").split("/")[-1], "harness": harness,
            "harness_version": ai.get("version"), "model": (ai.get("model_info") or {}).get("name") if isinstance(ai.get("model_info"), dict) else None,
            "outcome": {"reward": vr.get("reward", rw.get("reward")), "rewards": {k: v for k, v in vr.items() if isinstance(v, (int, float, bool))},
                        "exception_type": ex,
                        "infra_failure": bool((trial.parent / "gateway_down.json").exists() or (ex and "Verifier" in ex))},
            "timing": {k: r.get(k) for k in ("started_at", "finished_at")},
            "agent_execution": r.get("agent_execution"), "tokens": {k: (r.get("agent_result") or {}).get(k)
                                                                     for k in ("n_input_tokens", "n_cache_tokens", "n_output_tokens")},
            "gateway_totals": jload(trial / "gateway" / "totals.json")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("trial", type=pathlib.Path)
    ap.add_argument("--out", type=pathlib.Path, required=True)
    ap.add_argument("--inline", action="store_true", help="put each call's request and response bodies into calls.jsonl")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    harness = detect(a.trial)
    agent = a.trial / "agent"
    n = 0
    with open(a.out / "calls.jsonl", "w") as f:
        for c in calls(a.trial, a.inline):
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
            n += 1
    ctx = contexts_claude(agent) if harness == "claude-code" else contexts_codex(agent) if harness == "codex" \
        else contexts_other(agent, harness)
    for c in ctx:
        c["sibling_count"] = sum(1 for x in ctx if x.get("parent_context_id") == c.get("parent_context_id")
                                 and x.get("role") == c.get("role")) - 1
    with open(a.out / "contexts.jsonl", "w") as f:
        for c in ctx:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    (a.out / "trial.json").write_text(json.dumps(trial_record(a.trial, harness), indent=1) + "\n")
    print(f"{a.trial.name}: {n} calls, {len(ctx)} contexts -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
