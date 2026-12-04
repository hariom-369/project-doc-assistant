"""End-to-end document indexing pipeline & atomic version replacement (Phase 3 & Phase 7)."""
from __future__ import annotations

import json

from ...db import get_conn
from .embeddings import embed_texts, to_pgvector
from .extract import extract_document_chunks


def build_embedding_input(title: str, clause_no: str | None, text: str) -> str:
    clause_part = f"clause {clause_no}" if clause_no else "general"
    return f"{title} | {clause_part} | {text}"


def _clean(text: str | None) -> str | None:
    return text.replace("\x00", "") if text else text  # PostgreSQL rejects NUL bytes


def process_document(doc: dict) -> None:
    page_count, chunks = extract_document_chunks(doc["file_path"])
    vectors = embed_texts([build_embedding_input(doc["title"], c.clause_no, c.text) for c in chunks])

    with get_conn() as conn:
        # Serialise swaps inside one version chain (two replacements may finish out of order)
        conn.execute(
            "SELECT id FROM documents WHERE doc_group_id = %s ORDER BY id FOR UPDATE",
            (doc["doc_group_id"],),
        )
        # Idempotency: remove any partial/prior chunks for this exact document_id
        conn.execute("DELETE FROM chunks WHERE document_id = %s", (doc["id"],))

        newer = None
        if not doc["is_current"]:
            newer = conn.execute(
                "SELECT version FROM documents WHERE doc_group_id = %s AND is_current AND version > %s",
                (doc["doc_group_id"], doc.get("version", 1)),
            ).fetchone()
        if newer:
            # A later version is already serving: this one must never take over or leave chunks behind
            conn.execute(
                "UPDATE documents SET status='ready', status_reason=%s, page_count=%s, indexed_at=now() WHERE id=%s",
                (f"Superseded by v{newer['version']} before indexing finished", page_count, doc["id"]),
            )
            conn.commit()
            return

        for idx, (chunk, vec) in enumerate(zip(chunks, vectors)):
            conn.execute(
                """
                INSERT INTO chunks (
                    document_id, chunk_index, page_start, page_end,
                    chunk_type, clause_no, heading, content, meta, embedding
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::vector)
                """,
                (
                    doc["id"],
                    idx,
                    chunk.page,
                    chunk.page,
                    chunk.chunk_type,
                    chunk.clause_no,
                    _clean(chunk.heading),
                    _clean(chunk.text),
                    json.dumps(chunk.meta or {}).replace("\\u0000", ""),
                    to_pgvector(vec),
                ),
            )

        # Atomic version swap when replacing an existing document (Phase 7)
        if not doc["is_current"]:
            old_rows = conn.execute(
                "SELECT id FROM documents WHERE doc_group_id = %s AND id <> %s AND is_current = TRUE",
                (doc["doc_group_id"], doc["id"]),
            ).fetchall()
            if old_rows:
                old_ids = [r["id"] for r in old_rows]
                conn.execute("UPDATE documents SET is_current = FALSE WHERE id = ANY(%s)", (old_ids,))
                conn.execute("DELETE FROM chunks WHERE document_id = ANY(%s)", (old_ids,))
            conn.execute("UPDATE documents SET is_current = TRUE WHERE id = %s", (doc["id"],))

        conn.execute(
            """
            UPDATE documents
               SET page_count = %s, status = 'ready', status_reason = NULL, indexed_at = now()
             WHERE id = %s
            """,
            (page_count, doc["id"]),
        )
        conn.commit()
