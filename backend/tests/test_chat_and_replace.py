from contextlib import contextmanager
from datetime import date

from app.main import app
from app.security import CurrentUser
from app.services.ingestion.chunking import Chunk
from app.services.ingestion import pipeline
from app.services.retrieval.search import RetrievalResult, RetrievedPassage
from app.api import chat as chat_api


def test_core_routes_registered():
    paths = set(app.openapi()["paths"].keys())
    assert "/api/health" in paths
    assert "/api/auth/login" in paths
    assert "/api/documents" in paths
    assert "/api/documents/{doc_id}/replace" in paths
    assert "/api/documents/{doc_id}/file" in paths
    assert "/api/documents/chunks/{chunk_id}/highlight" in paths
    assert "/api/chunks/{chunk_id}/highlight" in paths
    assert "/api/chat/stream" in paths
    assert "/api/chat/ask" in paths
    assert "/api/feedback" in paths
    assert "/api/admin/feedback" in paths


def test_no_guess_gate_skips_llm_call(monkeypatch):
    user = CurrentUser(id=2, role="engineer", packages=("PKG-1",), email="eng1@demo", name="Eng 1")

    class FakeRes:
        def __init__(self, row=None, rows=None):
            self._row = row
            self._rows = rows or []

        def fetchone(self):
            return self._row

        def fetchall(self):
            return self._rows

    class FakeConn:
        def execute(self, sql, params=None):
            if "INSERT INTO conversations" in sql:
                return FakeRes(row={"id": "11111111-1111-1111-1111-111111111111", "as_on_date": None})
            if "FROM messages" in sql:
                return FakeRes(rows=[])
            if "INSERT INTO messages" in sql and "RETURNING id" in sql:
                return FakeRes(row={"id": 42})
            return FakeRes()

        def commit(self):
            pass

    @contextmanager
    def fake_get_conn():
        yield FakeConn()

    monkeypatch.setattr(chat_api, "get_conn", fake_get_conn)
    monkeypatch.setattr(
        chat_api,
        "hybrid_search",
        lambda *a, **kw: RetrievalResult(passages=[], found_relevant=False, best_vector_sim=0.12),
    )

    def fail_if_called(*args, **kwargs):
        raise AssertionError("LLM must NOT be called when retrieval is below relevance threshold")

    monkeypatch.setattr(chat_api, "chat_completion", fail_if_called)

    data = chat_api.ask_non_streaming(
        chat_api.ChatRequest(question="What is the weather on Mars?"),
        debug=1,
        user=user,
    )
    assert data["found_answer"] is False
    assert "could not find" in data["answer"].lower()


def test_verbatim_variant_a_returns_exact_clause_without_llm(monkeypatch):
    user = CurrentUser(id=2, role="engineer", packages=("PKG-1",), email="eng1@demo", name="Eng 1")

    class FakeRes:
        def __init__(self, row=None, rows=None):
            self._row = row
            self._rows = rows or []

        def fetchone(self):
            return self._row

        def fetchall(self):
            return self._rows

    class FakeConn:
        def execute(self, sql, params=None):
            if "INSERT INTO conversations" in sql:
                return FakeRes(row={"id": "22222222-2222-2222-2222-222222222222", "as_on_date": None})
            if "FROM messages" in sql:
                return FakeRes(rows=[])
            if "INSERT INTO messages" in sql and "RETURNING id" in sql:
                return FakeRes(row={"id": 99})
            return FakeRes()

        def commit(self):
            pass

    @contextmanager
    def fake_get_conn():
        yield FakeConn()

    exact_clause = "13.3 Variation Procedure. The Contractor shall respond in writing within 14 days."
    passage = RetrievedPassage(
        chunk_id=7, document_id=1, doc_group_id="g1", document_title="Contract Conditions",
        doc_type="contract_conditions", effective_date=date(2024, 2, 1), package="all",
        page=2, chunk_index=3, chunk_type="text", clause_no="13.3", heading="13.3 Variation Procedure",
        content=exact_clause, meta={}, score=1.0, vector_sim=0.45,
    )

    monkeypatch.setattr(chat_api, "get_conn", fake_get_conn)
    monkeypatch.setattr(
        chat_api,
        "hybrid_search",
        lambda *a, **kw: RetrievalResult(
            passages=[passage], found_relevant=True, best_vector_sim=0.45,
            verbatim_mode=True, clauses_queried=["13.3"],
        ),
    )
    monkeypatch.setattr(
        chat_api,
        "chat_completion",
        lambda *a, **kw: (_ for _ in ()).throw(AssertionError("Verbatim mode should not paraphrase with LLM")),
    )

    data = chat_api.ask_non_streaming(
        chat_api.ChatRequest(question="What does clause 13.3 say?", variant="A"),
        debug=1,
        user=user,
    )
    assert data["found_answer"] is True
    assert exact_clause in data["answer"]
    assert data["citations"][0]["document"] == "Contract Conditions"
    assert data["citations"][0]["page"] == 2


def test_replace_document_swaps_version_and_deletes_old_chunks(monkeypatch):
    executed = []

    class FakeRes:
        def __init__(self, rows=None):
            self._rows = rows or []

        def fetchall(self):
            return self._rows

        def fetchone(self):
            return None  # no newer version is already current

    class FakeConn:
        def execute(self, sql, params=None):
            executed.append((sql.strip(), params))
            if "SELECT id FROM documents" in sql:
                return FakeRes(rows=[{"id": 10}])
            return FakeRes()

        def commit(self):
            executed.append(("COMMIT", None))

    @contextmanager
    def fake_get_conn():
        yield FakeConn()

    monkeypatch.setattr(pipeline, "get_conn", fake_get_conn)
    monkeypatch.setattr(
        pipeline,
        "extract_document_chunks",
        lambda _: (2, [Chunk(text="Updated clause 4.12.3 text", page=1, clause_no="4.12.3")]),
    )
    monkeypatch.setattr(pipeline, "embed_texts", lambda texts: [[0.1] * 384 for _ in texts])

    pipeline.process_document(
        {
            "id": 25,
            "doc_group_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
            "title": "Technical Specification",
            "file_path": "/tmp/v2.pdf",
            "is_current": False,
        }
    )

    sql_text = "\n".join(s for s, _ in executed)
    assert "UPDATE documents SET is_current = FALSE WHERE id = ANY" in sql_text
    assert "DELETE FROM chunks WHERE document_id = ANY" in sql_text
    assert "UPDATE documents SET is_current = TRUE WHERE id = %s" in sql_text
    assert executed[-1][0] == "COMMIT"
