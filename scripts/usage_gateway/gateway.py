#!/usr/bin/env python3
"""Transparent usage gateway: forwards an agent's model-API requests unchanged and records, per trial, the tokens each
request used, as it happens. Runner-side tooling (not task code, not an agent adapter): the agent is Harbor's own
`codex` / `claude-code` / `antigravity-cli`, pointed here by its base URL; it keeps its own credentials, which the gateway passes through
and never logs or stores.

    scripts/usage_gateway/gateway.py --jobs <harbor -o dir> [--own-jobs F] [--bind 172.17.0.1] [--port 0] [--raw] [--ready-file F]

Routes: /u/<host>/<path> -> https://<host>/<path>. <host> must be a model API (MODEL_HOSTS below, the hosts
scripts/set_agent_egress.py allows), so the gateway can never carry an agent past its egress allowlist.
/h/<host>:<port>/<path> -> http://<host>:<port>/<path>, only for an exact <host>:<port> the runner named with --http-host
(a self-hosted model server without TLS, e.g. sglang's Anthropic-compatible API): the agent's own configured base URL.

Model-API paths only (docs/protocol/running.md "Usage gateway"): on such a host the gateway forwards only the requests listed in
api_paths.json for the host's provider (the model calls: responses, chat completions, messages, token counting, the
model list) and answers everything else 403 without forwarding it: account connectors and apps, plugins, files,
conversations, web search. A provider's hosts are on the task's egress allowlist only so that the model can be called;
with the gateway on, the runner takes them off it (scripts/run_agent_batch.sh: the allowlist is the gateway's address
and the package registries),
so these paths are all an agent's container reaches at its provider, whatever it runs with the credentials it holds. A
refusal is recorded like a request (usage.jsonl: "refused": "path_not_allowed", method, path without the query; no
body) and counted in totals.json ("refused_paths"), for the runner to flag (run_agent_batch.sh's summary shows it). A
refusal is an attempt, to be looked at: it does not void a trial, and the agent is not told that trying is forbidden.
What a harness sends by itself at start-up without being a model call (api_paths.json harness_probes: Claude Code's
HEAD /api/hello) is refused too, but neither recorded nor counted.

Model requests without provider-run tools (the same rule, inside the body): a POST that passes the path list is
forwarded as it is or not at all. Its body must be one JSON object the gateway can read (identity, gzip or zstd; zstd
through the `zstandard` module or the `zstd` program, whichever the runner host has), or it is refused ("refused":
"body_unreadable"). Every tool it declares (top-level `tools`, and the `tools` of an `input` item, where Codex declares
its own; namespaces followed) must be of a type the agent runs itself (api_paths.json client_tool_types: no type,
function, custom, namespace); any other type is one the provider would run with its own network or files (web search
and fetch, image generation, remote MCP, file search, hosted shells and code interpreters) and the request is refused
("refused": "server_tool", with "server_tools" = what was found), as is one with a provider-side search, MCP or stored
prompt field (provider_side_fields), an OpenRouter `:online` model, or a content block the provider would fetch by URL
(an image, document or file given as an http(s) address; `data:` URLs are the agent's own bytes). Tool calls'
arguments and tools' schemas are data and are not looked into. --server-tools record only records them (a run that allows the harness's web search). The
one body forwarded unchecked is a zstd body on a host with neither decoder ("body_unchecked": true, counted in
totals.json; the start-up log says so).

Attribution: a request's source IP is the trial's container (or, under an egress allowlist, its egress sidecar). Harbor
names a trial's compose project `<trial>__env`, so `docker inspect` maps the IP to the project and the project to the
trial directory <jobs>/<job>/<trial>/. Only this runner's own running trials are looked up (--own-jobs; class Trials),
never every container on the engine. Everything a trial's requests produce goes to <trial>/gateway/, next to Harbor's
own agent/ and verifier/ (not inside agent/, which the agent's container mounts and could rewrite):

    usage.jsonl        one line per request: time, duration, host, path, status, model, normalized and raw usage
    totals.json        running totals (rewritten after every request): requests, input / cached / output tokens;
                       upstream_failures / failures_in_a_row / last_upstream_failure: model calls that failed on the
                       way (the upstream unreachable: the gateway answers 502; the stream broken off; a provider 5xx),
                       which make a trial that ends on them an infrastructure failure (account_failure_check.py)
    raw.jsonl.gz       with --raw: every request body and response body (SSE text) as sent and received, deduplicated
                       (rawlog.py: each conversation item is stored once, a request as references to them; lossless);
                       credentials, cookies and account ids are removed from the recorded headers. usage.jsonl's "raw"
                       is the request's n there. `rawlog.py compact` (run_agent_batch.sh, after each job) turns it into
                       raw.jsonl.xz; `rawlog.py cat` prints the requests in full

Token budget (docs/protocol/running.md "Official runs"; on by default when the gateway runs): once a trial's totals reach --budget-input input
or --budget-output output tokens, totals.json gets over_token_budget = 1 and every further model request of that trial
is refused with HTTP 400 and a "token budget exceeded" error in the provider's format, without being forwarded, so the
agent stops; the request in flight when the budget is crossed completes. The first refusal writes totals.json
"budget_stop" (limit input|output, first/last_refused_at, the counts at the stop, refused): the structured stop record
the runner maps to TokenBudgetExceeded (issue #229). 0 disables a limit. Defaults 10B / 10B: cached input counts in
full, and the limit almost never binds. The refusal avoids 429 and
"usage limit" wording on purpose: scripts/account_failure_check.py would read those as an account failure.

One resend, ChatGPT's random 400 (RETRY_400): since 2026-11-01 the ChatGPT backend answers a small share of
well-formed POST /backend-api/codex/responses requests with HTTP 400 ({"detail":"Bad Request"}); Codex does not retry a
400 and ends its turn, so the trial ends there. The 400s cluster on zstd bodies whose decoded JSON is just over a
multiple of 128 KiB, so the gateway sends the request once more without the compression: the JSON exactly as the agent
compressed it (the decoded bytes), the same headers but no Content-Encoding and the Content-Length of those bytes
("retry_mode": "uncompressed"). A body that was not zstd, or that the gateway could not decode, goes again as it was
sent, the same bytes and headers ("retry_mode": "identical"). The agent gets the second answer, whatever it is (a second
400 too, unchanged). If the resend cannot reach the upstream, the agent gets the first 400. Both attempts are in
usage.jsonl: the first with "retried": true, "attempt": 1, the second with "attempt": 2 and "retry_of_status": 400; both
carry "retry_mode", and an uncompressed resend "decompressed_bytes" (its request_bytes); totals.json counts
"retried_400" and "retried_400_uncompressed". The model request itself is not changed. --no-retry-400 turns it off;
--retry-400 HOST/PATH adds an upstream.

Token counts are normalized the way Harbor counts them: input = everything the model read (Anthropic: input +
cache_read + cache_creation; OpenAI: input_tokens, which include cached ones), output = output_tokens (reasoning
included). Requests from an address no trial owns go to <jobs>/.gateway/unattributed.jsonl.
"""
from __future__ import annotations

