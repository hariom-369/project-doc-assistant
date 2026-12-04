from __future__ import annotations

import json
import logging
import re
import time
import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..config import settings
from ..db import get_conn
from ..security import CurrentUser, get_current_user
from ..services.llm.citations import Passage, resolve_citations, uncited_sentences
from ..services.llm.client import LLMError, chat_completion, stream_chat_completion
from ..services.llm.prompts import (
    CITATION_REMINDER,
    CONFLICT_INSTRUCTION,
    NOT_FOUND_MESSAGE,
    SYSTEM_PROMPT,
    format_passages_for_prompt,
    passage_flags,
)
from ..services.llm.rewrite import rewrite_followup
from ..services.retrieval.access import AccessScope, package_where
from ..services.retrieval.amendments import clause_matches
from ..services.retrieval.search import RetrievalResult, RetrievedPassage, hybrid_search

logger = logging.getLogger(__name__)
router = APIRouter()

NOT_FOUND = "NOT_FOUND"
HIDDEN_MESSAGE = "This answer is hidden because it used a document you can no longer access."
MAX_QUESTION_CHARS = 2000


class ConversationCreate(BaseModel):
    as_on_date: date | None = None


class ConversationPatch(BaseModel):
    as_on_date: date | None = None


class ChatRequest(BaseModel):
    conversation_id: str | None = None
    question: str = Field(..., max_length=MAX_QUESTION_CHARS)
    as_on_date: date | None = None
    variant: str | None = None


