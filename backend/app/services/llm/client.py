"""LiteLLM wrapper supporting streaming, non-streaming, timeouts, and cost tracking."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Iterator

from ...config import settings

# Prevent LiteLLM from blocking startup trying to fetch remote GitHub cost maps
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

logger = logging.getLogger(__name__)


def _get_litellm():
    import litellm

    litellm.drop_params = True
    return litellm


class LLMError(RuntimeError):
    """User-friendly error when LLM configuration or upstream call fails."""


@dataclass
class LLMResult:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0


def _build_kwargs(messages: list[dict], stream: bool) -> dict:
    model = settings.llm_model
    is_local = model.startswith("ollama/") or model.startswith("ollama_chat/")
    if not is_local and not settings.llm_api_key:
        raise LLMError(
            "LLM_API_KEY is not configured. Add LLM_API_KEY to .env (or use Ollama with LLM_MODEL=ollama/llama3.1:8b)."
        )

    kwargs: dict = {
        "model": model,
        "messages": messages,
        "temperature": 0.1,
        "timeout": settings.llm_timeout_seconds,
        "stream": stream,
    }
    if settings.llm_api_key:
        kwargs["api_key"] = settings.llm_api_key
    if settings.llm_api_base:
        kwargs["api_base"] = settings.llm_api_base
    if stream:
        kwargs["stream_options"] = {"include_usage": True}
    return kwargs


def _calc_cost(model: str, prompt_tokens: int, completion_tokens: int, response=None) -> float:
    litellm = _get_litellm()
    if response is not None:
        try:
            return float(litellm.completion_cost(completion_response=response) or 0.0)
        except Exception:
            pass
    try:
        in_cost, out_cost = litellm.cost_per_token(
            model=model, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens
        )
        return round(float(in_cost + out_cost), 6)
    except Exception:
        return 0.0


def chat_completion(messages: list[dict]) -> LLMResult:
    litellm = _get_litellm()
    kwargs = _build_kwargs(messages, stream=False)
    last_err: Exception | None = None
    for attempt in range(2):
        try:
            resp = litellm.completion(**kwargs)
            text = (resp.choices[0].message.content or "").strip()
            usage = getattr(resp, "usage", None)
            t_in = int(getattr(usage, "prompt_tokens", 0) or 0)
            t_out = int(getattr(usage, "completion_tokens", 0) or 0)
            cost = _calc_cost(settings.llm_model, t_in, t_out, response=resp)
            return LLMResult(text=text, tokens_in=t_in, tokens_out=t_out, cost_usd=cost)
        except LLMError:
            raise
        except Exception as exc:
            last_err = exc
            logger.warning("LLM call attempt %d failed: %s", attempt + 1, exc)
    raise LLMError(f"LLM request failed: {last_err}")


def stream_chat_completion(messages: list[dict], usage_out: dict | None = None) -> Iterator[str]:
    litellm = _get_litellm()
    kwargs = _build_kwargs(messages, stream=True)
    try:
        stream = litellm.completion(**kwargs)
        for chunk in stream:
            usage = getattr(chunk, "usage", None)
            if usage and usage_out is not None:
                t_in = int(getattr(usage, "prompt_tokens", 0) or 0)
                t_out = int(getattr(usage, "completion_tokens", 0) or 0)
                usage_out["tokens_in"] = t_in
                usage_out["tokens_out"] = t_out
                usage_out["cost_usd"] = _calc_cost(settings.llm_model, t_in, t_out)

            choices = getattr(chunk, "choices", None) or []
            if not choices:
                continue
            delta = getattr(choices[0], "delta", None)
            content = getattr(delta, "content", None) if delta else None
            if content:
                yield content
    except LLMError:
        raise
    except Exception as exc:
        raise LLMError(f"LLM streaming failed: {exc}") from exc
