from datetime import date
from fastapi import HTTPException
from app.security import CurrentUser
from app.services.retrieval.access import AccessScope, access_where
from app.services.retrieval.search import build_search_sqls
from app.api.documents import _check_doc_access


def test_head_office_sees_all_ready_current():
    sql, params = access_where(AccessScope("head_office"))
    assert "package" not in sql and params == {}


def test_engineer_limited_to_all_and_own_packages():
    sql, params = access_where(AccessScope("engineer", ("PKG-1",)))
    assert "package = 'all'" in sql and "ANY(%(acl_packages)s)" in sql
    assert params == {"acl_packages": ["PKG-1"]}


def test_engineer_without_packages_gets_only_all():
    _, params = access_where(AccessScope("engineer", ()))
    assert params["acl_packages"] == []


def test_replaced_or_unready_docs_never_pass():
    for scope in (AccessScope("admin"), AccessScope("engineer", ("PKG-1",))):
        sql, _ = access_where(scope)
        assert "status = 'ready'" in sql and "is_current" in sql


def test_as_on_date_filter_embedded_in_sql():
    cutoff = date(2025, 5, 1)
    sql, params = access_where(AccessScope("engineer", ("PKG-1",)), as_on=cutoff)
    assert "effective_date <= %(acl_as_on)s" in sql
    assert params["acl_as_on"] == cutoff


def test_all_hybrid_search_paths_enforce_acl():
    scope = AccessScope("engineer", ("PKG-1",))
    sqls = build_search_sqls(scope, ["4.12.3"], as_on=date(2025, 6, 1))
    for mode in ("vector", "keyword", "clause"):
        sql, params = sqls[mode]
        assert "d.status = 'ready' AND d.is_current" in sql
        assert "d.package = 'all' OR d.package = ANY(%(acl_packages)s)" in sql
        assert params["acl_packages"] == ["PKG-1"]
        assert "acl_as_on" in params


def test_restricted_document_file_check_returns_404_not_403():
    class FakeCursor:
        def fetchone(self):
            return None

    class FakeConn:
        def execute(self, *args, **kwargs):
            return FakeCursor()

    eng1 = CurrentUser(id=2, role="engineer", packages=("PKG-1",))
    try:
        _check_doc_access(FakeConn(), doc_id=99, user=eng1)
        assert False, "Expected 404 HTTPException"
    except HTTPException as exc:
        assert exc.status_code == 404
