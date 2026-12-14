"""Tests for scripts/check_sharerua_recoverable.py, scripts/derive_trial_records.py and scripts/collect_agent_media.sh on
small synthetic trial records (one per harness shape).

    python3 scripts/tests/test_check_sharerua.py     # stdlib only (collect_agent_media.sh: sh + coreutils)
"""
from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

S = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(S))
sys.path.insert(0, str(S / "usage_gateway"))
import check_sharerua_recoverable as C  # noqa: E402
import rawlog  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 400
B64 = base64.b64encode(PNG).decode()
SHA = hashlib.sha256(PNG).hexdigest()


def jsonl(p: pathlib.Path, rows) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))


def trial(root: pathlib.Path, name="t__1") -> pathlib.Path:
    t = root / "job" / name
    (t / "agent").mkdir(parents=True)
    (t / "result.json").write_text(json.dumps({"task_name": "x-standard", "agent_result": {"n_input_tokens": 10}}))
    return t


def raw(t: pathlib.Path, bodies) -> None:
    (t / "gateway").mkdir(exist_ok=True)
    w = rawlog.Writer(t / "gateway" / rawlog.NAME)
    for b, hdr in bodies:
        w.append({"request": {"method": "POST", "host": "api.anthropic.com", "path": "/v1/messages", "headers": hdr,
                              "body": json.dumps(b, separators=(",", ":"))}, "response": {"status": 200, "headers": {}, "body": ""}})


def claude(t: pathlib.Path, sub=True) -> None:
    d = t / "agent" / "sessions" / "projects" / "-app"
    img = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": B64}}
    jsonl(d / "s1.jsonl", [
        {"type": "user", "uuid": "u1", "message": {"role": "user", "content": "do the task"}},
        {"type": "assistant", "uuid": "a1", "message": {"id": "m1", "content": [
            {"type": "thinking", "thinking": "plan"}, {"type": "tool_use", "id": "c1", "name": "Read", "input": {}},
            {"type": "tool_use", "id": "c2", "name": "Task", "input": {"subagent_type": "x"}}]}},
        {"type": "user", "uuid": "u2", "message": {"content": [{"type": "tool_result", "tool_use_id": "c1", "content": [img]}]}},
        {"type": "user", "uuid": "u3", "toolUseResult": {"agentId": "ab"},
         "message": {"content": [{"type": "tool_result", "tool_use_id": "c2", "content": "done"}]}},
        {"type": "assistant", "uuid": "a2", "message": {"id": "m2", "content": [{"type": "text", "text": "finished"}]}}])
    if sub:
        jsonl(d / "s1" / "subagents" / "agent-ab.jsonl", [
            {"type": "user", "uuid": "su", "isSidechain": True, "message": {"content": "look"}},
            {"type": "assistant", "uuid": "sa", "isSidechain": True, "message": {"id": "m9", "content": [{"type": "text", "text": "ok"}]}}])
        (d / "s1" / "subagents" / "agent-ab.meta.json").write_text(json.dumps({"toolUseId": "c2", "agentType": "x"}))


