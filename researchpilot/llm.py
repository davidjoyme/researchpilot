"""One interface over Claude, GPT, an open model and an offline mock.

Every call returns token counts, cost and latency so the evaluation can compare
models on the same footing.
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import yaml

from .config import ROOT  # importing config loads .env


@dataclass
class LLMResult:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_s: float


class BaseLLM:
    def __init__(self, key: str, cfg: dict[str, Any]):
        self.key = key
        self.model = cfg["model"]
        self.in_price = float(cfg.get("input_per_mtok", 0))
        self.out_price = float(cfg.get("output_per_mtok", 0))
        self.cfg = cfg

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.in_price + output_tokens * self.out_price) / 1_000_000

    def complete(
        self, system: str, user: str, *, task: str, meta: dict | None = None, max_tokens: int = 1500
    ) -> LLMResult:
        start = time.perf_counter()
        text, tin, tout = self._call(system, user, task=task, meta=meta or {}, max_tokens=max_tokens)
        return LLMResult(
            text=text,
            model=f"{self.key}:{self.model}",
            input_tokens=tin,
            output_tokens=tout,
            cost_usd=round(self.cost(tin, tout), 6),
            latency_s=round(time.perf_counter() - start, 3),
        )

    def _call(self, system, user, *, task, meta, max_tokens) -> tuple[str, int, int]:  # pragma: no cover
        raise NotImplementedError


class AnthropicLLM(BaseLLM):
    def __init__(self, key, cfg):
        super().__init__(key, cfg)
        import anthropic

        self.client = anthropic.Anthropic(api_key=os.environ.get(cfg.get("api_key_env", "ANTHROPIC_API_KEY")))

    def _call(self, system, user, *, task, meta, max_tokens):
        resp = self.client.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        return text, resp.usage.input_tokens, resp.usage.output_tokens


class OpenAICompatLLM(BaseLLM):
    def __init__(self, key, cfg):
        super().__init__(key, cfg)
        import openai

        base_url = cfg.get("base_url")
        if cfg.get("base_url_env"):
            base_url = os.environ.get(cfg["base_url_env"]) or base_url
            if not base_url:
                raise RuntimeError(
                    f"{cfg['base_url_env']} is empty. Add it to {ROOT / '.env'} "
                    f"(check the file is named .env, not .env.txt)."
                )
        if base_url and not base_url.startswith(("http://", "https://")):
            raise RuntimeError(
                f"{cfg.get('base_url_env', 'base_url')} must start with https:// (got {base_url!r}). "
                "Check .env, and check it is not also set in your system or conda environment."
            )
        self.client = openai.OpenAI(
            api_key=os.environ.get(cfg.get("api_key_env", "OPENAI_API_KEY")),
            base_url=base_url,
        )
        self.extra_body = cfg.get("extra_body") or None

    def _call(self, system, user, *, task, meta, max_tokens):
        resp = self.client.chat.completions.create(
            model=self.model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            extra_body=self.extra_body,
        )
        usage = resp.usage
        return (
            resp.choices[0].message.content or "",
            getattr(usage, "prompt_tokens", 0),
            getattr(usage, "completion_tokens", 0),
        )


class MockLLM(BaseLLM):
    """Offline stand-in. It reads the structured `meta` the pipeline passes along
    and returns valid JSON, so every step can run without keys or network."""

    def _call(self, system, user, *, task, meta, max_tokens):
        from . import mock_responses

        handler = getattr(mock_responses, task)
        out = json.dumps(handler(meta))
        return out, (len(system) + len(user)) // 4, len(out) // 4


PROVIDERS = {
    "anthropic": AnthropicLLM,
    "openai": OpenAICompatLLM,
    "openai_compatible": OpenAICompatLLM,
    "mock": MockLLM,
}


@lru_cache
def load_model_configs() -> dict[str, dict]:
    with open(ROOT / "models.yaml") as fh:
        return yaml.safe_load(fh)["models"]


def available_models() -> list[str]:
    """Models whose API key is set, plus the mock."""
    out = []
    for key, cfg in load_model_configs().items():
        env = cfg.get("api_key_env")
        if cfg["provider"] == "mock" or (env and os.getenv(env)):
            out.append(key)
    return out


def get_llm(key: str) -> BaseLLM:
    cfgs = load_model_configs()
    if key not in cfgs:
        raise KeyError(f"Unknown model {key!r}. Options: {', '.join(cfgs)}")
    cfg = cfgs[key]
    return PROVIDERS[cfg["provider"]](key, cfg)


def parse_json(text: str) -> dict:
    """Pull the first JSON object out of a model reply (handles code fences and chatter)."""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.MULTILINE)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"No JSON object in model output: {text[:200]!r}")
    return json.loads(text[start : end + 1])