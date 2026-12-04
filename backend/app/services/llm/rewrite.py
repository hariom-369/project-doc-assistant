"""Follow-up question rewriting using recent conversation turns (Phase 6)."""
from __future__ import annotations

import logging

from .client import LLMError, chat_completion
from .prompts import REWRITE_PROMPT

logger = logging.getLogger(__name__)


def _fallback(history: list[dict], question: str) -> str:
    """Without an LLM, a short follow-up borrows the previous question so retrieval has context."""
    previous = next((m["content"] for m in reversed(history) if m["role"] == "user"), "")
    if previous and len(question.split()) <= 5:
        return f"{previous} {question}"
    return question


def rewrite_followup(history: list[dict], question: str) -> str:
    """Rewrite a follow-up question like 'and for DBM?' into a standalone question."""
    q = (question or "").strip()
    if not history:
        return q

    recent = history[-8:]  # up to last ~4 turns
    conv_lines = []
    for msg in recent:
        role = "User" if msg["role"] == "user" else "Assistant"
        conv_lines.append(f"{role}: {msg['content'][:400]}")
    conv_text = "\n".join(conv_lines)

    messages = [
        {"role": "system", "content": REWRITE_PROMPT},
        {"role": "user", "content": f"Conversation history:\n{conv_text}\n\nLast question: {q}"},
    ]
    try:
        lines = [ln.strip() for ln in chat_completion(messages).text.splitlines() if ln.strip()]
    except LLMError as exc:
        logger.warning("Follow-up rewrite skipped (%s)", exc)
        return _fallback(recent, q)
    rewritten = lines[0].strip().strip('"').strip("'") if lines else ""
    return rewritten[:600] or q
