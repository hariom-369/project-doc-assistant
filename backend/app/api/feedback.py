from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..db import get_conn
from ..security import CurrentUser, get_current_user

router = APIRouter()


class FeedbackRequest(BaseModel):
    message_id: int
    rating: int = Field(..., ge=-1, le=1)
    comment: str | None = None


@router.post("")
def submit_feedback(body: FeedbackRequest, user: CurrentUser = Depends(get_current_user)):
    if body.rating not in (-1, 1):
        raise HTTPException(status_code=400, detail="rating must be 1 or -1")

    with get_conn() as conn:
        msg = conn.execute(
            """
            SELECT m.id, c.user_id
              FROM messages m
              JOIN conversations c ON c.id = m.conversation_id
             WHERE m.id = %s AND m.role = 'assistant'
            """,
            (body.message_id,),
        ).fetchone()
        if not msg or msg["user_id"] != user.id:
            raise HTTPException(status_code=404, detail="Message not found")

        existing = conn.execute(
            "SELECT id FROM feedback WHERE message_id = %s AND user_id = %s",
            (body.message_id, user.id),
        ).fetchone()
        if existing:
            row = conn.execute(
                """
                UPDATE feedback
                   SET rating = %s, comment = %s
                 WHERE id = %s
                RETURNING id, message_id, rating, comment, created_at
                """,
                (body.rating, body.comment, existing["id"]),
            ).fetchone()
        else:
            row = conn.execute(
                """
                INSERT INTO feedback (message_id, user_id, rating, comment)
                VALUES (%s, %s, %s, %s)
                RETURNING id, message_id, rating, comment, created_at
                """,
                (body.message_id, user.id, body.rating, body.comment),
            ).fetchone()
        conn.commit()
    return {"feedback": row}
