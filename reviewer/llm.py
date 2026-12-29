"""Tiny LLM client: Ollama (local, free), Anthropic, or any OpenAI-compatible API.

Pick with env vars (see .env.example):
    LLM_PROVIDER=ollama     LLM_MODEL=qwen2.5-coder:7b       (default, runs on your Mac)
    LLM_PROVIDER=anthropic  LLM_MODEL=claude-haiku-5-5       ANTHROPIC_API_KEY=...
    LLM_PROVIDER=openai     LLM_MODEL=...  OPENAI_API_KEY=...  OPENAI_BASE_URL=...
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass

import httpx

# USD per million tokens (input, output). Checked against platform.claude.com/docs pricing, Dec 2026.
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-6": (2.00, 10.00),
    "claude-opus-5-6": (4.00, 20.00),
}


@dataclass
class LLMResult:
    text: str
    input_tokens: int
    output_tokens: int
    seconds: float
    model: str

    @property
    def cost_usd(self) -> float:
        p = PRICES.get(self.model)
        return 0.0 if p is None else (self.input_tokens * p[0] + self.output_tokens * p[1]) / 1e6

    def cost_at(self, model: str) -> float:
        """What these token counts would cost on a priced API model."""
        p = PRICES[model]
        return (self.input_tokens * p[0] + self.output_tokens * p[1]) / 1e6


class LLM:
    def __init__(self, provider: str | None = None, model: str | None = None, temperature: float = 0.0):
        self.provider = provider or os.getenv("LLM_PROVIDER", "ollama")
        default_model = {"ollama": "qwen2.5-coder:7b", "anthropic": "claude-haiku-5-5"}.get(self.provider, "")
        self.model = model or os.getenv("LLM_MODEL", default_model)
        self.temperature = temperature
        self.http = httpx.Client(timeout=600)

    def chat(self, system: str, user: str, max_tokens: int = 1500, json_mode: bool = True) -> LLMResult:
        t0 = time.time()
        if self.provider == "ollama":
            body = {"model": self.model, "stream": False,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    "options": {"temperature": self.temperature, "num_ctx": 16384, "num_predict": max_tokens}}
            if json_mode:
                body["format"] = "json"
            r = self.http.post(os.getenv("OLLAMA_URL", "http://localhost:11434") + "/api/chat", json=body)
            r.raise_for_status()
            d = r.json()
            return LLMResult(d["message"]["content"], d.get("prompt_eval_count", 0), d.get("eval_count", 0),
                             time.time() - t0, self.model)
        if self.provider == "anthropic":
            r = self.http.post("https://api.anthropic.com/v1/messages", headers={
                "x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"},
                json={"model": self.model, "max_tokens": max_tokens, "temperature": self.temperature,
                      "system": system, "messages": [{"role": "user", "content": user}]})
            r.raise_for_status()
            d = r.json()
            text = "".join(b.get("text", "") for b in d["content"] if b["type"] == "text")
            return LLMResult(text, d["usage"]["input_tokens"], d["usage"]["output_tokens"], time.time() - t0, self.model)
        if self.provider == "openai":
            base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
            body = {"model": self.model, "temperature": self.temperature, "max_tokens": max_tokens,
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
            if json_mode:
                body["response_format"] = {"type": "json_object"}
            r = self.http.post(f"{base}/chat/completions", json=body,
                               headers={"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}"})
            r.raise_for_status()
            d = r.json()
            u = d.get("usage", {})
            return LLMResult(d["choices"][0]["message"]["content"], u.get("prompt_tokens", 0),
                             u.get("completion_tokens", 0), time.time() - t0, self.model)
        raise ValueError(f"unknown LLM_PROVIDER {self.provider}")
