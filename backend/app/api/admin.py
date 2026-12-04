from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..config import settings
from ..db import get_conn
from ..security import CurrentUser, require_role

router = APIRouter()


class VariantConfigPatch(BaseModel):
    active_variant: str | None = None
    enable_variant_a: bool | None = None
    enable_variant_b: bool | None = None
    enable_variant_c: bool | None = None
    enable_variant_d: bool | None = None


@router.get("/feedback")
def list_feedback(user: CurrentUser = Depends(require_role("admin"))):
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT f.id, f.message_id, f.rating, f.comment, f.created_at,
                   u.email AS user_email, u.name AS user_name, u.role AS user_role,
                   am.content AS answer, am.found_answer,
                   (SELECT um.content FROM messages um
                     WHERE um.conversation_id = am.conversation_id
                       AND um.id < am.id AND um.role = 'user'
                     ORDER BY um.id DESC LIMIT 1) AS question
              FROM feedback f
              JOIN users u ON u.id = f.user_id
              JOIN messages am ON am.id = f.message_id
             ORDER BY f.created_at DESC
             LIMIT 200
            """
        ).fetchall()
    return {"feedback": rows}


@router.get("/stats")
def get_stats(user: CurrentUser = Depends(require_role("admin"))):
    with get_conn() as conn:
        summary = conn.execute(
            """
            SELECT COUNT(*) AS total_queries,
                   COALESCE(ROUND(AVG(retrieval_ms)), 0) AS avg_retrieval_ms,
                   COALESCE(ROUND(AVG(llm_ms)), 0) AS avg_llm_ms,
                   COALESCE(SUM(tokens_in), 0) AS total_tokens_in,
                   COALESCE(SUM(tokens_out), 0) AS total_tokens_out,
                   COALESCE(SUM(cost_usd), 0) AS total_cost_usd
              FROM query_log
            """
        ).fetchone()
        recent = conn.execute(
            """
            SELECT q.message_id, q.retrieval_ms, q.llm_ms, q.tokens_in, q.tokens_out, q.cost_usd,
                   m.created_at, m.found_answer,
                   u.email AS user_email,
                   (SELECT um.content FROM messages um
                     WHERE um.conversation_id = m.conversation_id
                       AND um.id < m.id AND um.role = 'user'
                     ORDER BY um.id DESC LIMIT 1) AS question
              FROM query_log q
              JOIN messages m ON m.id = q.message_id
              JOIN conversations c ON c.id = m.conversation_id
              JOIN users u ON u.id = c.user_id
             ORDER BY m.created_at DESC
             LIMIT 50
            """
        ).fetchall()
    return {"summary": summary, "recent": recent}


@router.get("/config")
def get_variant_config(user: CurrentUser = Depends(require_role("admin"))):
    return {
        "llm_model": settings.llm_model,
        "embedding_model": settings.embedding_model,
        "active_variant": settings.active_variant,
        "enable_variant_a": settings.enable_variant_a,
        "enable_variant_b": settings.enable_variant_b,
        "enable_variant_c": settings.enable_variant_c,
        "enable_variant_d": settings.enable_variant_d,
    }


@router.patch("/config")
def update_variant_config(body: VariantConfigPatch, user: CurrentUser = Depends(require_role("admin"))):
    if body.active_variant is not None:
        v = body.active_variant.strip().upper()
        if v not in ("A", "B", "C", "D"):
            raise HTTPException(status_code=400, detail="active_variant must be A, B, C, or D")
        settings.active_variant = v
    if body.enable_variant_a is not None:
        settings.enable_variant_a = body.enable_variant_a
    if body.enable_variant_b is not None:
        settings.enable_variant_b = body.enable_variant_b
    if body.enable_variant_c is not None:
        settings.enable_variant_c = body.enable_variant_c
    if body.enable_variant_d is not None:
        settings.enable_variant_d = body.enable_variant_d
    return get_variant_config(user)
