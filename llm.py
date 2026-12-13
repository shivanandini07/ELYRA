"""Optional language-model layer (Gemini or Anthropic) - never required.

The analytical core is deterministic. When a provider and key are configured, the model is
only asked to *polish wording* of creative suggestions; numbers, allocations and evidence are
never delegated to it. Every call is counted so usage_report.md is truthful, and with no
provider configured `calls` stays 0 and nothing claims a model was used.
"""
from __future__ import annotations

import json
import urllib.request

from . import config


class LLM:
    def __init__(self):
        self.provider = config.LLM_PROVIDER
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0

    @property
    def enabled(self) -> bool:
        if self.provider == "gemini":
            return bool(config.GEMINI_API_KEY)
        if self.provider == "anthropic":
            return bool(config.ANTHROPIC_API_KEY)
        return False

    def status(self) -> dict:
        return {"provider": self.provider or "none", "enabled": self.enabled,
                "model": config.LLM_MODEL or None, "calls": self.calls,
                "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "mode": "model-assisted wording" if self.enabled else "deterministic (no model used)"}

    def complete(self, prompt: str, max_tokens: int = 300) -> str | None:
        if not self.enabled:
            return None
        try:
            if self.provider == "gemini":
                model = config.LLM_MODEL or "gemini-1.5-flash"
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={config.GEMINI_API_KEY}"
                body = {"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"maxOutputTokens": max_tokens}}
                req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
                j = json.load(urllib.request.urlopen(req, timeout=30))
                u = j.get("usageMetadata", {})
                self.input_tokens += u.get("promptTokenCount", 0)
                self.output_tokens += u.get("candidatesTokenCount", 0)
                self.calls += 1
                return j["candidates"][0]["content"]["parts"][0]["text"].strip()
            model = config.LLM_MODEL or "claude-haiku-4-5"
            body = {"model": model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}]}
            req = urllib.request.Request("https://api.anthropic.com/v1/messages", json.dumps(body).encode(),
                                         {"Content-Type": "application/json", "x-api-key": config.ANTHROPIC_API_KEY,
                                          "anthropic-version": "2023-06-01"})
            j = json.load(urllib.request.urlopen(req, timeout=30))
            self.input_tokens += j["usage"]["input_tokens"]
            self.output_tokens += j["usage"]["output_tokens"]
            self.calls += 1
            return j["content"][0]["text"].strip()
        except Exception:
            return None


llm = LLM()
