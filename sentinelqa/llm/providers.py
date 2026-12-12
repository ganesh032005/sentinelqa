"""Pluggable LLM providers.

Supported: Anthropic, OpenAI (or any OpenAI-compatible endpoint), Ollama (local), and an
`offline` provider that returns nothing so the platform degrades to deterministic engines.
"""
from __future__ import annotations

import json
import logging
import os
import re
from abc import ABC, abstractmethod
from typing import Any

import httpx

from ..config import settings

log = logging.getLogger("sentinelqa.llm")


class LLMProvider(ABC):
    name = "base"
    model = ""

    @property
    def available(self) -> bool:
        return True

    @abstractmethod
    def complete(self, system: str, user: str, max_tokens: int = 2000) -> str | None: ...

    def complete_json(self, system: str, user: str, max_tokens: int = 2000) -> Any | None:
        text = self.complete(system + "\nRespond with valid JSON only, no prose.", user, max_tokens)
        return extract_json(text) if text else None


def extract_json(text: str) -> Any | None:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    for candidate in (text, text[text.find("{"): text.rfind("}") + 1], text[text.find("["): text.rfind("]") + 1]):
        try:
            return json.loads(candidate)
        except (json.JSONDecodeError, ValueError):
            continue
    return None


class OfflineProvider(LLMProvider):
    name = "offline"
    model = "deterministic-engines"

    @property
    def available(self) -> bool:
        return False

    def complete(self, system: str, user: str, max_tokens: int = 2000) -> str | None:
        return None


class _HTTPProvider(LLMProvider):
    def _post(self, url: str, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any] | None:
        try:
            r = httpx.post(url, headers=headers, json=body, timeout=settings.llm_timeout_s)
            r.raise_for_status()
            return r.json()
        except Exception as e:  # network / auth / quota problems must never crash an analysis
            log.warning("%s request failed: %s", self.name, e)
            return None


class AnthropicProvider(_HTTPProvider):
    name = "anthropic"

    def __init__(self, model: str | None = None):
        self.key = os.getenv("ANTHROPIC_API_KEY", "")
        self.model = model or "claude-sonnet-5-5"

    @property
    def available(self) -> bool:
        return bool(self.key)

    def complete(self, system: str, user: str, max_tokens: int = 2000) -> str | None:
        data = self._post("https://api.anthropic.com/v1/messages",
                          {"x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                          {"model": self.model, "max_tokens": max_tokens, "system": system,
                           "messages": [{"role": "user", "content": user}], "temperature": 0})
        if not data:
            return None
        return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


class OpenAIProvider(_HTTPProvider):
    name = "openai"

    def __init__(self, model: str | None = None):
        self.key = os.getenv("OPENAI_API_KEY", "")
        self.base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        self.model = model or "gpt-4o-mini"

    @property
    def available(self) -> bool:
        return bool(self.key)

    def complete(self, system: str, user: str, max_tokens: int = 2000) -> str | None:
        data = self._post(f"{self.base}/chat/completions",
                          {"Authorization": f"Bearer {self.key}"},
                          {"model": self.model, "max_tokens": max_tokens, "temperature": 0,
                           "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        if not data:
            return None
        return data["choices"][0]["message"]["content"]


class OllamaProvider(_HTTPProvider):
    name = "ollama"

    def __init__(self, model: str | None = None):
        self.base = os.getenv("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
        self.model = model or "qwen2.5-coder:7b"

    @property
    def available(self) -> bool:
        try:
            return httpx.get(f"{self.base}/api/tags", timeout=2).status_code == 200
        except Exception:
            return False

    def complete(self, system: str, user: str, max_tokens: int = 2000) -> str | None:
        data = self._post(f"{self.base}/api/chat", {},
                          {"model": self.model, "stream": False, "options": {"temperature": 0, "num_predict": max_tokens},
                           "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        return data.get("message", {}).get("content") if data else None


def get_provider(name: str | None = None, model: str | None = None) -> LLMProvider:
    name = (name or settings.llm_provider).lower()
    model = model or settings.llm_model
    if name == "offline":
        return OfflineProvider()
    table = {"anthropic": AnthropicProvider, "openai": OpenAIProvider, "ollama": OllamaProvider}
    if name in table:
        p = table[name](model)
        return p if p.available else OfflineProvider()
    # auto: first configured provider wins
    for cls in (AnthropicProvider, OpenAIProvider):
        p = cls(model)
        if p.available:
            return p
    if os.getenv("OLLAMA_HOST"):
        p = OllamaProvider(model)
        if p.available:
            return p
    return OfflineProvider()