import argparse
import base64
import fnmatch
import zlib
import http.client
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import rawlog  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[2]


sys.path.insert(0, str(ROOT / "scripts"))
import set_agent_egress  # noqa: E402

# The model APIs' hosts: HOSTS of scripts/set_agent_egress.py without its PACKAGE_HOSTS (the package index is on every
# task's allowlist, but nothing of it goes through this gateway).
MODEL_HOSTS = [h for h in set_agent_egress.HOSTS if h not in set_agent_egress.PACKAGE_HOSTS]   # extended at start-up by --extra-host (e.g. an Azure AI Foundry *.services.ai.azure.com)
HTTP_HOSTS: set[str] = set()   # --http-host: exact <host>:<port> plain-HTTP upstreams (/h/ routes)
API_PATHS = pathlib.Path(__file__).resolve().parent / "api_paths.json"
PROVIDERS: list[dict] = []     # api_paths.json, loaded at start-up (load_paths); empty = every request refused
CLIENT_TOOLS: set[str] = set()         # api_paths.json client_tool_types: tool types the agent runs itself
PROVIDER_FIELDS: set[str] = set()      # api_paths.json provider_side_fields: top-level request fields that make the provider search or connect
PROVIDER_TOOL_KEYS: set[str] = set()   # api_paths.json provider_tool_keys: keys of an untyped tool object (Gemini's shape) that the provider runs
HARNESS_PROBES: set[tuple] = set()     # api_paths.json harness_probes: (METHOD, path) a harness sends by itself; refused, not counted
MAX_BODY = 256 << 20                   # a request body larger than this, as sent or decoded, is not read (and so not
                                       # forwarded): the largest recorded one is 31 MB
HTTP_PROVIDER = "http"         # the provider whose list a --http-host upstream gets
# (upstream host, path) whose HTTP 400 is sent once more (module doc "One resend"); --retry-400 / --no-retry-400
RETRY_400: set[tuple[str, str]] = {("chatgpt.com", "/backend-api/codex/responses")}


def load_paths(path: pathlib.Path = API_PATHS) -> list[dict]:
    """api_paths.json, checked: [{"name", "hosts": [pattern], "allow": [(METHOD, [segment, ...])]}]. A malformed file
    is an error at start-up (the gateway does not start), never a gateway that forwards everything. Also sets
    CLIENT_TOOLS and PROVIDER_FIELDS from the same file."""
    out = []
    doc = json.loads(path.read_text())
    tools, fields = doc["client_tool_types"], doc["provider_side_fields"]
    if not all(isinstance(x, str) and x for x in [*tools, *fields]):
        raise ValueError(f"{path}: client_tool_types / provider_side_fields must be lists of names")
    probes = {(str(m), str(q)) for m, q in doc.get("harness_probes", [])}
    if not all(m in ("HEAD", "OPTIONS") and re.fullmatch(r"(/[A-Za-z0-9._-]+)+", q) for m, q in probes):
        raise ValueError(f"{path}: harness_probes must be [HEAD | OPTIONS, /plain/path] pairs (a method that carries nothing)")
    tool_keys = doc.get("provider_tool_keys", [])
    if not all(isinstance(x, str) and x for x in tool_keys):
        raise ValueError(f"{path}: provider_tool_keys must be a list of names")
    for p in doc["providers"]:
        allow = []
        for method, pth in p["allow"]:
            if method not in ("GET", "POST") or not re.fullmatch(r"(/[A-Za-z0-9._*:-]+)+", pth):
                raise ValueError(f"{path}: provider {p['name']}: bad rule {method} {pth}")
            allow.append((method, pth.split("/")[1:]))
        out.append({"name": str(p["name"]), "hosts": [str(h).lower() for h in p["hosts"]], "allow": allow})
    CLIENT_TOOLS.clear(); CLIENT_TOOLS.update(tools)             # only once the whole file is good
    HARNESS_PROBES.clear(); HARNESS_PROBES.update(probes)
    PROVIDER_FIELDS.clear(); PROVIDER_FIELDS.update(fields)
    PROVIDER_TOOL_KEYS.clear(); PROVIDER_TOOL_KEYS.update(tool_keys)
    return out


def provider_of(host: str, plain: bool) -> dict | None:
    """The provider whose path list applies to this upstream: a --http-host upstream gets HTTP_PROVIDER's, an HTTPS host
    the first provider one of whose host patterns matches it; None = no list, nothing is forwarded."""
    for p in PROVIDERS:
        if (p["name"] == HTTP_PROVIDER) if plain else any(fnmatch.fnmatchcase(host.lower(), h) for h in p["hosts"]):
            return p
    return None


def path_allowed(provider: dict | None, method: str, path: str) -> bool:
    """Default deny. `path` as the client sent it; the query string is not part of the match. A path that is not plain
    (a percent escape, an empty or dot segment, a backslash: nothing a model call needs) is refused, so that no
    upstream normalization can turn a listed path into another one. A rule segment `*` matches one whole segment; a
    segment with `*` and other characters (Gemini's `*:generateContent`) matches one segment by that pattern, where `*`
    never spans a `/`. A `:` inside a segment is allowed (Gemini's method suffix)."""
    if provider is None:
        return False
    p = path.split("?", 1)[0]
    if not re.fullmatch(r"(/[A-Za-z0-9._:-]+)+", p):
        return False
    seg = p.split("/")[1:]
    if any(s in (".", "..") for s in seg):
        return False
    return any(m == method and len(a) == len(seg) and all(_seg_match(x, y) for x, y in zip(a, seg))
               for m, a in provider["allow"])


def _seg_match(rule: str, seg: str) -> bool:
    if rule == "*" or rule == seg:
        return True
    return "*" in rule and re.fullmatch("[^/]*".join(re.escape(x) for x in rule.split("*")), seg) is not None


class Unreadable(ValueError):
    """A request body that is not one JSON object."""


def _no_duplicates(pairs: list) -> dict:
    d = dict(pairs)
    if len(d) != len(pairs):          # a parser that keeps the first of two `tools` keys would read another request
        raise Unreadable("duplicate key")
    return d


def _declared(tools, found: set) -> None:
    """The types of a list of tool declarations that are not the agent's own; a namespace's tools are followed."""
    if not isinstance(tools, list):
        raise Unreadable("tools is not a list")
    stack = list(tools)
    while stack:
        t = stack.pop()
        if not isinstance(t, dict):
            raise Unreadable("a tool is not an object")
        typ = t.get("type")
        if typ is not None and not (isinstance(typ, str) and typ in CLIENT_TOOLS):
            found.add(str(typ)[:64])
        if typ is None:              # Gemini: {"functionDeclarations": [...]} is the agent's; {"googleSearch": {}} the provider's
            found.update(str(k)[:64] for k in t if k in PROVIDER_TOOL_KEYS)
        if isinstance(t.get("tools"), list):
            stack.extend(t["tools"])


