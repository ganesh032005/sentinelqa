"""Pluggable LLM providers.

Supported: Anthropic, OpenAI (or any OpenAI-compatible endpoint), Ollama (local), and an
`offline` provider that returns nothing so the platform degrades to deterministic engines.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from abc import ABC, abstractmethod
from collections import Counter
from functools import cached_property
from typing import Any

import httpx

from ..config import settings

log = logging.getLogger("sentinelqa.llm")


class LLMError(Exception):
    """A request that produced no reply (network, auth, quota, malformed response)."""


class LLMStats:
    """What the LLM was asked during one analysis and what came back. Thread-safe.

    Every call ends in exactly one of three outcomes:
      ok       - the model replied with usable JSON
      unusable - the model replied, but the reply was empty, cut off or not JSON
      failed   - no reply at all (network, auth, rate limit ...)
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.calls: list[dict[str, Any]] = []
        self.suggestions: list[dict[str, Any]] = []
        self.retries = 0

    def add_call(self, **record: Any) -> None:
        with self._lock:
            self.calls.append(record)

    def add_retry(self) -> None:
        with self._lock:
            self.retries += 1

    def add_suggestion(self, kind: str, symbol: str, accepted: bool, reason: str, content: str = "") -> None:
        """Record what happened to one thing the LLM proposed (kind: fix | tests | finding)."""
        with self._lock:
            self.suggestions.append({"kind": kind, "symbol": symbol, "accepted": accepted, "reason": reason,
                                     "content": content[:6000]})

    def summary(self) -> dict[str, Any]:
        with self._lock:
            outcomes = Counter(c["outcome"] for c in self.calls)
            purposes: dict[str, Counter] = {}
            for c in self.calls:
                purposes.setdefault(c["purpose"], Counter())[c["outcome"]] += 1
            return {
                "calls": len(self.calls), "successful": outcomes["ok"] + outcomes["unusable"],
                "failed": outcomes["failed"], "unusable_replies": outcomes["unusable"], "retries": self.retries,
                "input_tokens": sum(c.get("input_tokens") or 0 for c in self.calls),
                "output_tokens": sum(c.get("output_tokens") or 0 for c in self.calls),
                "by_purpose": {p: {"calls": sum(c.values()), "ok": c["ok"], "unusable": c["unusable"],
                                   "failed": c["failed"]} for p, c in sorted(purposes.items())},
                "errors": dict(Counter(c["error"] for c in self.calls if c.get("error")).most_common(10)),
                "suggestions": list(self.suggestions),
            }


class LLMProvider(ABC):
    name = "base"
    model = ""

    @property
    def available(self) -> bool:
        return True

    @cached_property
    def stats(self) -> LLMStats:
        return LLMStats()

    @cached_property
    def _reply_meta(self) -> threading.local:
        return threading.local()  # token counts / finish reason of the current thread's last reply

    def reset_stats(self) -> None:
        self.stats = LLMStats()
        self._reply_meta = threading.local()

    @abstractmethod
    def complete(self, system: str, user: str, max_tokens: int = 2000) -> str | None:
        """Return the reply text. Raise LLMError when there was no reply."""

    def complete_json(self, system: str, user: str, max_tokens: int = 2000, purpose: str = "other",
                      target: str = "") -> Any | None:
        """Ask for JSON. Never raises: a failure is counted in `stats`, logged, and returned as None."""
        system += "\nRespond with valid JSON only, no prose."
        t0, text, data, error = time.time(), None, None, None
        self._reply_meta.value = {}
        try:
            text = self.complete(system, user, max_tokens)
        except Exception as e:  # an LLM problem must never crash an analysis
            outcome, error = "failed", str(e) or type(e).__name__
            log.warning("%s request failed (%s %s): %s", self.name, purpose, target, error)
        else:
            data = extract_json(text) if text else None
            outcome = "ok" if data is not None else "unusable"
            if data is None:
                error = "empty reply" if not text else "reply was not valid JSON"
                if self._reply_meta.value.get("finish_reason") == "length":
                    error += " (cut off at the token limit)"
        self.stats.add_call(purpose=purpose, target=target, outcome=outcome, error=error, started_at=t0,
                            seconds=round(time.time() - t0, 2), system=system, user=user, reply=text,
                            **self._reply_meta.value)
        return data


def extract_json(text: str) -> Any | None:
    """Parse the JSON value in a model reply, tolerating code fences and surrounding prose."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    # First complete object or array, whichever starts first.
    decoder = json.JSONDecoder()
    for m in re.finditer(r"[\[{]", text):
        try:
            return decoder.raw_decode(text, m.start())[0]
        except ValueError:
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
    _RETRY_STATUS = {429, 500, 502, 503, 504}
    _MAX_WAIT_S = 90  # a longer Retry-After means a daily quota is used up: report it instead of hanging

    @cached_property
    def _pace_lock(self) -> threading.Lock:
        return threading.Lock()

    _next_slot = 0.0

    def _pace(self) -> None:
        """Space requests out so that a requests-per-minute limit is respected."""
        if settings.llm_rpm <= 0:
            return
        with self._pace_lock:
            now = time.monotonic()
            slot = max(now, self._next_slot)
            self._next_slot = slot + 60 / settings.llm_rpm
        time.sleep(slot - now)

    def _post(self, url: str, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        for attempt in range(settings.llm_max_retries + 1):
            self._pace()
            wait = 2.0 ** attempt
            try:
                r = httpx.post(url, headers=headers, json=body, timeout=settings.llm_timeout_s)
            except httpx.HTTPError as e:
                error, retry = f"{type(e).__name__}: {e}", isinstance(e, httpx.TransportError)
            else:
                if r.is_success:
                    try:
                        return r.json()
                    except ValueError as e:
                        raise LLMError("response body was not JSON") from e
                error, retry = f"HTTP {r.status_code}: {r.text[:300]}", r.status_code in self._RETRY_STATUS
                try:
                    wait = float(r.headers.get("retry-after", wait))
                except ValueError:
                    pass
            if not retry or wait > self._MAX_WAIT_S or attempt == settings.llm_max_retries:
                raise LLMError(error)
            self.stats.add_retry()
            time.sleep(wait)
        raise AssertionError("unreachable")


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
        usage = data.get("usage") or {}
        self._reply_meta.value = {"input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
                                  "finish_reason": "length" if data.get("stop_reason") == "max_tokens" else "stop"}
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
        body = {"model": self.model, "max_tokens": max_tokens, "temperature": 0,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if settings.llm_reasoning_effort:
            body["reasoning_effort"] = settings.llm_reasoning_effort
        data = self._post(f"{self.base}/chat/completions", {"Authorization": f"Bearer {self.key}"}, body)
        if not data.get("choices"):
            raise LLMError("response had no choices")
        choice, usage = data["choices"][0], data.get("usage") or {}
        self._reply_meta.value = {"input_tokens": usage.get("prompt_tokens"),
                                  "output_tokens": usage.get("completion_tokens"),
                                  "finish_reason": choice.get("finish_reason")}
        return choice["message"].get("content")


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
        self._reply_meta.value = {"input_tokens": data.get("prompt_eval_count"), "output_tokens": data.get("eval_count"),
                                  "finish_reason": data.get("done_reason")}
        return data.get("message", {}).get("content")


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
