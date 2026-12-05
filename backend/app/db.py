from contextlib import contextmanager
from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import settings

INIT_SQL_PATH = Path(__file__).resolve().parent.parent / "migrations" / "init.sql"

pool = ConnectionPool(settings.database_url, min_size=1, max_size=10,
                      kwargs={"row_factory": dict_row}, open=False)

# Additive changes for databases created before init.sql gained these (init.sql only runs on a new volume)
SCHEMA_UPGRADES = (
    "ALTER TABLE documents ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ",
)


@contextmanager
def get_conn():
    if pool.closed:
        pool.open()
    with pool.connection() as conn:
        yield conn


def ensure_schema() -> None:
    with get_conn() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('docassist-schema'))")
        exists = conn.execute("SELECT to_regclass('public.users') AS tbl").fetchone()["tbl"]
        if not exists and INIT_SQL_PATH.exists():
            conn.execute(INIT_SQL_PATH.read_text(encoding="utf-8"))
        for statement in SCHEMA_UPGRADES:
            conn.execute(statement)
        conn.commit()
