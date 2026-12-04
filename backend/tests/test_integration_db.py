"""Integration tests against a real PostgreSQL + pgvector (skipped when none is reachable).

Run inside the stack:  docker compose run --rm backend pytest -q
A separate database (<name>_test) is created and dropped, so app data is never touched.
"""
import uuid
from datetime import date, timedelta
from pathlib import Path

import psycopg
import pytest
from fastapi import HTTPException
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app import db, worker
from app.api import chat as chat_api
from app.api.documents import _check_doc_access, compute_chunk_highlight
from app.config import settings
from app.security import CurrentUser
from app.services.ingestion import pipeline
from app.services.ingestion.chunking import Chunk
from app.services.ingestion.embeddings import to_pgvector
from app.services.retrieval.access import AccessScope
from app.services.retrieval.search import build_search_sqls, hybrid_search

INIT_SQL = Path(__file__).resolve().parents[1] / "migrations" / "init.sql"
ENG1 = AccessScope("engineer", ("PKG-1",))
HO = AccessScope("head_office")
VEC = [1.0] + [0.0] * 383


def _url_for(name: str) -> str:
    return settings.database_url.rsplit("/", 1)[0] + "/" + name


@pytest.fixture(scope="module")
def test_pool():
    name = settings.database_url.rsplit("/", 1)[1].split("?")[0] + "_test"
    try:
        admin = psycopg.connect(settings.database_url, autocommit=True, connect_timeout=3)
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL is not reachable")
    with admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.execute(f'CREATE DATABASE "{name}"')
    with psycopg.connect(_url_for(name), autocommit=True) as conn:
        conn.execute(INIT_SQL.read_text(encoding="utf-8"))
    pool = ConnectionPool(_url_for(name), min_size=1, max_size=4, kwargs={"row_factory": dict_row}, open=True)
    yield pool
    pool.close()
    with psycopg.connect(settings.database_url, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture()
def database(test_pool, monkeypatch):
    monkeypatch.setattr(db, "pool", test_pool)
    with db.get_conn() as conn:
        conn.execute("TRUNCATE query_log, feedback, messages, conversations, chunks, documents RESTART IDENTITY CASCADE")
        conn.commit()
    return test_pool


def add_doc(title, content, *, doc_type="minutes", package="all", clause=None, effective=date(2024, 1, 1),
            group=None, amends=None, amends_clause=None, version=1, current=True, status="ready", path="/nonexistent"):
    group = group or str(uuid.uuid4())
    with db.get_conn() as conn:
        doc = conn.execute(
            """INSERT INTO documents (doc_group_id, version, title, doc_type, issue_date, effective_date, package,
                                      amends_group_id, amends_clause, file_path, original_filename, status, is_current)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (group, version, title, doc_type, effective, effective, package, amends, amends_clause, path,
             "x.pdf", status, current),
        ).fetchone()
        chunk_id = None
        if content:
            chunk_id = conn.execute(
                """INSERT INTO chunks (document_id, chunk_index, page_start, page_end, chunk_type, clause_no,
                                       content, embedding)
                   VALUES (%s,0,1,1,'text',%s,%s,%s::vector) RETURNING id""",
                (doc["id"], clause, content, to_pgvector(VEC)),
            ).fetchone()["id"]
        conn.commit()
    return doc, chunk_id


def search(scope, query, **kw):
    with db.get_conn() as conn:
        return hybrid_search(conn, scope, query, qvec=VEC, **kw)


def test_every_search_path_hides_other_packages(database):
    add_doc("Common", "Batching plant safety rules apply.", clause="7.1")
    _, secret = add_doc("PKG-2 Minutes", "Batching plant operated by Apex Infra.", package="PKG-2", clause="7.1")

    sqls = build_search_sqls(ENG1, ["7.1"])
    extra = {"vector": {"qvec": to_pgvector(VEC)}, "keyword": {"q": "who operates the batching plant"}, "clause": {}}
    with db.get_conn() as conn:
        for mode, (sql, params) in sqls.items():
            ids = [r["id"] for r in conn.execute(sql, {**params, **extra[mode]}).fetchall()]
            assert ids and secret not in ids, mode

    assert secret not in [p.chunk_id for p in search(ENG1, "Who operates the batching plant? clause 7.1").passages]
    assert secret in [p.chunk_id for p in search(HO, "Who operates the batching plant?").passages]


def test_natural_language_question_matches_by_keyword(database):
    _, cid = add_doc("Common", "Nuclear density gauges undergo calibration every six months.")
    sql, params = build_search_sqls(HO, [])["keyword"]
    with db.get_conn() as conn:
        rows = conn.execute(sql, {**params, "q": "How frequently must nuclear gauges be calibrated?"}).fetchall()
    assert [r["id"] for r in rows] == [cid]


def test_restricted_file_and_highlight_are_404(database):
    doc, cid = add_doc("PKG-2 Minutes", "secret", package="PKG-2")
    eng = CurrentUser(id=1, role="engineer", packages=("PKG-1",))
    with db.get_conn() as conn:
        for call in (lambda: _check_doc_access(conn, doc["id"], eng), lambda: compute_chunk_highlight(conn, cid, eng)):
            with pytest.raises(HTTPException) as err:
                call()
            assert err.value.status_code == 404


def test_latest_circular_is_pulled_next_to_the_clause(database):
    spec, spec_chunk = add_doc("Spec", "4.12.3 Density of WMM shall be 98 percent.",
                               doc_type="technical_specification", clause="4.12.3")
    group = str(spec["doc_group_id"])
    add_doc("Circular A", "Density raised to 99 percent.", doc_type="circular", amends=group,
            amends_clause="4.12.3", effective=date(2025, 6, 1))
    add_doc("Circular Future", "Density raised to 100 percent.", doc_type="circular", amends=group,
            amends_clause="4.12.3", effective=date.today() + timedelta(days=400))

    result = search(HO, "What does clause 4.12.3 say?")
    original = next(p for p in result.passages if p.chunk_id == spec_chunk)
    assert original.amended_by.startswith("Circular A")
    assert result.passages[result.passages.index(original) + 1].document_title == "Circular A"

    earlier = search(HO, "What does clause 4.12.3 say?", as_on=date(2025, 1, 1))
    assert [p.document_title for p in earlier.passages] == ["Spec"]
    assert earlier.passages[0].amended_by is None


def test_replacement_swaps_atomically_and_out_of_order_versions_never_win(database, monkeypatch):
    v1, old_chunk = add_doc("Spec", "old wording", doc_type="technical_specification")
    group = str(v1["doc_group_id"])
    v2, _ = add_doc("Spec", None, doc_type="technical_specification", group=group, version=2, current=False,
                    status="processing")
    v3, _ = add_doc("Spec", None, doc_type="technical_specification", group=group, version=3, current=False,
                    status="processing")
    monkeypatch.setattr(pipeline, "embed_texts", lambda texts: [VEC for _ in texts])

    monkeypatch.setattr(pipeline, "extract_document_chunks", lambda _: (1, [Chunk("newest wording", 1)]))
    pipeline.process_document(v3)
    monkeypatch.setattr(pipeline, "extract_document_chunks", lambda _: (1, [Chunk("middle wording", 1)]))
    pipeline.process_document(v2)

    assert [p.content for p in search(HO, "wording").passages] == ["newest wording"]
    with db.get_conn() as conn:
        assert conn.execute("SELECT count(*) AS n FROM chunks").fetchone()["n"] == 1
        current = conn.execute("SELECT version FROM documents WHERE is_current").fetchall()
    assert [r["version"] for r in current] == [3]


def test_failed_replacement_keeps_old_version_and_records_reason(database, monkeypatch):
    v1, _ = add_doc("Spec", "old wording", doc_type="technical_specification")
    add_doc("Spec", None, doc_type="technical_specification", group=str(v1["doc_group_id"]), version=2,
            current=False, status="queued", path="/does/not/exist.pdf")
    assert worker.run_once() is True
    assert [p.content for p in search(HO, "wording").passages] == ["old wording"]
    with db.get_conn() as conn:
        row = conn.execute("SELECT status, status_reason FROM documents WHERE version = 2").fetchone()
    assert row["status"] == "failed" and "missing" in row["status_reason"]


def test_stored_history_is_hidden_after_access_is_removed(database):
    doc, cid = add_doc("PKG-2 Minutes", "secret", package="PKG-2")
    rows = [{"content": "secret answer", "citations": [{"document_id": doc["id"]}], "retrieved": []}]
    with db.get_conn() as conn:
        assert chat_api._filter_history(conn, ENG1, rows)[0]["content"] == chat_api.HIDDEN_MESSAGE
        assert chat_api._filter_history(conn, HO, rows)[0]["content"] == "secret answer"