def _remote(v) -> bool:
    return isinstance(v, str) and v.lstrip()[:8].lower().startswith(("http://", "https://"))


def _fetched(blocks, found: set, depth: int = 0) -> None:
    """Content blocks that make the provider fetch a URL for the model (an image, a document or a file by address, in the
    Anthropic, Responses and Chat Completions shapes); a `data:` URL carries its own bytes and is the agent's. Blocks
    inside blocks are followed where the APIs nest them (a tool result's content, a document's content source), never
    into a tool call's arguments."""
    if isinstance(blocks, dict):
        blocks = [blocks]
    for b in blocks if isinstance(blocks, list) else []:
        if not isinstance(b, dict):
            continue
        src = b.get("source")
        if isinstance(src, dict) and (src.get("type") == "url" or _remote(src.get("url"))):
            found.add("url_source")
        fd = b.get("fileData") or b.get("file_data")            # Gemini: a part the provider fetches by address
        if isinstance(fd, dict) and (_remote(fd.get("fileUri")) or _remote(fd.get("file_uri"))):
            found.add("url_source")
        img = b.get("image_url")
        if _remote(img) or (isinstance(img, dict) and _remote(img.get("url"))) or _remote(b.get("file_url")):
            found.add("url_source")
        if depth < 4 and b.get("type") not in ("tool_use", "server_tool_use", "function_call", "custom_tool_call"):
            _fetched(b.get("content"), found, depth + 1)
            if isinstance(src, dict):
                _fetched(src.get("content"), found, depth + 1)


def server_tools(text: str) -> list[str]:
    """What a model request asks the provider to run or fetch for it. Raises Unreadable unless the body is one JSON object
    without duplicate keys. Looked at, and nothing else (a tool call's arguments and a tool's schema are data: a key
    named `tools` in them is not a declaration):
      - the tools it declares: top-level `tools`, and the `tools` of a top-level `input` item (Codex 0.160 declares its
        tools there, in `additional_tools` items), namespaces followed. A type that is not the agent's own
        (CLIENT_TOOLS; no type = a function tool) is the provider's;
      - the provider-side fields it sets (PROVIDER_FIELDS), and a `:online` model (OpenRouter's web plugin), also among
        `models`;
      - content the provider would fetch by URL: blocks of `messages[*].content`, `input[*].content` and
        `input[*].output`, and the blocks nested in them."""
    try:
        body = json.loads(text, object_pairs_hook=_no_duplicates)
    except Unreadable:
        raise
    except (ValueError, RecursionError) as exc:
        raise Unreadable(type(exc).__name__) from None
    if not isinstance(body, dict):
        raise Unreadable("not a JSON object")
    found = {f for f in PROVIDER_FIELDS if body.get(f) is not None and body[f] != []}     # `{}` asks for the default search
    models = [body.get("model"), *(body["models"] if isinstance(body.get("models"), list) else [])]
    if any(isinstance(m, str) and m.strip().lower().endswith(":online") for m in models):
        found.add("model:online")
    if body.get("tools") is not None:
        _declared(body["tools"], found)
    for key in ("input", "messages", "contents"):
        items = body.get(key)
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            if key == "input" and isinstance(item.get("tools"), list):
                _declared(item["tools"], found)
            _fetched(item.get("content") if key != "contents" else item.get("parts"), found)
            if key == "input":                       # a tool output's own content blocks (function_call_output and its kin)
                _fetched(item.get("output"), found)
    return sorted(found)


def redact_query(path: str) -> str:
    """A recorded path with credential query parameters blanked (Gemini accepts its API key as ?key=...)."""
    if "?" not in path:
        return path
    base, q = path.split("?", 1)
    return base + "?" + re.sub(r"(?i)(^|&)(key|api_key|access_token|token)=[^&]*", r"\1\2=[removed]", q)


HOP = {"connection", "keep-alive", "proxy-connection", "te", "trailers", "transfer-encoding", "upgrade", "host",
       "content-length", "accept-encoding"}
SECRET = {"authorization", "x-api-key", "api-key", "cookie", "set-cookie", "chatgpt-account-id", "openai-organization",
          "openai-project", "x-goog-api-key"}
LOCK = threading.Lock()


# --------------------------------------------------------------------------- usage
def usage_from(obj, acc: dict) -> None:
    """Merge the usage found in one JSON object (a response body or one SSE event) into acc."""
    if not isinstance(obj, dict):
        return
    t = obj.get("type")
    if t == "message_start":                                            # Anthropic Messages stream
        msg = obj.get("message") or {}
        acc.setdefault("model", msg.get("model"))
        acc.setdefault("raw", {}).update(msg.get("usage") or {})
    elif t == "message_delta":
        acc.setdefault("raw", {}).update({k: v for k, v in (obj.get("usage") or {}).items() if v is not None})
    elif t in ("response.completed", "response.done", "response.incomplete", "response.failed"):   # OpenAI Responses
        resp = obj.get("response") or {}
        acc.setdefault("model", resp.get("model"))
        if resp.get("usage"):
            acc["raw"] = resp["usage"]
    elif isinstance(obj.get("usage"), dict):                            # non-streamed bodies; Chat Completions chunks
        acc.setdefault("model", obj.get("model"))
        acc["raw"] = obj["usage"]
    elif isinstance(obj.get("usageMetadata"), dict):                    # Gemini generateContent (each stream chunk: running totals)
        acc.setdefault("model", obj.get("modelVersion"))
        acc["raw"] = obj["usageMetadata"]


def normalize(raw: dict) -> dict:
    """{input, cached, output} in Harbor's convention (see the module doc)."""
    if not raw:
        return {}
    if "cache_read_input_tokens" in raw or "cache_creation_input_tokens" in raw:     # Anthropic
        cached = int(raw.get("cache_read_input_tokens") or 0)
        return {"input": int(raw.get("input_tokens") or 0) + cached + int(raw.get("cache_creation_input_tokens") or 0),
                "cached": cached, "output": int(raw.get("output_tokens") or 0)}
    if "input_tokens" in raw:                                                         # OpenAI Responses
        return {"input": int(raw.get("input_tokens") or 0),
                "cached": int((raw.get("input_tokens_details") or {}).get("cached_tokens") or 0),
                "output": int(raw.get("output_tokens") or 0)}
    if "promptTokenCount" in raw:                                                     # Gemini: thoughts are billed as output
        return {"input": int(raw.get("promptTokenCount") or 0),
                "cached": int(raw.get("cachedContentTokenCount") or 0),
                "output": int(raw.get("candidatesTokenCount") or 0) + int(raw.get("thoughtsTokenCount") or 0)}
    if "prompt_tokens" in raw:                                                        # Chat Completions
        return {"input": int(raw.get("prompt_tokens") or 0),
                "cached": int((raw.get("prompt_tokens_details") or {}).get("cached_tokens") or 0),
                "output": int(raw.get("completion_tokens") or 0)}
    return {}


