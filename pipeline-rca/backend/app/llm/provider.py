"""Configurable LLM provider.

* `none`              – no LLM; agents run their deterministic logic only (default; no paid API needed).
* `ollama`            – local models through Ollama (`/api/chat`), e.g. qwen2.5:3b-instruct (Q4) on a 6 GB GPU or CPU.
* `openai_compatible` – any `/v1/chat/completions` endpoint (OpenAI, Groq, vLLM, LM Studio, ...). Key from env only.

The LLM is an enhancer. Its outputs are always validated against known assets/metrics and are never
used as evidence, query results or scores.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any

import httpx

from app.core.config import Settings, get_settings

log = logging.getLogger(__name__)


@dataclass
class LLMConfig:
    provider: str
    model: str
    base_url: str
    api_key: str | None
    timeout: float
    temperature: float

    @classmethod
    def from_settings(cls, s: Settings, overrides: dict | None = None) -> "LLMConfig":
        o = overrides or {}
        return cls(provider=(o.get("provider") or s.llm_provider).lower(), model=o.get("model") or s.llm_model,
                   base_url=(o.get("base_url") or s.llm_base_url).rstrip("/"), api_key=s.llm_api_key,
                   timeout=s.llm_timeout_seconds, temperature=s.llm_temperature)


class LLMError(RuntimeError):
    pass


class LLMClient:
    def __init__(self, config: LLMConfig, transport: httpx.BaseTransport | None = None):
        self.config = config
        self._transport = transport
        self.calls = 0
        self.failures = 0

    @property
    def enabled(self) -> bool:
        return self.config.provider in ("ollama", "openai_compatible")

    @property
    def label(self) -> str:
        return f"{self.config.provider}:{self.config.model}" if self.enabled else "none"

    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=self.config.timeout, transport=self._transport)

    def chat(self, system: str, user: str, *, json_mode: bool = False, max_tokens: int = 800) -> str:
        if not self.enabled:
            raise LLMError("LLM provider is disabled")
        self.calls += 1
        c = self.config
        try:
            with self._client() as http:
                if c.provider == "ollama":
                    body: dict[str, Any] = {"model": c.model, "stream": False,
                                            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                                            "options": {"temperature": c.temperature, "num_predict": max_tokens}}
                    if json_mode:
                        body["format"] = "json"
                    r = http.post(f"{c.base_url}/api/chat", json=body)
                    r.raise_for_status()
                    return r.json()["message"]["content"]
                headers = {"Authorization": f"Bearer {c.api_key}"} if c.api_key else {}
                body = {"model": c.model, "temperature": c.temperature, "max_tokens": max_tokens,
                        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
                if json_mode:
                    body["response_format"] = {"type": "json_object"}
                base = c.base_url if c.base_url.endswith("/v1") else f"{c.base_url}/v1"
                r = http.post(f"{base}/chat/completions", json=body, headers=headers)
                r.raise_for_status()
                return r.json()["choices"][0]["message"]["content"]
        except (httpx.HTTPError, KeyError, ValueError) as e:
            self.failures += 1
            raise LLMError(f"{type(e).__name__}: {str(e)[:200]}") from e

    def chat_json(self, system: str, user: str, **kw: Any) -> dict:
        text = self.chat(system, user, json_mode=True, **kw)
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise LLMError("model did not return JSON")
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError as e:
            raise LLMError(f"invalid JSON from model: {e.msg}") from e

    def health(self) -> dict:
        if not self.enabled:
            return {"ok": True, "provider": "none", "detail": "LLM disabled; deterministic agents only"}
        try:
            with self._client() as http:
                if self.config.provider == "ollama":
                    r = http.get(f"{self.config.base_url}/api/tags")
                    r.raise_for_status()
                    models = [m.get("name") for m in r.json().get("models", [])]
                    ok = any(m and m.startswith(self.config.model.split(":")[0]) for m in models)
                    return {"ok": ok, "provider": "ollama", "models": models,
                            "detail": None if ok else f"model {self.config.model} not pulled (run: ollama pull {self.config.model})"}
                base = self.config.base_url if self.config.base_url.endswith("/v1") else f"{self.config.base_url}/v1"
                headers = {"Authorization": f"Bearer {self.config.api_key}"} if self.config.api_key else {}
                r = http.get(f"{base}/models", headers=headers)
                r.raise_for_status()
                return {"ok": True, "provider": self.config.provider}
        except httpx.HTTPError as e:
            return {"ok": False, "provider": self.config.provider, "detail": f"{type(e).__name__}: {str(e)[:200]}"}


def get_llm(overrides: dict | None = None) -> LLMClient:
    return LLMClient(LLMConfig.from_settings(get_settings(), overrides))
