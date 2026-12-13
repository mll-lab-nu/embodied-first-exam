"""Tests for the gateway's Gemini provider (api_paths.json "gemini", provider_tool_keys; gateway.py usage and query
redaction): Harbor's native antigravity-cli with GEMINI_API_KEY and GOOGLE_GEMINI_BASE_URL pointed at the gateway.

    python3 scripts/usage_gateway/tests/test_gemini.py     # stdlib only
"""
from __future__ import annotations

import json
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import gateway  # noqa: E402

gateway.PROVIDERS[:] = gateway.load_paths()
G = "generativelanguage.googleapis.com"


def ok(method: str, path: str) -> bool:
    return gateway.path_allowed(gateway.provider_of(G, False), method, path)


class Paths(unittest.TestCase):
    def test_model_calls(self):
        for m, p in (("POST", "/v1beta/models/gemini-3.5-pro:streamGenerateContent?alt=sse"),
                     ("POST", "/v1beta/models/gemini-3-flash:generateContent"),
                     ("POST", "/v1beta/models/gemini-3-flash:countTokens"),
                     ("GET", "/v1beta/models"), ("GET", "/v1beta/models/gemini-3-flash")):
            self.assertTrue(ok(m, p), (m, p))

    def test_everything_else_is_refused(self):
        for m, p in (("POST", "/v1beta/files"), ("POST", "/upload/v1beta/files"), ("POST", "/v1beta/cachedContents"),
                     ("POST", "/v1beta/models/gemini-3-flash:embedContent"),
                     ("POST", "/v1beta/models/gemini-3-flash:generateContent/x"),
                     ("POST", "/v1beta/tunedModels/x:generateContent"), ("POST", "/v1beta/models/a/b:generateContent"),
                     ("POST", "/v1beta/models/%2e%2e:generateContent")):
            self.assertFalse(ok(m, p), (m, p))

    def test_colon_does_not_open_other_providers(self):
        self.assertFalse(gateway.path_allowed(gateway.provider_of("api.anthropic.com", False), "POST", "/v1/messages:x"))


class Tools(unittest.TestCase):
    def body(self, **kw) -> str:
        return json.dumps({"contents": [{"role": "user", "parts": [{"text": "hi"}]}], **kw})

    def test_function_declarations_are_the_agents(self):
        self.assertEqual(gateway.server_tools(self.body(tools=[{"functionDeclarations": [{"name": "run_command"}]}])), [])

    def test_provider_tools_are_refused(self):
        for k in ("googleSearch", "codeExecution", "urlContext", "google_search_retrieval", "fileSearch"):
            self.assertEqual(gateway.server_tools(self.body(tools=[{"functionDeclarations": []}, {k: {}}])), [k])

    def test_anthropic_custom_tools_still_pass(self):
        self.assertEqual(gateway.server_tools(json.dumps({"tools": [{"name": "Bash", "input_schema": {}}]})), [])

    def test_remote_file_data_and_cached_content(self):
        b = {"contents": [{"role": "user", "parts": [{"fileData": {"fileUri": "https://x.example/a.png"}}]}]}
        self.assertEqual(gateway.server_tools(json.dumps(b)), ["url_source"])
        b = {"contents": [{"role": "user", "parts": [{"inlineData": {"mimeType": "image/png", "data": "AAAA"}}]}]}
        self.assertEqual(gateway.server_tools(json.dumps(b)), [])
        self.assertEqual(gateway.server_tools(self.body(cachedContent="cachedContents/1")), ["cachedContent"])


class Usage(unittest.TestCase):
    U = {"promptTokenCount": 1000, "cachedContentTokenCount": 600, "candidatesTokenCount": 50, "thoughtsTokenCount": 30}

    def test_sse(self):
        acc: dict = {}
        body = b"".join(b"data: " + json.dumps({"candidates": [], "usageMetadata": u, "modelVersion": "gemini-3-flash"}).encode()
                        + b"\r\n\r\n" for u in ({"promptTokenCount": 1000}, self.U))
        gateway.parse_body(body, acc)
        self.assertEqual(acc["model"], "gemini-3-flash")
        self.assertEqual(gateway.normalize(acc["raw"]), {"input": 1000, "cached": 600, "output": 80})

    def test_json_array_stream(self):
        acc: dict = {}
        gateway.parse_body(json.dumps([{"candidates": []}, {"usageMetadata": self.U}]).encode(), acc)
        self.assertEqual(gateway.normalize(acc["raw"])["output"], 80)


class Query(unittest.TestCase):
    def test_key_is_not_recorded(self):
        self.assertEqual(gateway.redact_query("/v1beta/models/m:generateContent?alt=sse&key=AIzaSECRET"),
                         "/v1beta/models/m:generateContent?alt=sse&key=[removed]")
        self.assertEqual(gateway.redact_query("/v1/messages?beta=true"), "/v1/messages?beta=true")


if __name__ == "__main__":
    unittest.main()
