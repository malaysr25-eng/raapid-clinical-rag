"""Model providers. Each one turns (system, prompt, JSON schema) into raw text plus token counts. Nothing else.

- gemini: the free tier of the Gemini API, used by the hosted service.
- claude_code: the Claude Code program on a developer's own computer, used for local runs without an API key.
Parsing and validation happen in pipeline.py, so every provider goes through the same checks.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
GEMINI_MODELS = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
BUSY = (429, 500, 503)
REST = 120  # Seconds a busy or rate-limited model is tried last.
# US dollars per million tokens (input, output), list price on 1 January 2027.
PRICES = {"gemini-3.5-flash-lite": (.30, 2.50), "gemini-3.1-flash-lite": (.25, 1.50), "claude-haiku-5-5": (.10, .50)}


class ModelUnavailable(Exception):
    """The model could not be reached, is rate limited, or is not set up. The message is safe to show."""


@dataclass
class Reply:
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0

    @property
    def cost(self):
        rate_in, rate_out = PRICES.get(self.model, (0, 0))
        return (self.input_tokens * rate_in + self.output_tokens * rate_out) / 1e6


def inline_schema(model):
    """A plain JSON schema: no $ref, no defaults, optional values as {"type": [..., "null"]}."""
    full = model.model_json_schema()
    defs = full.get("$defs", {})

    def walk(node):
        if isinstance(node, list):
            return [walk(n) for n in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return walk(defs[node["$ref"].split("/")[-1]])
        if "anyOf" in node:
            options = [walk(o) for o in node["anyOf"]]
            kinds = [o["type"] for o in options]
            merged = next(dict(o) for o in options if o["type"] != "null")
            merged["type"] = kinds
            if "enum" in merged:
                merged["enum"] = [*merged["enum"], None]
            if "description" in node:
                merged["description"] = node["description"]
            return merged
        out = {k: walk(v) for k, v in node.items() if k not in ("$defs", "default", "title")}
        if "properties" in node:
            out["properties"] = {k: walk(v) for k, v in node["properties"].items()}
            out["required"] = list(node["properties"])
        return out

    return walk(full)


class Gemini:
    name = "gemini"

    def __init__(self, http=None):
        self.http = http or httpx.Client(timeout=25)
        self.resting = {}

    def generate(self, system, prompt, schema):
        key = os.getenv("GEMINI_API_KEY")
        if not key:
            raise ModelUnavailable("The language model is not set up on this server.")
        last = None
        for wait in (3, None):  # Every model once, a short pause, then every model once more.
            for model in sorted(GEMINI_MODELS, key=lambda m: self.resting.get(m, 0) > time.time()):
                body = {"model": model, "input": prompt, "system_instruction": system, "store": False,
                        "generation_config": {"thinking_level": "low"},
                        "response_format": {"type": "text", "mime_type": "application/json", "schema": schema}}
                try:
                    r = self.http.post(GEMINI_URL, headers={"x-goog-api-key": key}, json=body)
                    last = r.status_code
                except httpx.HTTPError as e:
                    last = type(e).__name__
                    continue
                if r.status_code in BUSY:
                    self.resting[model] = time.time() + REST
                    continue
                if r.status_code != 200:
                    print(f"gemini {model} {r.status_code}: {' '.join(r.text.split())[:300]}", flush=True)
                    raise ModelUnavailable("The language model rejected the request.")
                data = r.json()
                usage = data.get("usage") or {}
                text = "".join(c.get("text", "") for s in data.get("steps") or [] if s.get("type") == "model_output"
                               for c in s.get("content") or [] if c.get("type") == "text")
                return Reply(text, model, usage.get("total_input_tokens") or 0,
                             (usage.get("total_output_tokens") or 0) + (usage.get("total_thought_tokens") or 0))
            if wait:
                time.sleep(wait)
        raise ModelUnavailable("The free language model is at its limit right now. Please try again in a minute."
                               if last == 429 else "The language model did not respond. Please try again in a minute.")


class ClaudeCode:
    name = "claude_code"

    def __init__(self):
        self.model = os.getenv("CLAUDE_MODEL", "claude-haiku-5-5")

    @staticmethod
    def binary():
        found = os.getenv("CLAUDE_BIN") or shutil.which("claude")
        if not found:
            copies = list(Path(os.getenv("LOCALAPPDATA", "")).glob("Claude-Data/*/claude-code/*/*/claude.exe"))
            found = str(max(copies, key=lambda p: p.stat().st_mtime)) if copies else None
        if not found:
            raise ModelUnavailable("Claude Code was not found on this computer.")
        return found

    def generate(self, system, prompt, schema):
        system += "\n\nReply with one JSON object and nothing else. It must match this JSON schema:\n" + json.dumps(schema)
        args = [self.binary(), "-p", "--safe-mode", "--strict-mcp-config", "--no-session-persistence",
                "--disable-slash-commands", "--output-format", "json", "--model", self.model, "--effort", "low",
                "--tools", "", "--system-prompt", system]
        # Use the program's own sign-in, not keys or settings inherited from a parent process.
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDE", "ANTHROPIC_"))}
        with tempfile.TemporaryDirectory() as empty:
            try:
                done = subprocess.run(args, input=prompt.encode(), capture_output=True, cwd=empty, env=env, timeout=90,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                data = json.loads(done.stdout)
            except subprocess.TimeoutExpired:
                raise ModelUnavailable("The language model did not respond in time.") from None
            except ValueError:
                raise ModelUnavailable("Claude Code stopped without an answer.") from None
        if data.get("is_error"):
            raise ModelUnavailable("Claude Code could not answer. Check that it is signed in and within its limits.")
        u = data.get("usage") or {}
        tokens = sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        return Reply(data.get("result") or "", self.model, tokens, u.get("output_tokens") or 0)


def extract_json(text):
    """Accept a bare object or one inside a code fence. Anything else is a parse failure for the repair path."""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    return json.loads(text)


def provider_from_env():
    name = os.getenv("LLM_PROVIDER", "gemini")
    try:
        return {"gemini": Gemini, "claude_code": ClaudeCode}[name]()
    except KeyError:
        raise SystemExit(f"Unknown LLM_PROVIDER: {name}") from None