def _require_uuid(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Conversation not found") from exc


def _passage_to_dict(sid: str, p: RetrievedPassage) -> dict:
    return {
        "sid": sid,
        "chunk_id": p.chunk_id,
        "document_id": p.document_id,
        "document": p.document_title,
        "doc_type": p.doc_type,
        "effective_date": str(p.effective_date) if p.effective_date else None,
        "package": p.package,
        "page": p.page,
        "clause_no": p.clause_no,
        "chunk_type": p.chunk_type,
        "amended_by": p.amended_by,
        "superseded_by": p.superseded_by,
        "not_in_force": p.not_in_force,
        "score": p.score,
        "vector_sim": p.vector_sim,
        "snippet": p.content[:320],
        "matched_table_rows": p.matched_table_rows,
    }


def _conflict_to_dict(c) -> dict:
    return {
        "passage_a_id": c.passage_a_id,
        "passage_b_id": c.passage_b_id,
        "title_a": c.title_a,
        "date_a": c.date_a,
        "title_b": c.title_b,
        "date_b": c.date_b,
        "reason": c.reason,
    }


def _sids(passages: list[RetrievedPassage]) -> dict[int, str]:
    return {p.chunk_id: f"S{idx}" for idx, p in enumerate(passages, start=1)}


def _build_verbatim_raw_answer(retrieval: RetrievalResult, passages: list[RetrievedPassage]) -> str | None:
    """Variant A: quote the clause text straight from the database, never through the LLM."""
    named = [p for p in passages if any(clause_matches(c, p.clause_no) for c in retrieval.clauses_queried)]
    matching = [p for p in named if p.doc_type != "circular"] or named
    if not matching:
        return None

    sid_by_chunk = _sids(passages)
    parts: list[str] = []
    for p in matching:
        header = f"Clause {p.clause_no} ({p.document_title}, p.{p.page}){passage_flags(p)}"
        parts.append(f"{header}:\n\"{p.content}\" [{sid_by_chunk[p.chunk_id]}]")

    # Quote the circular currently in force for each amended clause shown above
    latest_ids = {p.amending_doc_ids[-1] for p in matching if p.amending_doc_ids}
    for cp in passages:
        if cp.document_id in latest_ids and cp not in matching:
            eff = f"effective {cp.effective_date}" if cp.effective_date else ""
            parts.append(f"Applicable amendment — {cp.document_title} ({eff}):\n\"{cp.content}\" [{sid_by_chunk[cp.chunk_id]}]")
    return "\n\n".join(parts)


def _build_conflict_raw_answer(retrieval: RetrievalResult) -> str | None:
    """Variant D: show both sides with their dates; the choice is never delegated to the LLM."""
    sid_by_chunk = _sids(retrieval.passages)
    by_id = {p.chunk_id: p for p in retrieval.passages}
    ids = list(dict.fromkeys(i for c in retrieval.conflicts for i in (c.passage_a_id, c.passage_b_id)))
    shown = [by_id[i] for i in ids if i in by_id]
    if len(shown) < 2:
        return None
    parts = ["These documents of equal rank conflict and no circular settles the difference, so both are shown:"]
    for p in shown:
        eff = f"effective {p.effective_date}" if p.effective_date else "effective date not stated"
        parts.append(f"{p.document_title} ({eff}):\n\"{p.content}\" [{sid_by_chunk[p.chunk_id]}]")
    parts.append("Differences: " + "; ".join(c.reason for c in retrieval.conflicts))
    return "\n\n".join(parts)


def _direct_answer(retrieval: RetrievalResult) -> str | None:
    """Answers that must not involve the LLM. Returns None when the LLM should write the answer."""
    if not retrieval.found_relevant:
        return NOT_FOUND
    if retrieval.verbatim_mode:
        return _build_verbatim_raw_answer(retrieval, retrieval.passages)
    if retrieval.conflicts:
        return _build_conflict_raw_answer(retrieval)
    return None


def _is_not_found(text: str) -> bool:
    cleaned = text.strip().strip("*`\"' ").upper()
    return not cleaned or (cleaned.startswith(NOT_FOUND) and len(cleaned) < 80)


def _filter_history(conn, scope: AccessScope, rows: list[dict]) -> list[dict]:
    """Stored answers obey today's access rules too (a user's packages may have changed)."""
    def doc_ids(m: dict) -> set[int]:
        items = list(m.get("retrieved") or []) + list(m.get("citations") or [])
        return {i["document_id"] for i in items if isinstance(i, dict) and i.get("document_id")}

    wanted: set[int] = set()
    for m in rows:
        wanted |= doc_ids(m)
    if not wanted or scope.sees_everything:
        return rows
    pkg_sql, pkg_params = package_where(scope, alias="d")
    allowed = {
        r["id"]
        for r in conn.execute(
            f"SELECT d.id FROM documents d WHERE d.id = ANY(%(ids)s) AND {pkg_sql}",
            {**pkg_params, "ids": list(wanted)},
        ).fetchall()
    }
    out = []
    for m in rows:
        if doc_ids(m) - allowed:
            m = {**m, "content": HIDDEN_MESSAGE, "citations": [], "retrieved": []}
        out.append(m)
    return out


def _prepare_turn(user: CurrentUser, body: ChatRequest) -> dict:
    question = (body.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question cannot be empty")
    scope = AccessScope(user.role, user.packages)

    with get_conn() as conn:
        if body.conversation_id:
            conv_uuid = _require_uuid(body.conversation_id)
            conv = conn.execute(
                "SELECT id::text AS id, user_id, as_on_date FROM conversations WHERE id = %s::uuid",
                (conv_uuid,),
            ).fetchone()
            if not conv or conv["user_id"] != user.id:
                raise HTTPException(status_code=404, detail="Conversation not found")
            conv_id = conv["id"]
            eff_as_on = body.as_on_date if body.as_on_date is not None else conv["as_on_date"]
            if body.as_on_date is not None and body.as_on_date != conv["as_on_date"]:
                conn.execute(
                    "UPDATE conversations SET as_on_date = %s WHERE id = %s::uuid",
                    (body.as_on_date, conv_id),
                )
        else:
            conv = conn.execute(
                "INSERT INTO conversations (user_id, as_on_date) VALUES (%s, %s) RETURNING id::text AS id, as_on_date",
                (user.id, body.as_on_date),
            ).fetchone()
            conv_id = conv["id"]
            eff_as_on = conv["as_on_date"]

        history = conn.execute(
            """
            SELECT role, content, citations, retrieved FROM messages
             WHERE conversation_id = %s::uuid
             ORDER BY id DESC
             LIMIT 8
            """,
            (conv_id,),
        ).fetchall()
        history = _filter_history(conn, scope, list(reversed(history)))
        history = [m for m in history if m["content"] != HIDDEN_MESSAGE]

        conn.execute(
            "INSERT INTO messages (conversation_id, role, content) VALUES (%s::uuid, 'user', %s)",
            (conv_id, question),
        )
        conn.commit()

    # The rewrite is a network call: no database connection is held while waiting for it
    standalone_q = rewrite_followup(history, question) if history else question

    t0 = time.perf_counter()
    with get_conn() as conn:
        retrieval = hybrid_search(conn, scope, standalone_q, as_on=eff_as_on, variant=body.variant)
    retrieval_ms = int((time.perf_counter() - t0) * 1000)

    passage_list = retrieval.passages
    cite_map = {
        f"S{idx}": Passage(
            sid=f"S{idx}",
            chunk_id=p.chunk_id,
            document_id=p.document_id,
            document_title=p.document_title,
            page=p.page,
        )
        for idx, p in enumerate(passage_list, start=1)
    }
    sources = [_passage_to_dict(f"S{idx}", p) for idx, p in enumerate(passage_list, start=1)]

    return {
        "conversation_id": conv_id,
        "question": question,
        "standalone_question": standalone_q,
        "as_on_date": str(eff_as_on) if eff_as_on else None,
        "retrieval": retrieval,
        "retrieval_ms": retrieval_ms,
        "cite_map": cite_map,
        "sources": sources,
    }


def _build_llm_messages(question: str, retrieval: RetrievalResult, as_on: str | None = None) -> list[dict]:
    sys_prompt = SYSTEM_PROMPT
    if retrieval.conflicts:
        sys_prompt += CONFLICT_INSTRUCTION
    context_text = format_passages_for_prompt(
        retrieval.passages,
        conflicts=retrieval.conflicts,
        show_table_rows=settings.enable_variant_b,
    )
    date_line = f"Answer as on {as_on}." if as_on else f"Today is {date.today()}."
    user_content = f"{date_line}\nQuestion: {question}\n\nNumbered Passages:\n{context_text}"
    return [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": user_content},
    ]


def _retry_if_uncited(messages: list[dict], raw_text: str, usage: dict) -> str:
    """One stricter second attempt when some factual sentence carries no [S#] tag."""
    if _is_not_found(raw_text) or not uncited_sentences(raw_text):
        return raw_text
    retry_msgs = messages + [
        {"role": "assistant", "content": raw_text},
        {"role": "user", "content": CITATION_REMINDER},
    ]
    try:
        res = chat_completion(retry_msgs)
    except LLMError as exc:
        logger.warning("Citation retry skipped: %s", exc)
        return raw_text
    usage["tokens_in"] = usage.get("tokens_in", 0) + res.tokens_in
    usage["tokens_out"] = usage.get("tokens_out", 0) + res.tokens_out
    usage["cost_usd"] = round(usage.get("cost_usd", 0.0) + res.cost_usd, 6)
    if res.text and (_is_not_found(res.text) or len(uncited_sentences(res.text)) < len(uncited_sentences(raw_text))):
        return res.text
    return raw_text


def _finalize_and_save(ctx: dict, raw_text: str, llm_ms: int, usage: dict) -> dict:
    retrieval: RetrievalResult = ctx["retrieval"]
    sources: list[dict] = ctx["sources"]
    cleaned = (raw_text or "").strip()

    citations: list[dict] = []
    invalid_tags: list[str] = []
    rendered = NOT_FOUND_MESSAGE
    found_answer = retrieval.found_relevant and not _is_not_found(cleaned)
    if found_answer:
        cleaned = re.sub(r"\bNOT_FOUND\b", "", cleaned).strip()
        rendered, citations, invalid_tags = resolve_citations(cleaned, ctx["cite_map"])
        # An answer with no passage behind it is a guess, so it is not shown
        found_answer = bool(citations)
    if not found_answer:
        rendered, citations = NOT_FOUND_MESSAGE, []

    retrieved_meta = [{k: v for k, v in s.items() if k != "matched_table_rows"} for s in sources]
    tokens_in = int(usage.get("tokens_in", 0))
    tokens_out = int(usage.get("tokens_out", 0))
    cost_usd = float(usage.get("cost_usd", 0.0))

    with get_conn() as conn:
        msg_row = conn.execute(
            """
            INSERT INTO messages (conversation_id, role, content, citations, retrieved, found_answer)
            VALUES (%s::uuid, 'assistant', %s, %s::jsonb, %s::jsonb, %s)
            RETURNING id
            """,
            (ctx["conversation_id"], rendered, json.dumps(citations), json.dumps(retrieved_meta), found_answer),
        ).fetchone()
        msg_id = msg_row["id"]
        conn.execute(
            """
            INSERT INTO query_log (message_id, retrieval_ms, llm_ms, tokens_in, tokens_out, cost_usd)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (msg_id, ctx["retrieval_ms"], llm_ms, tokens_in, tokens_out, cost_usd),
        )
        conn.commit()

    cited_chunks = {c["chunk_id"] for c in citations}
    table_rows = [
        {"document": s["document"], "page": s["page"], "rows": s["matched_table_rows"]}
        for s in sources
        if s.get("matched_table_rows") and s["chunk_id"] in cited_chunks
    ]
    conflicts = [_conflict_to_dict(c) for c in retrieval.conflicts] if found_answer else []

    return {
        "conversation_id": ctx["conversation_id"],
        "message_id": msg_id,
        "content": rendered,
        "citations": citations,
        "found_answer": found_answer,
        "invalid_tags": invalid_tags,
        "closest_passages": sources[:5] if not found_answer else [],
        "retrieved": sources[:5],
        "conflicts": conflicts,
        "table_rows": table_rows,
        "verbatim_mode": retrieval.verbatim_mode,
        "metrics": {
            "retrieval_ms": ctx["retrieval_ms"],
            "llm_ms": llm_ms,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "cost_usd": cost_usd,
        },
    }


@router.get("/conversations")
def list_conversations(user: CurrentUser = Depends(get_current_user)):
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT c.id::text AS id, c.as_on_date, c.created_at,
                   (SELECT m.content FROM messages m
                     WHERE m.conversation_id = c.id AND m.role = 'user'
                     ORDER BY m.id ASC LIMIT 1) AS first_question
              FROM conversations c
             WHERE c.user_id = %s
             ORDER BY c.created_at DESC
             LIMIT 50
            """,
            (user.id,),
        ).fetchall()
    return {"conversations": rows}


@router.post("/conversations", status_code=201)
def create_conversation(body: ConversationCreate, user: CurrentUser = Depends(get_current_user)):
    with get_conn() as conn:
        row = conn.execute(
            """
            INSERT INTO conversations (user_id, as_on_date)
            VALUES (%s, %s)
            RETURNING id::text AS id, as_on_date, created_at
            """,
            (user.id, body.as_on_date),
        ).fetchone()
        conn.commit()
    return {"conversation": row}


@router.patch("/conversations/{conv_id}")
def update_conversation(conv_id: str, body: ConversationPatch, user: CurrentUser = Depends(get_current_user)):
    conv_id = _require_uuid(conv_id)
    with get_conn() as conn:
        row = conn.execute(
            """
            UPDATE conversations
               SET as_on_date = %s
             WHERE id = %s::uuid AND user_id = %s
            RETURNING id::text AS id, as_on_date, created_at
            """,
            (body.as_on_date, conv_id, user.id),
        ).fetchone()
        conn.commit()
    if not row:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"conversation": row}


@router.get("/conversations/{conv_id}/messages")
def get_conversation_messages(conv_id: str, user: CurrentUser = Depends(get_current_user)):
    conv_id = _require_uuid(conv_id)
    with get_conn() as conn:
        conv = conn.execute(
            "SELECT id::text AS id, user_id, as_on_date FROM conversations WHERE id = %s::uuid",
            (conv_id,),
        ).fetchone()
        if not conv or conv["user_id"] != user.id:
            raise HTTPException(status_code=404, detail="Conversation not found")
        rows = conn.execute(
            """
            SELECT m.id, m.role, m.content, m.citations, m.retrieved, m.found_answer, m.created_at,
                   f.rating AS user_rating, f.comment AS user_comment
              FROM messages m
              LEFT JOIN feedback f ON f.message_id = m.id AND f.user_id = %s
             WHERE m.conversation_id = %s::uuid
             ORDER BY m.id ASC
            """,
            (user.id, conv_id),
        ).fetchall()
        rows = _filter_history(conn, AccessScope(user.role, user.packages), rows)
    return {"conversation": conv, "messages": rows}


@router.post("/ask")
def ask_non_streaming(
    body: ChatRequest,
    debug: int = Query(default=0),
    user: CurrentUser = Depends(get_current_user),
):
    ctx = _prepare_turn(user, body)
    retrieval: RetrievalResult = ctx["retrieval"]

    llm_ms = 0
    usage: dict = {}
    raw_text = _direct_answer(retrieval)
    if raw_text is None:
        messages = _build_llm_messages(ctx["standalone_question"], retrieval, ctx["as_on_date"])
        t1 = time.perf_counter()
        try:
            res = chat_completion(messages)
        except LLMError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        usage = {"tokens_in": res.tokens_in, "tokens_out": res.tokens_out, "cost_usd": res.cost_usd}
        raw_text = _retry_if_uncited(messages, res.text, usage)
        llm_ms = int((time.perf_counter() - t1) * 1000)

    final_data = _finalize_and_save(ctx, raw_text, llm_ms, usage)

    resp = {
        "conversation_id": final_data["conversation_id"],
        "message_id": final_data["message_id"],
        "answer": final_data["content"],
        "citations": final_data["citations"],
        "found_answer": final_data["found_answer"],
        "closest_passages": final_data["closest_passages"],
        "conflicts": final_data["conflicts"],
        "table_rows": final_data["table_rows"],
        "verbatim_mode": final_data["verbatim_mode"],
        "metrics": final_data["metrics"],
    }
    if debug:
        resp["standalone_question"] = ctx["standalone_question"]
        resp["retrieved"] = final_data["retrieved"]
        resp["invalid_tags"] = final_data["invalid_tags"]
        resp["best_vector_sim"] = retrieval.best_vector_sim
    return resp


@router.post("/retrieve")
def retrieve_only(body: ChatRequest, user: CurrentUser = Depends(get_current_user)):
    """Retrieval without the LLM (used by the evaluation script when no key is configured).
    Applies the caller's access scope exactly like chat does, and stores nothing."""
    scope = AccessScope(user.role, user.packages)
    with get_conn() as conn:
        result = hybrid_search(conn, scope, body.question.strip(), as_on=body.as_on_date, variant=body.variant)
    return {
        "found_relevant": result.found_relevant,
        "best_vector_sim": result.best_vector_sim,
        "retrieved": [_passage_to_dict(f"S{i}", p) for i, p in enumerate(result.passages, start=1)],
    }


def _sse_event(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def _hold_back(text: str) -> bool:
    """True while the stream could still turn out to be the NOT_FOUND sentinel."""
    head = text.lstrip("*`\"' \n").upper()
    return NOT_FOUND.startswith(head) or head.startswith(NOT_FOUND)


@router.post("/stream")
def stream_chat(body: ChatRequest, user: CurrentUser = Depends(get_current_user)):
    ctx = _prepare_turn(user, body)
    retrieval: RetrievalResult = ctx["retrieval"]

    def event_gen():
        yield _sse_event(
            "sources",
            {
                "conversation_id": ctx["conversation_id"],
                "standalone_question": ctx["standalone_question"],
                "as_on_date": ctx["as_on_date"],
                "sources": ctx["sources"],
                "found_relevant": retrieval.found_relevant,
                "verbatim_mode": retrieval.verbatim_mode,
                "conflicts": [_conflict_to_dict(c) for c in retrieval.conflicts],
            },
        )
        try:
            llm_ms = 0
            usage: dict = {}
            raw_text = _direct_answer(retrieval)
            if raw_text is not None:
                preview = NOT_FOUND_MESSAGE if raw_text == NOT_FOUND else resolve_citations(raw_text, ctx["cite_map"])[0]
                yield _sse_event("token", {"delta": preview})
            else:
                messages = _build_llm_messages(ctx["standalone_question"], retrieval, ctx["as_on_date"])
                t1 = time.perf_counter()
                accumulated = ""
                released = False
                for delta in stream_chat_completion(messages, usage_out=usage):
                    accumulated += delta
                    if released:
                        yield _sse_event("token", {"delta": delta})
                    elif not _hold_back(accumulated):
                        released = True
                        yield _sse_event("token", {"delta": accumulated})
                raw_text = _retry_if_uncited(messages, accumulated, usage)
                llm_ms = int((time.perf_counter() - t1) * 1000)

            yield _sse_event("final", _finalize_and_save(ctx, raw_text, llm_ms, usage))
            yield _sse_event("done", {"ok": True})
        except LLMError as exc:
            yield _sse_event("error", {"detail": str(exc)})
            yield _sse_event("done", {"ok": False})
        except Exception:
            logger.exception("Streaming answer failed")
            yield _sse_event("error", {"detail": "Something went wrong while answering. Please try again."})
            yield _sse_event("done", {"ok": False})

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