class Check(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def test_claude_needs_the_gateway_for_system_and_tools(self):
        t = trial(self.root)
        claude(t)
        r = C.check_trial(t)
        self.assertFalse(r["ok"])
        self.assertTrue(any("system prompt" in f for f in r["fail"]))
        self.assertEqual(r["requirements"]["image_bytes"]["kept"], 1)
        self.assertEqual(r["rows"]["subagents"], 1)
        self.assertEqual(r["requirements"]["sidechains"]["unlinked"], 0)
        raw(t, [({"system": [{"type": "text", "text": "You are"}], "tools": [{"name": "Read", "input_schema": {}}],
                  "messages": [{"role": "user", "content": [{"type": "image", "source": {"type": "base64", "data": B64}}]}]}, {})])
        r = C.check_trial(t)
        self.assertTrue(r["ok"], r["fail"])
        self.assertEqual(r["requirements"]["system_prompt"]["source"], "gateway raw")
        self.assertEqual(r["gateway"]["images"], 1)

    def test_orphan_tool_result_fails(self):
        t = trial(self.root)
        jsonl(t / "agent" / "sessions" / "2026" / "rollout-1.jsonl", [
            {"type": "session_meta", "payload": {"base_instructions": {"text": "sys"}, "cli_version": "0.1"}},
            {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "go"}]}},
            {"type": "response_item", "payload": {"type": "reasoning", "encrypted_content": "zz", "summary": []}},
            {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "hi"}]}},
            {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "nope", "output": "x"}}])
        r = C.check_trial(t)
        self.assertEqual(r["harness"], "codex")
        self.assertTrue(any("answer no earlier call" in f for f in r["fail"]))
        self.assertEqual(r["requirements"]["reasoning"]["status"], "encrypted-only")

    def test_agy_images_need_the_media_dir(self):
        t = trial(self.root)
        ref = "/root/.gemini/antigravity-cli/brain/c0ffee/.tempmediaStorage/media_1.jpg"
        (t / "agent" / "trajectory.json").write_text(json.dumps({"agent": {"tool_definitions": [{"name": "view_file"}]}, "steps": [
            {"source": "system", "message": "sys"}, {"source": "user", "message": "task"},
            {"source": "agent", "message": "", "tool_calls": [{"tool_call_id": "k1", "function_name": "view_file"}],
             "observation": {"results": [{"source_call_id": "k1", "content": f"viewed {ref}"}]}}]}))
        (t / "agent" / "antigravity-cli.trajectory.jsonl").write_text(json.dumps({"content": ref}) + "\n")
        r = C.check_trial(t)
        self.assertEqual(r["harness"], "antigravity-cli")
        self.assertEqual(r["requirements"]["image_bytes"]["lost"], 1)
        m = t / "agent" / "agy-media"
        m.mkdir()
        (m / f"{SHA}.jpg").write_bytes(PNG)
        (m / "index.tsv").write_text(f"{ref}\t{SHA}\t{len(PNG)}\t{SHA}.jpg\n")
        r = C.check_trial(t)
        self.assertTrue(r["ok"], r["fail"])

    def test_dsh_attachments_from_store_or_wire(self):
        t = trial(self.root)
        (t / "agent" / "trajectory.json").write_text(json.dumps({"steps": [
            {"source": "system", "message": "sys"}, {"source": "user", "message": "task"},
            {"source": "agent", "message": "", "tool_calls": [{"tool_call_id": "r1", "function_name": "read_image"}],
             "observation": {"results": [{"source_call_id": "r1", "content": "image"}]}}]}))
        jsonl(t / "agent" / "dsh-sessions" / "--app--" / "s" / "session.v4.jsonl", [
            {"type": "tool/result", "data": {"message": {"toolCallId": "r1", "content": [
                {"type": "image", "attachment": {"attachmentId": f"sha256:{SHA}"}}]}}}])
        r = C.check_trial(t)
        self.assertEqual(r["requirements"]["image_bytes"]["lost"], 1)
        raw(t, [({"messages": [{"role": "system", "content": "sys"}, {"role": "tool", "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{B64}"}}]}],
            "tools": [{"type": "function", "function": {"name": "read_image"}}]}, {})])
        r = C.check_trial(t)
        self.assertTrue(r["ok"], r["fail"])
        self.assertEqual(r["requirements"]["image_bytes"]["via_gateway"], 1)

    def test_subagent_image_read_without_bytes_names_the_context(self):
        t = trial(self.root)
        claude(t, sub=False)
        d = t / "agent" / "sessions" / "projects" / "-app"
        jsonl(d / "s1" / "subagents" / "agent-ab.jsonl", [
            {"type": "user", "uuid": "su", "isSidechain": True, "message": {"content": "look at the camera"}},
            {"type": "assistant", "uuid": "sa", "isSidechain": True, "message": {"id": "m9", "content": [
                {"type": "tool_use", "id": "s1", "name": "Read", "input": {"file_path": "/app/work/cam.png"}},
                {"type": "tool_use", "id": "s2", "name": "Read", "input": {"file_path": "/app/missing.png"}}]}},
            {"type": "user", "uuid": "sr", "isSidechain": True, "message": {"content": [
                {"type": "tool_result", "tool_use_id": "s1", "content": "[image]"},
                {"type": "tool_result", "tool_use_id": "s2", "content": "<tool_use_error>File does not exist.</tool_use_error>"}]}},
            {"type": "assistant", "uuid": "sb", "isSidechain": True, "message": {"id": "m10", "content": [{"type": "text", "text": "red cube"}]}}])
        (d / "s1" / "subagents" / "agent-ab.meta.json").write_text(json.dumps({"toolUseId": "c2", "agentType": "x"}))
        hdr = {"x-claude-code-agent-id": "ab"}
        body = {"system": [{"type": "text", "text": "You are"}], "tools": [{"name": "Read", "input_schema": {}}], "messages": []}
        raw(t, [(body, {})])
        r = C.check_trial(t)
        self.assertFalse(r["ok"])
        miss = r["requirements"]["image_bytes"]["contexts_missing"]
        self.assertEqual([(m["kind"], m["image_reads_without_bytes"]) for m in miss], [("sub", 1)])   # the error result is not counted
        self.assertTrue(any("agent-ab.jsonl" in f and "image read" in f for f in r["fail"]), r["fail"])
        # the gateway capture of the sub-agent's request carries the bytes under the same tool_use_id: recoverable
        (t / "gateway" / rawlog.NAME).unlink()
        sub_req = dict(body, messages=[{"role": "user", "content": [{"type": "tool_result", "tool_use_id": "s1", "content": [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": B64}}]}]}])
        raw(t, [(body, {}), (sub_req, hdr)])
        r = C.check_trial(t)
        self.assertTrue(r["ok"], r["fail"])
        self.assertEqual(r["requirements"]["image_bytes"]["via_gateway"], 1)
        self.assertTrue(any("only in the gateway raw capture" in x for x in r["warn"]), r["warn"])

    def test_codex_view_image_without_bytes_fails(self):
        t = trial(self.root)
        jsonl(t / "agent" / "sessions" / "2026" / "rollout-1.jsonl", [
            {"type": "session_meta", "payload": {"base_instructions": {"text": "sys"}, "cli_version": "0.1"}},
            {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "go"}]}},
            {"type": "response_item", "payload": {"type": "function_call", "call_id": "v1", "name": "view_image",
                                                  "arguments": json.dumps({"path": "/app/out/frame.jpg"})}},
            {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "v1", "output": "attached"}},
            {"type": "compacted", "payload": {"replacement_history": []}},
            {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "hi"}]}}])
        raw(t, [({"instructions": "sys", "tools": [{"type": "function", "name": "view_image"}], "input": []}, {})])
        r = C.check_trial(t)
        self.assertFalse(r["ok"])
        self.assertEqual(r["requirements"]["image_bytes"]["contexts_missing"][0]["image_reads_without_bytes"], 1)
        (t / "gateway" / rawlog.NAME).unlink()
        raw(t, [({"instructions": "sys", "tools": [{"type": "function", "name": "view_image"}], "input": [
            {"type": "function_call_output", "call_id": "v1", "output": [
                {"type": "input_image", "image_url": f"data:image/png;base64,{B64}"}]}]}, {})])
        r = C.check_trial(t)
        self.assertTrue(r["ok"], r["fail"])
        self.assertEqual(r["requirements"]["image_bytes"]["via_gateway"], 1)

    def test_agy_images_from_the_conversation_db(self):
        import sqlite3
        t = trial(self.root)
        ref = "/root/.gemini/antigravity-cli/brain/c0ffee/.tempmediaStorage/media_1.jpg"
        ref2 = "/root/.gemini/antigravity-cli/brain/c0ffee/.tempmediaStorage/media_2.jpg"
        (t / "agent" / "trajectory.json").write_text(json.dumps({"agent": {"tool_definitions": [{"name": "view_file"}]}, "steps": [
            {"source": "system", "message": "sys"}, {"source": "user", "message": "task"},
            {"source": "agent", "message": "", "tool_calls": [{"tool_call_id": "k1", "function_name": "view_file"}],
             "observation": {"results": [{"source_call_id": "k1", "content": "file content"}]}}]}))
        (t / "agent" / "antigravity-cli.trajectory.jsonl").write_text(
            json.dumps({"step_index": 1, "media": [{"mime_type": "image/jpeg", "uri": ref}]}) + "\n" +
            json.dumps({"step_index": 2, "media": [{"mime_type": "image/jpeg", "uri": ref2}]}) + "\n")
        path = ref.encode()
        part = b"\n\nimage/jpeg*" + bytes([len(path)]) + path + b"\x12" + bytes([len(PNG) & 0x7F | 0x80, len(PNG) >> 7]) + PNG
        con = sqlite3.connect(str(t / "agent" / "antigravity-conversation.db"))
        con.execute("create table gen_metadata (idx integer, data blob, size integer)")
        con.execute("insert into gen_metadata values (0, ?, ?)", (b"\x12\x04prompt" + part, len(part)))
        con.commit()
        con.close()
        r = C.check_trial(t)
        ib = r["requirements"]["image_bytes"]
        self.assertEqual((ib["via_conversation_db"], ib["lost"]), (1, 1))      # media_2 was not in the stored prompt
        self.assertFalse(r["ok"])
        self.assertTrue(any("antigravity-conversation.db" in x for x in r["warn"]))

    def test_derive_records(self):
        t = trial(self.root)
        claude(t)
        raw(t, [({"system": "s", "tools": [], "messages": []}, {"x-claude-code-agent-id": "ab"})])
        out = self.root / "out"
        subprocess.run([sys.executable, str(S / "derive_trial_records.py"), str(t), "--out", str(out)], check=True,
                       capture_output=True)
        ctx = [json.loads(x) for x in (out / "contexts.jsonl").read_text().splitlines()]
        sub = [c for c in ctx if c["role"] == "subagent"][0]
        self.assertEqual((sub["parent_context_id"], sub["spawn_tool_call_id"], sub["depth"], sub["return_content"]),
                         ("s1", "c2", 1, "done"))
        call = json.loads((out / "calls.jsonl").read_text().splitlines()[0])
        self.assertEqual((call["context_id"], call["provider_format"], call["raw_ref"]), ("ab", "anthropic", 1))


class Collect(unittest.TestCase):
    def test_dedup_and_index(self):
        with tempfile.TemporaryDirectory() as td:
            d = pathlib.Path(td)
            for c in ("c1", "c2"):
                (d / "home" / "brain" / c / ".tempmediaStorage").mkdir(parents=True)
                (d / "home" / "brain" / c / ".tempmediaStorage" / "a.png").write_bytes(PNG)
            subprocess.run(["sh", str(S / "collect_agent_media.sh"), "agy", str(d / "out"), "--home", str(d / "home")], check=True)
            idx = (d / "out" / "index.tsv").read_text().splitlines()
            self.assertEqual(len(idx), 2)
            self.assertEqual(sorted(p.name for p in (d / "out").iterdir()), sorted(["index.tsv", f"{SHA}.png"]))


if __name__ == "__main__":
    unittest.main()