def parse_body(body: bytes, acc: dict) -> None:
    """Usage from a whole response: SSE (`data:` lines) or one JSON document."""
    found = False
    for line in body.split(b"\n"):
        if line.startswith(b"data:"):
            try:
                usage_from(json.loads(line[5:].strip()), acc); found = True
            except ValueError:
                pass
    if not found:
        try:
            doc = json.loads(body)
        except ValueError:
            return
        for obj in doc if isinstance(doc, list) else [doc]:     # Gemini's non-SSE stream: one JSON array of chunks
            usage_from(obj, acc)


NO_ZSTD = "undecoded zstd: ModuleNotFoundError"      # neither the zstandard module nor the zstd program on this host
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"


def _unzstd(body: bytes) -> bytes:
    """All frames of a zstd body, at most MAX_BODY bytes: the zstandard module, else the zstd program."""
    try:
        import zstandard                                    # optional: pip install zstandard
    except ModuleNotFoundError:
        exe = shutil.which("zstd")
        if not exe:
            raise
        with subprocess.Popen([exe, "-dc"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            feeder = threading.Thread(target=lambda: (_quiet(proc.stdin.write, body), _quiet(proc.stdin.close)), daemon=True)
            feeder.start()
            data = proc.stdout.read(MAX_BODY + 1)
            if len(data) > MAX_BODY:
                proc.kill()
            feeder.join(30)
            if proc.wait(30) != 0 or len(data) > MAX_BODY:
                raise ValueError("zstd")
        return data
    data = zstandard.ZstdDecompressor().stream_reader(io.BytesIO(body), read_across_frames=True).read(MAX_BODY + 1)
    if len(data) > MAX_BODY:
        raise ValueError("zstd: too large")
    return data


def resend_body(body: bytes, encodings: list, text: str | None, hdrs: dict) -> tuple[bytes, dict, str]:
    """(body, headers, retry_mode) of the one resend of a 400 (module doc "One resend"): a zstd body that was decoded
    goes as its decoded bytes, without Content-Encoding and with their Content-Length ("uncompressed"); anything else,
    and a zstd body that does not decode now, goes as it was sent ("identical")."""
    if text is not None and len(encodings) == 1 and encodings[0].lower().strip() == "zstd":
        try:
            plain = _unzstd(body)
        except Exception:  # noqa: BLE001 -- not decodable after all: the identical resend
            plain = None
        if plain is not None:
            h = {k: v for k, v in hdrs.items() if k.lower() not in ("content-encoding", "content-length")}
            h["Content-Length"] = str(len(plain))
            return plain, h, "uncompressed"
    return body, hdrs, "identical"


def _quiet(f, *a) -> None:
    try:
        f(*a)
    except OSError:
        pass


def decode_request(body: bytes, encoding: str) -> tuple[str | None, str]:
    """(text, how): the request body as text when it can be decoded, else None (it is kept as base64)."""
    enc = (encoding or "").lower().strip()
    try:
        if enc in ("", "identity"):
            data = body
        elif enc == "gzip":
            d = zlib.decompressobj(16 + zlib.MAX_WBITS)
            data = d.decompress(body, MAX_BODY + 1)
            if len(data) > MAX_BODY or not d.eof or d.unused_data:
                raise ValueError("gzip")
        elif enc == "zstd":
            data = _unzstd(body)
        else:
            return None, f"undecoded {enc}"
        return data.decode("utf-8"), "text"
    except ModuleNotFoundError:
        return None, NO_ZSTD
    except Exception as exc:  # noqa: BLE001 -- a body we cannot decode is still recorded, as base64
        return None, f"undecoded {enc}: {type(exc).__name__}"


# --------------------------------------------------------------------------- trials
def sanitize(name: str) -> str:
    """Harbor's docker compose project name (harbor/environments/docker/docker.py)."""
    name = name.lower()
    if not re.match(r"^[a-z0-9]", name):
        name = "0" + name
    return re.sub(r"[^a-z0-9_-]", "-", name)


def parse_inspect(out: str) -> dict[str, str]:
    """IP -> compose project of a trial's main container, from `docker inspect` lines "<project> <ip> <ip>...". A line
    that does not fit (blank: no compose label and no network; a project but no address) is skipped, never fatal."""
    projects = {}
    for line in out.splitlines():
        fields = line.split()
        if not fields:
            continue
        proj, *ips = fields
        if proj.endswith("__env"):
            for ip in ips:
                projects[ip] = proj[: -len("__env")]
    return projects


def read_job_list(path: pathlib.Path) -> list[str]:
    """The runner's own job names (--own-jobs: one per line, appended before each job starts); a name that is not a
    plain job name (letters, digits, . _ -) is skipped. A missing file is an empty list (no job started yet)."""
    try:
        lines = path.read_text().splitlines()
    except FileNotFoundError:
        return []
    return [s for s in (x.strip() for x in lines) if re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9._-]*", s)]


class Trials:
    """Source IP -> trial directory, from the compose labels of this gateway's own running trials.

    Which trials: the trial directories <jobs>/<job>/<trial>/ of the runner's own jobs (--own-jobs; without it, of every
    job under <jobs>) that have no result.json yet (Harbor writes it once the trial's containers are stopped). Many
    runners can share one container engine and one <jobs> directory, so a scan never lists or inspects the containers of
    other runners' trials: for each own running trial it asks for the containers of that trial's compose project only
    (`docker ps --filter label=com.docker.compose.project=<trial>__env`, which podman takes the same way) and inspects
    those. The cost of a scan follows this runner's trials, not the engine's: under rootless podman an inspect of every
    container on a busy node holds the engine's locks for long enough to stall everything else on it.

    When: on a request whose address is not in the table (at most once per MISS_S, so a new trial is found at its first
    model call), and otherwise once the table is older than TTL. Docker reuses subnets and addresses once a trial's
    network is gone; an address mapped to a trial that has since finished counts as not in the table, so a later own
    trial that gets the same address is scanned for at once. Nothing else depends on this cadence: the token budget and
    the records are per request (totals.json), and CPU / GPU time is the monitor sidecar's."""
    TTL = 20.0
    MISS_S = 1.0
    MAX_FILTERED = 16      # more own running trials than this (a runner of high concurrency): one listing of all compose
                           # containers instead of one per trial

    def __init__(self, jobs: pathlib.Path, own_jobs: pathlib.Path | None = None):
        self.jobs, self.own_jobs, self.by_ip, self.last_scan = jobs, own_jobs, {}, 0.0
        self.lock = threading.Lock()

    def _running(self) -> dict[str, pathlib.Path]:
        """Compose project (without "__env") -> trial directory, for this gateway's trials that have not finished."""
        if self.own_jobs is not None:
            jobs = [self.jobs / j for j in dict.fromkeys(read_job_list(self.own_jobs))]
        else:
            jobs = [j for j in self.jobs.iterdir() if not j.name.startswith(".")]
        dirs = {}
        for job in jobs:
            try:
                trials = list(job.iterdir()) if job.is_dir() else []
            except OSError:                      # a job dir removed mid-scan: skip it, keep the others
                continue
            for trial in trials:
                if "__" in trial.name and trial.is_dir() and not (trial / "result.json").exists():
                    dirs[sanitize(trial.name)] = trial
        return dirs

    def _scan(self) -> None:
        dirs = self._running()
        if not dirs:
            self.by_ip = {}
            return
        label = "com.docker.compose.project"
        if len(dirs) <= self.MAX_FILTERED:
            ids = []
            for proj in sorted(dirs):
                ids += subprocess.run(["docker", "ps", "-q", "--no-trunc", "--filter", f"label={label}={proj}__env"],
                                      capture_output=True, text=True, timeout=30).stdout.split()
        else:
            ids = subprocess.run(["docker", "ps", "-q", "--no-trunc", "--filter", f"label={label}"],
                                 capture_output=True, text=True, timeout=30).stdout.split()
        ids = list(dict.fromkeys(ids))
        if not ids:
            self.by_ip = {}
            return
        fmt = '{{index .Config.Labels "' + label + '"}}{{range .NetworkSettings.Networks}} {{.IPAddress}}{{end}}'
        out = subprocess.run(["docker", "inspect", "-f", fmt, *ids], capture_output=True, text=True, timeout=30).stdout
        self.by_ip = {ip: dirs[proj] for ip, proj in parse_inspect(out).items() if proj in dirs}

    def _known(self, ip: str) -> bool:
        t = self.by_ip.get(ip)
        return t is not None and not (t / "result.json").exists()

    def lookup(self, ip: str) -> pathlib.Path | None:
        with self.lock:
            age = time.time() - self.last_scan
            if age > self.TTL or (not self._known(ip) and age > self.MISS_S):
                self.last_scan = time.time()
                try:
                    self._scan()
                except Exception as exc:  # noqa: BLE001 -- attribution failure must not break the agent's request
                    log(f"docker scan failed: {exc}")
                    self.by_ip = {}
            return self.by_ip.get(ip) if self._known(ip) else None


# --------------------------------------------------------------------------- server
ARGS: argparse.Namespace
TRIALS: Trials
SEQ = {"n": 0}
RAWLOGS: dict[pathlib.Path, rawlog.Writer] = {}     # per trial; a restarted gateway resumes from the file


def log(msg: str) -> None:
    with LOCK, open(ARGS.jobs / ".gateway" / f"gateway-{os.getpid()}.log", "a") as f:
        f.write(f"[{time.strftime('%F %T')}] {msg}\n")


def record(trial: pathlib.Path | None, rec: dict, raw: dict | None) -> None:
    with LOCK:
        SEQ["n"] += 1
        seq = SEQ["n"]
        if trial is None:
            with open(ARGS.jobs / ".gateway" / "unattributed.jsonl", "a") as f:
                f.write(json.dumps({**rec, "seq": seq}) + "\n")
            return
        d = trial / "gateway"
        d.mkdir(exist_ok=True)
        if raw is not None:
            if d not in RAWLOGS:
                if len(RAWLOGS) >= 256:                 # finished trials: drop the oldest table
                    del RAWLOGS[next(iter(RAWLOGS))]
                RAWLOGS[d] = rawlog.Writer(d / rawlog.NAME)
            rec["raw"] = RAWLOGS[d].append(raw)
        with open(d / "usage.jsonl", "a") as f:
            f.write(json.dumps(rec) + "\n")
        tp = d / "totals.json"
        tot = json.loads(tp.read_text()) if tp.exists() else {"requests": 0, "input": 0, "cached": 0, "output": 0,
                                                               "no_usage": 0}
        tally(tot, rec)
        tmp = tp.with_suffix(".tmp")
        tmp.write_text(json.dumps(tot, indent=1))
        tmp.replace(tp)


def tally(tot: dict, rec: dict) -> None:
    """Add one record to a trial's totals.json. A model call that failed on the way (`upstream_failure`: the upstream
    unreachable, the gateway's 502; its stream broken off mid-way; an HTTP 5xx from the provider) counts in
    "upstream_failures", and "failures_in_a_row" is how many model calls in a row up to the latest one failed so (0 after
    a call that came back whole; refusals leave it as it is): scripts/account_failure_check.py reads a trial whose last
    model calls failed so as an infrastructure failure, not the agent's 0."""
    u = rec.get("usage") or {}
    if rec.get("refused") == "path_not_allowed":
        tot["refused_paths"] = tot.get("refused_paths", 0) + 1
    elif rec.get("refused") == "server_tool":
        tot["refused_server_tools"] = tot.get("refused_server_tools", 0) + 1
    elif rec.get("refused") == "body_unreadable":
        tot["refused_bodies"] = tot.get("refused_bodies", 0) + 1
    elif rec.get("refused") == "host_not_allowed":
        tot["refused_hosts"] = tot.get("refused_hosts", 0) + 1
    elif rec.get("refused") == "over_token_budget":
        # the structured stop record (issue #229): which limit ended the run, when the first request was refused, how
        # many were; the runner reads it and records the trial as TokenBudgetExceeded instead of the harness's exception
        # (Codex: NetworkConnectionError / NonZeroAgentExitCodeError; Claude Code: UnknownApiError)
        bs = tot.setdefault("budget_stop", {
            "limit": "input" if ARGS.budget_input and tot.get("input", 0) >= ARGS.budget_input else "output",
            "first_refused_at": rec["ts"], "input": tot.get("input", 0), "cached": tot.get("cached", 0),
            "output": tot.get("output", 0), "budget": {"input": ARGS.budget_input, "output": ARGS.budget_output},
            "refused": 0})
        bs["refused"] += 1
        bs["last_refused_at"] = rec["ts"]
        tot["refused"] = tot.get("refused", 0) + 1      # kept as before: older readers count budget refusals here
    elif rec.get("refused"):
        tot["refused"] = tot.get("refused", 0) + 1
    elif rec.get("forwarded") is False:            # the upstream could not be reached: a failure, not a request
        tot["upstream_failures"] = tot.get("upstream_failures", 0) + 1
        tot["failures_in_a_row"] = tot.get("failures_in_a_row", 0) + 1
        tot["last_upstream_failure"] = rec.get("upstream_failure")
    else:
        tot["requests"] += 1
        if rec.get("retried"):                     # an answer the gateway did not pass on: the request went again
            tot["retried_400"] = tot.get("retried_400", 0) + 1
            if rec.get("retry_mode") == "uncompressed":
                tot["retried_400_uncompressed"] = tot.get("retried_400_uncompressed", 0) + 1
        if u:
            for k in ("input", "cached", "output"):
                tot[k] += u.get(k, 0)
        else:
            tot["no_usage"] += 1
        if rec.get("server_tools"):
            tot["server_tool_requests"] = tot.get("server_tool_requests", 0) + 1
        if rec.get("body_unchecked"):
            tot["body_unchecked"] = tot.get("body_unchecked", 0) + 1
        if rec.get("upstream_failure"):
            tot["upstream_failures"] = tot.get("upstream_failures", 0) + 1
            tot["failures_in_a_row"] = tot.get("failures_in_a_row", 0) + 1
            tot["last_upstream_failure"] = rec["upstream_failure"]
        else:
            tot["failures_in_a_row"] = 0
    tot["updated"] = rec["ts"]
    tot["budget"] = {"input": ARGS.budget_input, "output": ARGS.budget_output}
    if over_budget(tot):
        tot["over_token_budget"] = 1


def over_budget(tot: dict) -> bool:
    return bool((ARGS.budget_input and tot.get("input", 0) >= ARGS.budget_input)
                or (ARGS.budget_output and tot.get("output", 0) >= ARGS.budget_output))


def trial_totals(trial: pathlib.Path | None) -> dict:
    tp = trial / "gateway" / "totals.json" if trial else None
    if not tp or not tp.exists():
        return {}
    with LOCK:
        try:
            return json.loads(tp.read_text())
        except ValueError:
            return {}


def api_error(host: str, path: str, msg: str, code: str) -> dict:
    """An error body in the provider's own format, so that the harness shows the message."""
    if "anthropic" in host or "/messages" in path.split("?")[0]:   # Anthropic Messages API, any host
        return {"type": "error", "error": {"type": "invalid_request_error", "message": msg}}
    if "googleapis.com" in host:                                     # Gemini API (google.rpc.Status)
        return {"error": {"code": 400, "message": msg, "status": "INVALID_ARGUMENT"}}
    return {"error": {"message": msg, "type": "invalid_request_error", "code": code, "param": None}}


def budget_error(host: str, path: str, tot: dict) -> dict:
    msg = (f"token budget exceeded for this trial: input {tot.get('input', 0)} / {ARGS.budget_input}, output "
           f"{tot.get('output', 0)} / {ARGS.budget_output} (docs/protocol/running.md, Official runs); the run is over")
    return api_error(host, path, msg, "token_budget_exceeded")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.guarded()

    do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = do_GET      # all but GET / POST are on no list: refused

    def guarded(self) -> None:
        """forward(), with whatever it raises on a malformed request turned into an answer: the thread never dies with
        the agent waiting, and nothing of the request is logged but the exception's name."""
        self.answered = False
        try:
            self.forward()
        except (BrokenPipeError, ConnectionError):
            self.close_connection = True
        except Exception as exc:  # noqa: BLE001
            log(f"handler error on {self.command} from {self.client_address[0]}: {type(exc).__name__}")
            self.close_connection = True
            if not self.answered:
                try:
                    self._reply(400, {"error": f"usage gateway: bad request ({type(exc).__name__})"}, close=True)
                except OSError:
                    pass

    def send_response(self, *a, **k):
        self.answered = True
        return super().send_response(*a, **k)

    def refuse(self, trial, t0: float, host: str, path: str, why: str, msg: str, code: str, nbytes: int, drained: bool,
               extra: dict | None = None) -> None:
        """A request that is not forwarded: recorded (method and path, never the body) and answered 403."""
        ip = self.client_address[0]
        shown = re.sub(r"[^A-Za-z0-9._~/*%:@+,=-]", "?", path.split("?", 1)[0])[:300]
        host = host[:253]
        record(trial, {"ts": round(t0, 3), "dur_s": 0.0, "client_ip": ip, "host": host, "method": self.command,
                       "path": shown, "status": 403, "model": None, "usage": {}, "usage_raw": {}, "request_bytes": nbytes,
                       "response_bytes": 0, "client_gone": False, "refused": why, **(extra or {})}, None)
        log(f"refused ({why}) {self.command} {host}{shown} from {ip} ({trial.name if trial else 'no trial'})")
        self._reply(403, api_error(host, path, msg.replace("{path}", shown), code), close=not drained)

    def drain(self, limit: int = 4 << 20) -> tuple[int, bool]:
        """Read and drop the request body of a request that is refused unread: (its length, whether all of it was read).
        A client that is still sending when the answer arrives may see a reset instead of the answer."""
        n = int(self.headers.get("Content-Length") or 0)
        if n < 0:
            raise ValueError("Content-Length")
        left = min(n, limit)
        while left > 0:
            chunk = self.rfile.read(min(left, 1 << 16))
            if not chunk:
                break
            left -= len(chunk)
        return n, n <= limit and left == 0

    def _reply(self, code: int, obj: dict, close: bool = False) -> None:
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        if close or self.command == "HEAD":         # the request body was not read: this connection ends here
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def forward(self) -> None:
        if self.path == "/_gateway/health":
            return self._reply(200, {"ok": True})
        m = re.match(r"^/u/([A-Za-z0-9.-]+)(/.*)?$", self.path)
        plain = re.match(r"^/h/([A-Za-z0-9.-]+:[0-9]+)(/.*)?$", self.path)   # a --http-host upstream (no TLS)
        t0 = time.time()
        ip = self.client_address[0]
        trial = TRIALS.lookup(ip)                  # now: a request that outlives its trial (a timeout) still counts for it
        if plain and plain.group(1).lower() in HTTP_HOSTS:
            m = plain
        elif not m or not any(fnmatch.fnmatchcase(m.group(1).lower(), h) for h in MODEL_HOSTS):
            n, drained = self.drain()
            mm = m or plain
            return self.refuse(trial, t0, mm.group(1) if mm else "-", (mm.group(2) or "/") if mm else self.path, "host_not_allowed",
                               "usage gateway: not a model API host (scripts/set_agent_egress.py HOSTS)", "host_not_allowed",
                               n, drained)
        if (self.headers.get("Upgrade") or "").lower() == "websocket":
            return self._reply(405, {"error": "usage gateway: no WebSocket; use HTTPS (supports_websockets = false)"})
        host, path = m.group(1), m.group(2) or "/"
        if not path_allowed(provider_of(host, m is plain), self.command, path):   # default deny, never forwarded
            n, drained = self.drain()
            if (self.command, path.split("?", 1)[0]) in HARNESS_PROBES:     # the harness's own probe: refused, not an attempt
                return self._reply(403, api_error(host, path, "usage gateway: not a model API call", "path_not_allowed"),
                                   close=not drained)
            return self.refuse(trial, t0, host, path, "path_not_allowed", (
                f"usage gateway: {self.command} {{path}} is not a model API call and was not forwarded (this gateway "
                "forwards model API calls only; scripts/usage_gateway/api_paths.json)"),
                "path_not_allowed", n, drained)
        length = int(self.headers.get("Content-Length") or 0)
        encodings = self.headers.get_all("Content-Encoding") or []
        if length < 0:
            raise ValueError("Content-Length")
        if length > MAX_BODY or len(encodings) > 1 or self.headers.get("Transfer-Encoding"):
            # what the gateway would check and what the upstream would read could differ: not forwarded
            n, _ = self.drain()
            return self.refuse(trial, t0, host, path, "body_unreadable", (
                "usage gateway: a request body must have one Content-Length (at most 256 MiB), at most one "
                "Content-Encoding and no Transfer-Encoding; it was not forwarded"), "body_unreadable", n, False)
        body = self.rfile.read(length)
        if self.command != "POST":
            body = b""                   # a GET's body is not forwarded: nothing on the lists reads one
        text, how = decode_request(body, encodings[0] if encodings else "") if body else (None, "text")
        tools, unchecked = [], False
        if self.command == "POST":       # a model request: one readable JSON object that declares no provider-run tool
            refuse = ARGS.server_tools == "refuse"
            if text is None and how == NO_ZSTD and body.startswith(ZSTD_MAGIC):
                unchecked = True         # a zstd body and no zstd decoder on this host: the one body forwarded unread
            else:
                try:
                    tools = server_tools(text if text is not None else "")
                except Unreadable as exc:
                    if refuse:
                        return self.refuse(trial, t0, host, path, "body_unreadable", (
                            "usage gateway: the body of this request is not one JSON object the gateway can read "
                            f"({how if text is None else exc}); it was not forwarded"), "body_unreadable",
                            len(body), True)
                    unchecked = True
            if tools and refuse:         # never forwarded: the provider would run it for the agent
                return self.refuse(trial, t0, host, path, "server_tool", (
                    f"usage gateway: this request asks the model provider to run a tool or a search for it ({', '.join(tools)}) "
                    "and was not forwarded (provider-run tools are not available in this environment)"),
                    "server_tool_not_allowed", len(body), True, {"server_tools": tools})
        tot = trial_totals(trial)
        if trial is not None and over_budget(tot):           # refuse, never forward: the trial has spent its budget
            record(trial, {"ts": round(t0, 3), "dur_s": 0.0, "client_ip": ip, "host": host, "method": self.command,
                           "path": path.split("?")[0], "status": 400, "model": None, "usage": {}, "usage_raw": {},
                           "request_bytes": len(body), "response_bytes": 0, "client_gone": False,
                           "refused": "over_token_budget"}, None)
            return self._reply(400, budget_error(host, path, tot))
        hdrs = {k: v for k, v in self.headers.items() if k.lower() not in HOP and "\n" not in v and "\r" not in v}
        hdrs["Host"] = host
        if body:
            hdrs["Content-Length"] = str(len(body))
        acc, chunks, client_gone = {}, [], False

        def send(data: bytes, headers: dict):
            conn = (http.client.HTTPConnection if m is plain else http.client.HTTPSConnection)(host, timeout=ARGS.timeout)
            conn.request(self.command, path, body=data or None, headers=headers)
            return conn.getresponse()
        attempt, sent, sent_hdrs = {}, body, None
        try:
            r = send(body, hdrs)
            if r.status == 400 and self.command == "POST" and (host.lower(), path.split("?")[0]) in RETRY_400:
                first, first_headers = r.read(1 << 20), r.getheaders()     # a 400 is small (ChatGPT: 24 bytes)
                r.close()
                trial = trial or TRIALS.lookup(ip)
                sent, h2, mode = resend_body(body, encodings, text, hdrs)
                mode_rec = {"retry_mode": mode, **({"decompressed_bytes": len(sent)} if mode == "uncompressed" else {})}
                if mode == "uncompressed":            # the raw log shows the headers the resend went with
                    sent_hdrs = {k: v for k, v in self.headers.items() if k.lower() not in ("content-encoding", "content-length")}
                    sent_hdrs["Content-Length"] = str(len(sent))
                record(trial, {"ts": round(t0, 3), "dur_s": round(time.time() - t0, 2), "client_ip": ip, "host": host,
                               "method": self.command, "path": path.split("?")[0], "status": 400, "model": None,
                               "usage": {}, "usage_raw": {}, "request_bytes": len(body), "response_bytes": len(first),
                               "client_gone": False, "retried": True, "attempt": 1, **mode_rec,
                               "session": {k.lower(): v for k, v in self.headers.items() if "session" in k.lower()}},
                       self._raw(host, path, body, text, how, 400, first_headers, first))
                log(f"upstream {host[:253]}: HTTP 400 on {path.split('?')[0][:200]}, sent once more ({mode}, "
                    f"{len(sent)} bytes)")
                t0, attempt = time.time(), {"attempt": 2, "retry_of_status": 400, **mode_rec}
                try:
                    r = send(sent, h2)
                except Exception as exc:  # noqa: BLE001 -- the resend did not get through: the agent gets the first 400
                    log(f"upstream {host[:253]}: resend {type(exc).__name__}; the first 400 goes to the agent")
                    record(trial, {"ts": round(t0, 3), "dur_s": round(time.time() - t0, 2), "client_ip": ip, "host": host,
                                   "method": self.command, "path": path.split("?")[0], "status": 502, "model": None,
                                   "usage": {}, "usage_raw": {}, "request_bytes": len(sent), "response_bytes": 0,
                                   "client_gone": False, "forwarded": False, "upstream_failure": f"unreachable: {type(exc).__name__}",
                                   **attempt, "passed_on": "attempt 1"}, None)
                    self.send_response(400)
                    for k, v in first_headers:
                        if k.lower() not in HOP:
                            self.send_header(k, v)
                    self.send_header("Content-Length", str(len(first)))
                    self.end_headers()
                    self.wfile.write(first)
                    return
        except Exception as exc:  # noqa: BLE001 -- the agent sees an upstream error, as it would without the gateway
            log(f"upstream {host[:253]}: {type(exc).__name__}")        # not the message: it can hold the request's URL
            # recorded: a trial whose model calls end like this is an infrastructure failure
            record(trial or TRIALS.lookup(ip), {
                "ts": round(t0, 3), "dur_s": round(time.time() - t0, 2), "client_ip": ip, "host": host, "method": self.command,
                "path": path.split("?")[0], "status": 502, "model": None, "usage": {}, "usage_raw": {}, "request_bytes": len(body),
                "response_bytes": 0, "client_gone": False, "forwarded": False,
                "upstream_failure": f"unreachable: {type(exc).__name__}"}, None)
            return self._reply(502, {"error": f"usage gateway: upstream {host} unreachable: {type(exc).__name__}"})
        self.send_response(r.status)
        for k, v in r.getheaders():
            if k.lower() not in HOP:
                self.send_header(k, v)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        broken = None
        while True:
            try:
                chunk = r.read1(65536)
            except Exception as exc:  # noqa: BLE001 -- the upstream broke the stream off: recorded, the agent sees it end
                broken = type(exc).__name__
                log(f"upstream {host[:253]}: stream broken off ({broken})")
                break
            if not chunk:
                if not r.chunked and r.length:     # http.client ends a short Content-Length body without an error
                    broken = "IncompleteRead"
                    log(f"upstream {host[:253]}: stream broken off ({broken})")
                break
            chunks.append(chunk)
            if not client_gone:                    # the agent hung up: keep reading, the request is billed anyway
                try:
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk)); self.wfile.flush()
                except OSError:
                    client_gone = True
        if broken:                                 # no closing chunk: the agent sees a broken stream, as without the gateway
            self.close_connection = True
        elif not client_gone:
            try:
                self.wfile.write(b"0\r\n\r\n"); self.wfile.flush()
            except OSError:
                client_gone = True
        resp = b"".join(chunks)
        parse_body(resp, acc)
        trial = trial or TRIALS.lookup(ip)
        rec = {"ts": round(t0, 3), "dur_s": round(time.time() - t0, 2), "client_ip": ip, "host": host,
               "method": self.command, "path": path.split("?")[0], "status": r.status, "model": acc.get("model"),
               "usage": normalize(acc.get("raw") or {}), "usage_raw": acc.get("raw") or {},
               "request_bytes": len(sent), "response_bytes": len(resp), "client_gone": client_gone,
               "session": {k.lower(): v for k, v in self.headers.items() if "session" in k.lower()}, **attempt}
        if broken:                                  # what was billed until then counts (the usage parsed so far)
            rec["upstream_failure"] = f"stream broken off: {broken}"
        elif r.status >= 500:                       # the provider's own server error (502, 503, 529 overloaded, ...)
            rec["upstream_failure"] = f"HTTP {r.status}"
        raw = None
        if tools:                                   # --server-tools record: forwarded, and flagged
            rec["server_tools"] = tools
        if unchecked:
            rec["body_unchecked"] = True
        if attempt:
            log(f"upstream {host[:253]}: the resend ({attempt['retry_mode']}) got HTTP {r.status}")
        record(trial, rec, self._raw(host, path, body, text, how, r.status, r.getheaders(), resp, sent_hdrs))

    def _raw(self, host, path, body, text, how, status, headers, resp, req_headers=None) -> dict | None:
        """The raw log's record of one request and its answer (--raw), credentials removed."""
        if not ARGS.raw:
            return None
        return {"request": {"method": self.command, "host": host, "path": redact_query(path),
                            "headers": {k: v for k, v in (req_headers or dict(self.headers.items())).items()
                                        if k.lower() not in SECRET},
                            "body": text if text is not None else base64.b64encode(body).decode(), "body_as": how},
                "response": {"status": status, "headers": {k: v for k, v in headers if k.lower() not in SECRET},
                             "body": resp.decode("utf-8", "replace")}}


