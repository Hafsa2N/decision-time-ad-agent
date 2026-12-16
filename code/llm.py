"""Small model client: one provider chosen by environment variable, JSON replies,
content-hash cache, and a ledger of the usage each provider actually reported.

Default backend: the official Claude Code program, signed in with the user's own subscription
(LLM_PROVIDER=claude_code). It removes API keys from the child process, refuses to start unless
the sign-in is a claude.ai subscription, and stops if usage would move to paid extra usage.
A billed API is used only when LLM_PROVIDER names one explicitly; there is no silent fallback.
Other settings: LLM_MODEL, CLAUDE_BIN, and the named provider's own key variable.
Optional: LLM_PRICE_IN / LLM_PRICE_OUT (USD per million tokens) for the cost report.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request

PROVIDERS = {  # name: (key variable, base URL, style)
    "anthropic": ("ANTHROPIC_API_KEY", "https://api.anthropic.com/v1/messages", "anthropic"),
    "openai": ("OPENAI_API_KEY", "https://api.openai.com/v1/chat/completions", "openai"),
    "gemini": ("GEMINI_API_KEY", "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions", "openai"),
    "openrouter": ("OPENROUTER_API_KEY", "https://openrouter.ai/api/v1/chat/completions", "openai"),
    "xai": ("XAI_API_KEY", "https://api.x.ai/v1/chat/completions", "openai"),
}


class ModelUnavailable(RuntimeError):
    pass


class Model:
    def __init__(self, cache_dir, usage_path):
        self.provider = os.environ.get("LLM_PROVIDER", "claude_code")
        self.model = os.environ.get("LLM_MODEL")
        self.replay = os.environ.get("LLM_REPLAY") == "1"  # cached replies only, no sign-in needed
        if self.provider == "claude_code":
            self.model, self.style = self.model or "sonnet", "claude_code"
            self.exe = os.environ.get("CLAUDE_BIN") or shutil.which("claude") or os.path.expanduser("~/.local/bin/claude.exe")
            self.env = {k: v for k, v in os.environ.items() if not re.match(r"CLAUDE|ANTHROPIC", k)}
            self.env["MAX_THINKING_TOKENS"] = "0"  # short structured answers; hidden reasoning only burns plan quota
            if not self.replay:
                self._check_subscription()
        elif self.provider in PROVIDERS:
            key_var, self.url, self.style = PROVIDERS[self.provider]
            self._key = os.environ.get(key_var)
            if not self.model or not (self._key or self.replay):
                raise ModelUnavailable(f"{self.provider} needs LLM_MODEL and {key_var}")
        else:
            raise ModelUnavailable(f"unknown LLM_PROVIDER {self.provider}")
        # Text-only steps use a lighter model; anything with images keeps LLM_MODEL.
        self.text_model = os.environ.get("LLM_TEXT_MODEL") or ("haiku" if self.provider == "claude_code" else self.model)
        self.cache_dir, self.usage_path, self.lock = cache_dir, usage_path, threading.Lock()
        self.inflight, self.stopped = {}, None
        os.makedirs(cache_dir, exist_ok=True)

    def _check_subscription(self):
        try:
            p = subprocess.run([self.exe, "auth", "status"], capture_output=True, text=True, encoding="utf-8", env=self.env, timeout=60)
            status = json.loads(p.stdout)
        except (OSError, ValueError, subprocess.TimeoutExpired) as e:
            raise ModelUnavailable(f"Claude Code is not available: {e}")
        if not status.get("loggedIn"):
            raise ModelUnavailable("Claude Code is not signed in. Run: claude auth login")
        if status.get("authMethod") not in ("claude.ai", "oauth_token"):
            raise ModelUnavailable(f"sign-in method {status.get('authMethod')} is not a subscription; refusing to risk API billing")

    def ask(self, system, content, purpose, max_tokens=4000, strong=False):
        """content is a list of strings and {"image": bytes} items. Returns parsed JSON."""
        h = hashlib.sha256(system.encode())
        for c in content:
            h.update(c.encode() if isinstance(c, str) else c["image"])
        with self.lock:  # identical questions asked at the same time share one call
            gate = self.inflight.setdefault(h.hexdigest(), threading.Lock())
        with gate:
            return self._ask(system, content, purpose, max_tokens, strong)

    def _ask(self, system, content, purpose, max_tokens, strong):
        model = self.model if strong or any(not isinstance(c, str) for c in content) else self.text_model
        h = hashlib.sha256(f"{self.provider}|{model}|{system}".encode())
        for c in content:
            h.update(c.encode() if isinstance(c, str) else c["image"])
        path = os.path.join(self.cache_dir, h.hexdigest() + ".json")
        if os.path.exists(path):
            saved = json.load(open(path, encoding="utf-8"))
            self._record(purpose, saved["usage"], True, model)
            return saved["reply"]
        if self.replay:
            raise ModelUnavailable(f"replay requested, but no cached reply exists for {purpose}")
        error = None
        for attempt in range(4):
            if self.stopped:
                raise ModelUnavailable(self.stopped)
            try:
                text, usage = self._call(system, content, max_tokens, model)
                self._record(purpose, usage, False, model)
                reply = parse_json(text)
                json.dump({"reply": reply, "usage": usage}, open(path, "w", encoding="utf-8"), ensure_ascii=False)
                return reply
            except urllib.error.HTTPError as e:
                error = f"HTTP {e.code}: {e.read()[:300]!r}"
                if e.code not in (408, 409, 429, 500, 502, 503, 504, 529):
                    break
            except (urllib.error.URLError, TimeoutError, ValueError, subprocess.TimeoutExpired) as e:
                error = str(e)
            time.sleep(2 ** attempt)
        raise RuntimeError(f"{purpose} failed: {error}")

    def _claude_code(self, system, content, model):
        parts = [{"type": "text", "text": c} if isinstance(c, str) else
                 {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                              "data": base64.b64encode(c["image"]).decode()}} for c in content]
        line = json.dumps({"type": "user", "message": {"role": "user", "content": parts}})
        cmd = [self.exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--tools", "",
               "--strict-mcp-config", "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence",
               "--effort", os.environ.get("LLM_EFFORT", "low"), "--model", model, "--system-prompt", system]
        p = subprocess.run(cmd, input=line + "\n", capture_output=True, text=True, encoding="utf-8", env=self.env,
                           cwd=tempfile.gettempdir(), timeout=420)
        result = None
        for row in p.stdout.splitlines():
            try:
                e = json.loads(row)
            except ValueError:
                continue
            if e.get("type") == "rate_limit_event":
                info = e.get("rate_limit_info") or {}
                self.limits = info
                if info.get("isUsingOverage") or info.get("status") == "rejected":
                    self.stopped = f"plan limit reached ({info.get('rateLimitType')}); stopped to keep spend at $0"
            if e.get("type") == "result":
                result = e
        if self.stopped:
            raise ModelUnavailable(self.stopped)
        if not result or result.get("is_error"):
            raise ValueError(f"claude -p failed: {str((result or {}).get('result') or p.stderr)[:300]}")
        u = result.get("usage") or {}
        return result["result"], {"input": u.get("input_tokens", 0), "cache_write": u.get("cache_creation_input_tokens", 0),
                                  "cache_read": u.get("cache_read_input_tokens", 0), "output": u.get("output_tokens", 0),
                                  "api_equivalent_usd": result.get("total_cost_usd"), "seconds": round(result.get("duration_ms", 0) / 1000, 1),
                                  "models": sorted(result.get("modelUsage") or {})}

    def _call(self, system, content, max_tokens, model):
        if self.style == "claude_code":
            return self._claude_code(system, content, model)
        if self.style == "anthropic":
            parts = [{"type": "text", "text": c} if isinstance(c, str) else
                     {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                  "data": base64.b64encode(c["image"]).decode()}} for c in content]
            body = {"model": model, "max_tokens": max_tokens, "system": system,
                    "messages": [{"role": "user", "content": parts}]}
            headers = {"x-api-key": self._key, "anthropic-version": "2023-06-01"}
        else:
            parts = [{"type": "text", "text": c} if isinstance(c, str) else
                     {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(c["image"]).decode()}}
                     for c in content]
            body = {"model": model, "response_format": {"type": "json_object"},
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": parts}]}
            headers = {"Authorization": "Bearer " + self._key}
        req = urllib.request.Request(self.url, json.dumps(body).encode(), {"Content-Type": "application/json", **headers})
        with urllib.request.urlopen(req, timeout=180) as r:
            d = json.load(r)
        u = d.get("usage") or {}
        if self.style == "anthropic":
            return "".join(b.get("text", "") for b in d["content"]), {"input": u.get("input_tokens"), "output": u.get("output_tokens")}
        return d["choices"][0]["message"]["content"], {"input": u.get("prompt_tokens"), "output": u.get("completion_tokens")}

    def _record(self, purpose, usage, cached, model):
        row = {"provider": self.provider, "model": model, "purpose": purpose, "cached": cached, **usage}
        with self.lock, open(self.usage_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")


def parse_json(text):
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j < 0:
        raise ValueError("model reply was not JSON")
    return json.loads(text[i:j + 1])
