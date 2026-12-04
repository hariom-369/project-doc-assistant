"""Background indexer. Polls documents WHERE status='queued' using
FOR UPDATE SKIP LOCKED so several workers never take the same document."""
import logging
import time

from .config import settings
from .db import ensure_schema, get_conn
from .services.ingestion.pipeline import process_document

logging.basicConfig(level=logging.INFO, format="%(asctime)s [worker] %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

# A 'processing' row older than the stale window belongs to a worker that died mid-job: take it again.
CLAIM_SQL = """
UPDATE documents SET status='processing', status_reason=NULL, claimed_at=now()
WHERE id = (SELECT id FROM documents
             WHERE status='queued'
                OR (status='processing'
                    AND (claimed_at IS NULL OR claimed_at < now() - make_interval(mins => %s)))
             ORDER BY created_at, id FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING *;
"""


def failure_reason(exc: Exception) -> str:
    """Short, human-readable reason shown to the admin."""
    if isinstance(exc, ValueError):
        return str(exc)[:500]
    return f"Indexing failed ({type(exc).__name__}): {exc}"[:500]


def run_once() -> bool:
    """Claim and process one document. Returns False when the queue is empty."""
    with get_conn() as conn:
        doc = conn.execute(CLAIM_SQL, (settings.stale_job_minutes,)).fetchone()
        conn.commit()
    if not doc:
        return False
    logger.info("Processing document id=%s title=%r v%s", doc["id"], doc["title"], doc["version"])
    try:
        process_document(doc)
        logger.info("Finished document id=%s", doc["id"])
    except Exception as exc:
        logger.exception("Failed document id=%s", doc["id"])
        with get_conn() as conn:
            conn.execute(
                "UPDATE documents SET status='failed', status_reason=%s WHERE id=%s",
                (failure_reason(exc), doc["id"]),
            )
            conn.commit()
    return True


def main() -> None:
    logger.info("Worker started; polling queued documents...")
    schema_ready = False
    while True:
        try:
            if not schema_ready:
                ensure_schema()
                schema_ready = True
            if not run_once():
                time.sleep(2)
        except Exception:
            logger.exception("Worker loop error (database unavailable?); retrying")
            time.sleep(5)


if __name__ == "__main__":
    main()