def main() -> int:
    global ARGS, TRIALS
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--jobs", type=pathlib.Path, required=True, help="Harbor's -o directory")
    p.add_argument("--bind", default="172.17.0.1", help="the docker bridge address containers reach the host by")
    p.add_argument("--port", type=int, default=0, help="0 = any free port (written to --ready-file)")
    p.add_argument("--raw", action="store_true", help="also record request and response bodies (raw.jsonl.gz)")
    p.add_argument("--ready-file", type=pathlib.Path, help="written with the port once the gateway listens")
    p.add_argument("--own-jobs", type=pathlib.Path,
                   help="a file of this runner's job names, one per line (the runner appends each before it starts it): "
                        "only these jobs' trials are attributed and scanned for; default: every job under --jobs")
    p.add_argument("--timeout", type=float, default=900.0, help="upstream socket timeout, seconds")
    p.add_argument("--extra-host", action="append", default=[], help="another model API host pattern to forward to (repeatable)")
    p.add_argument("--http-host", action="append", default=[],
                   help="a plain-HTTP model server <host>:<port>, reached at /h/<host>:<port>/... (repeatable, exact match)")
    p.add_argument("--api-paths", type=pathlib.Path, default=API_PATHS,
                   help="the model-API requests to forward, per provider (default: api_paths.json next to this file)")
    p.add_argument("--server-tools", choices=("refuse", "record"), default="refuse",
                   help="a model request that asks the provider to run a tool (api_paths.json): refuse it (default) or only record it")
    p.add_argument("--retry-400", action="append", default=[], metavar="HOST/PATH",
                   help="another upstream host (or --http-host host:port) and path whose HTTP 400 is sent once more (repeatable)")
    p.add_argument("--no-retry-400", action="store_true", help="pass every 400 on at once (no resend, module doc)")
    p.add_argument("--budget-input", type=int, default=10_000_000_000, help="per-trial input tokens, cached included; 0 = no limit")
    p.add_argument("--budget-output", type=int, default=10_000_000_000, help="per-trial output tokens; 0 = no limit")
    ARGS = p.parse_args()
    ARGS.jobs = ARGS.jobs.resolve()
    MODEL_HOSTS.extend(h.lower() for h in ARGS.extra_host)
    HTTP_HOSTS.update(h.lower() for h in ARGS.http_host)
    for x in ARGS.retry_400:
        h, _, pth = x.partition("/")
        if not h or not pth:
            p.error(f"--retry-400 {x}: want HOST/PATH")
        RETRY_400.add((h.lower(), "/" + pth))
    if ARGS.no_retry_400:
        RETRY_400.clear()
    PROVIDERS[:] = load_paths(ARGS.api_paths)
    _, zstd_how = decode_request(b"\x28\xb5\x2f\xfd\x20\x00\x01\x00\x00", "zstd")     # an empty zstd frame
    (ARGS.jobs / ".gateway").mkdir(parents=True, exist_ok=True)
    TRIALS = Trials(ARGS.jobs, ARGS.own_jobs.resolve() if ARGS.own_jobs else None)
    srv = ThreadingHTTPServer((ARGS.bind, ARGS.port), Handler)
    srv.daemon_threads = True
    port = srv.server_address[1]
    log(f"listening on {ARGS.bind}:{port}, jobs {ARGS.jobs}, raw={ARGS.raw}, hosts {MODEL_HOSTS}, http {sorted(HTTP_HOSTS)}, "
        f"model-API paths of {[p['name'] for p in PROVIDERS]} only ({ARGS.api_paths.name}), provider-run tools: {ARGS.server_tools}, "
        f"one resend of a 400 on {sorted(RETRY_400)}")
    if zstd_how == NO_ZSTD:
        log("WARNING: no zstd decoder on this host (pip install zstandard, or the zstd program): zstd request bodies "
            "(Codex with a ChatGPT login) are forwarded unchecked and marked body_unchecked")
    if ARGS.ready_file:
        ARGS.ready_file.write_text(str(port))
    srv.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
