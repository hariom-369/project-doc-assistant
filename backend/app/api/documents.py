from __future__ import annotations

import hashlib
import os
import re
import uuid
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse

from ..config import settings
from ..db import get_conn
from ..security import CurrentUser, get_current_user, require_role
from ..services.highlight import chunk_rects
from ..services.retrieval.access import AccessScope, access_where

router = APIRouter()

ALLOWED_DOC_TYPES = {
    "contract_conditions",
    "technical_specification",
    "quality_manual",
    "circular",
    "minutes",
    "other",
}
CLAUSE_FORMAT_RE = re.compile(r"^\d+(?:\.\d+)*$")
PACKAGE_RE = re.compile(r"^[A-Z0-9][A-Z0-9_-]{0,30}$")


def _parse_optional_date(val: str | None, field_name: str) -> date | None:
    if not val or not val.strip():
        return None
    try:
        return date.fromisoformat(val.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid date format for {field_name}; expected YYYY-MM-DD",
        ) from exc


def _normalise_package(value: str | None) -> str:
    """'all' or an upper-case package code, so 'pkg-1 ' cannot silently hide a document."""
    pkg = (value or "").strip()
    if not pkg or pkg.lower() == "all":
        return "all"
    pkg = pkg.upper()
    if not PACKAGE_RE.match(pkg):
        raise HTTPException(status_code=400, detail="package must be 'all' or a code such as PKG-1")
    return pkg


def _check_amend_fields(conn, amends_group_id: str | None, amends_clause: str | None, effective: date | None) -> None:
    if not amends_group_id or not amends_clause:
        raise HTTPException(status_code=400, detail="Circulars must specify amends_group_id and amends_clause")
    if not CLAUSE_FORMAT_RE.match(amends_clause):
        raise HTTPException(status_code=400, detail="amends_clause must look like 4.12 or 4.12.3")
    if effective is None:
        raise HTTPException(status_code=400, detail="Circulars need an effective_date to take effect")
    try:
        uuid.UUID(amends_group_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="amends_group_id must be a valid UUID") from exc
    target = conn.execute(
        "SELECT doc_type FROM documents WHERE doc_group_id = %s::uuid LIMIT 1", (amends_group_id,)
    ).fetchone()
    if not target:
        raise HTTPException(status_code=400, detail="Target document group for circular not found")
    if target["doc_type"] == "circular":
        raise HTTPException(status_code=400, detail="A circular must amend a base document, not another circular")


def _validate_and_save_pdf(upload: UploadFile) -> tuple[Path, str, str]:
    orig_name = os.path.basename((upload.filename or "document.pdf").replace("\\", "/"))
    orig_name = re.sub(r'[\x00-\x1f"<>|:*?]+', "_", orig_name)[-150:] or "document.pdf"
    if not orig_name.lower().endswith(".pdf") and upload.content_type not in ("application/pdf", "application/x-pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are accepted")

    max_bytes = settings.max_upload_mb * 1024 * 1024
    raw = upload.file.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise HTTPException(status_code=413, detail=f"PDF exceeds max size of {settings.max_upload_mb} MB")
    if not raw.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="Invalid PDF file (missing %PDF- header)")

    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    dest = upload_dir / f"{uuid.uuid4()}.pdf"
    dest.write_bytes(raw)
    digest = hashlib.sha256(raw).hexdigest()
    return dest, orig_name, digest


@router.get("")
def list_documents(user: CurrentUser = Depends(get_current_user)):
    scope = AccessScope(user.role, user.packages)
    with get_conn() as conn:
        if user.role == "admin":
            rows = conn.execute(
                """
                SELECT d.id, d.doc_group_id::text AS doc_group_id, d.version, d.title, d.doc_type,
                       d.issue_date, d.effective_date, d.package,
                       d.amends_group_id::text AS amends_group_id, d.amends_clause,
                       (SELECT t.title FROM documents t WHERE t.doc_group_id = d.amends_group_id
                         ORDER BY t.is_current DESC, t.version DESC LIMIT 1) AS amends_title,
                       d.original_filename, d.page_count, d.status, d.status_reason,
                       d.is_current, d.created_at, d.indexed_at
                  FROM documents d
                 ORDER BY d.created_at DESC, d.version DESC
                """
            ).fetchall()
        else:
            acl_sql, acl_params = access_where(scope, alias="d")
            rows = conn.execute(
                f"""
                SELECT d.id, d.doc_group_id::text AS doc_group_id, d.version, d.title, d.doc_type,
                       d.issue_date, d.effective_date, d.package,
                       d.amends_group_id::text AS amends_group_id, d.amends_clause,
                       d.original_filename, d.page_count, d.status, d.status_reason,
                       d.is_current, d.created_at, d.indexed_at
                  FROM documents d
                 WHERE {acl_sql}
                 ORDER BY d.title ASC
                """,
                acl_params,
            ).fetchall()
    return {"documents": rows}


@router.post("", status_code=201)
def upload_document(
    file: UploadFile = File(...),
    title: str = Form(...),
    doc_type: str = Form(...),
    issue_date: str | None = Form(default=None),
    effective_date: str | None = Form(default=None),
    package: str = Form(default="all"),
    amends_group_id: str | None = Form(default=None),
    amends_clause: str | None = Form(default=None),
    user: CurrentUser = Depends(require_role("admin")),
):
    title = title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Title is required")
    if doc_type not in ALLOWED_DOC_TYPES:
        raise HTTPException(status_code=400, detail=f"Invalid doc_type. Allowed: {sorted(ALLOWED_DOC_TYPES)}")

    pkg = _normalise_package(package)
    iss_dt = _parse_optional_date(issue_date, "issue_date")
    eff_dt = _parse_optional_date(effective_date, "effective_date")

    am_grp = amends_group_id.strip() if amends_group_id and amends_group_id.strip() else None
    am_cl = amends_clause.strip() if amends_clause and amends_clause.strip() else None

    if doc_type == "circular":
        with get_conn() as conn:
            _check_amend_fields(conn, am_grp, am_cl, eff_dt)
    else:
        am_grp = None
        am_cl = None

    dest, orig_name, digest = _validate_and_save_pdf(file)
    try:
        with get_conn() as conn:
            row = conn.execute(
                """
                INSERT INTO documents (
                    title, doc_type, issue_date, effective_date, package,
                    amends_group_id, amends_clause, file_path, original_filename,
                    sha256, status, is_current, uploaded_by
                )
                VALUES (%s, %s, %s, %s, %s, %s::uuid, %s, %s, %s, %s, 'queued', TRUE, %s)
                RETURNING id, doc_group_id::text AS doc_group_id, version, title, doc_type,
                          issue_date, effective_date, package, amends_group_id::text AS amends_group_id,
                          amends_clause, original_filename, status, is_current, created_at
                """,
                (title, doc_type, iss_dt, eff_dt, pkg, am_grp, am_cl, str(dest), orig_name, digest, user.id),
            ).fetchone()
            conn.commit()
    except Exception:
        dest.unlink(missing_ok=True)
        raise

    return {"document": row}


@router.post("/{doc_id}/replace", status_code=201)
def replace_document(
    doc_id: int,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    issue_date: str | None = Form(default=None),
    effective_date: str | None = Form(default=None),
    package: str | None = Form(default=None),
    amends_group_id: str | None = Form(default=None),
    amends_clause: str | None = Form(default=None),
    user: CurrentUser = Depends(require_role("admin")),
):
    dest, orig_name, digest = _validate_and_save_pdf(file)
    try:
        with get_conn() as conn:
            old = conn.execute("SELECT * FROM documents WHERE id = %s", (doc_id,)).fetchone()
            if not old:
                raise HTTPException(status_code=404, detail="Document not found")
            # Lock the version chain so two simultaneous uploads cannot take the same version number
            conn.execute(
                "SELECT id FROM documents WHERE doc_group_id = %s ORDER BY id FOR UPDATE", (old["doc_group_id"],)
            )
            if not old["is_current"]:
                raise HTTPException(status_code=409, detail="Only the current version can be replaced")
            pending = conn.execute(
                """SELECT 1 FROM documents
                    WHERE doc_group_id = %s AND id <> %s AND NOT is_current AND status IN ('queued','processing')""",
                (old["doc_group_id"], doc_id),
            ).fetchone()
            if pending:
                raise HTTPException(status_code=409, detail="A replacement for this document is already being indexed")

            max_ver = conn.execute(
                "SELECT COALESCE(MAX(version), 1) AS mv FROM documents WHERE doc_group_id = %s",
                (old["doc_group_id"],),
            ).fetchone()["mv"]

            new_title = title.strip() if title and title.strip() else old["title"]
            new_pkg = _normalise_package(package) if package and package.strip() else old["package"]
            new_issue = _parse_optional_date(issue_date, "issue_date") if issue_date else old["issue_date"]
            new_eff = _parse_optional_date(effective_date, "effective_date") if effective_date else old["effective_date"]
            new_am_grp = (
                amends_group_id.strip()
                if amends_group_id and amends_group_id.strip()
                else (str(old["amends_group_id"]) if old["amends_group_id"] else None)
            )
            new_am_cl = (
                amends_clause.strip()
                if amends_clause and amends_clause.strip()
                else old["amends_clause"]
            )
            if old["doc_type"] == "circular":
                _check_amend_fields(conn, new_am_grp, new_am_cl, new_eff)
            else:
                new_am_grp = new_am_cl = None

            row = conn.execute(
                """
                INSERT INTO documents (
                    doc_group_id, version, title, doc_type, issue_date, effective_date, package,
                    amends_group_id, amends_clause, file_path, original_filename,
                    sha256, status, is_current, uploaded_by
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s::uuid, %s, %s, %s, %s, 'queued', FALSE, %s)
                RETURNING id, doc_group_id::text AS doc_group_id, version, title, doc_type,
                          issue_date, effective_date, package, amends_group_id::text AS amends_group_id,
                          amends_clause, original_filename, status, is_current, created_at
                """,
                (
                    old["doc_group_id"],
                    max_ver + 1,
                    new_title,
                    old["doc_type"],
                    new_issue,
                    new_eff,
                    new_pkg,
                    new_am_grp,
                    new_am_cl,
                    str(dest),
                    orig_name,
                    digest,
                    user.id,
                ),
            ).fetchone()
            conn.commit()
    except Exception:
        dest.unlink(missing_ok=True)
        raise

    return {"document": row}


def _check_doc_access(conn, doc_id: int, user: CurrentUser) -> dict:
    scope = AccessScope(user.role, user.packages)
    if user.role == "admin":
        row = conn.execute("SELECT * FROM documents WHERE id = %s", (doc_id,)).fetchone()
    else:
        acl_sql, acl_params = access_where(scope, alias="d")
        row = conn.execute(
            f"SELECT d.* FROM documents d WHERE d.id = %(doc_id)s AND {acl_sql}",
            {**acl_params, "doc_id": doc_id},
        ).fetchone()
    if not row:
        # Always 404 (not 403) so restricted document existence is never leaked
        raise HTTPException(status_code=404, detail="Document not found")
    return row


@router.get("/{doc_id}/file")
def get_document_file(doc_id: int, user: CurrentUser = Depends(get_current_user)):
    with get_conn() as conn:
        doc = _check_doc_access(conn, doc_id, user)
    path = Path(doc["file_path"])
    if not path.exists():
        raise HTTPException(status_code=404, detail="Document file missing on disk")
    return FileResponse(
        path=str(path),
        media_type="application/pdf",
        filename=doc["original_filename"],
        content_disposition_type="inline",
    )


def compute_chunk_highlight(conn, chunk_id: int, user: CurrentUser) -> dict:
    scope = AccessScope(user.role, user.packages)
    if user.role == "admin":
        row = conn.execute(
            """
            SELECT c.id AS chunk_id, c.document_id, c.page_start AS page,
                   c.chunk_type, c.content, c.meta, d.file_path
              FROM chunks c
              JOIN documents d ON d.id = c.document_id
             WHERE c.id = %s
            """,
            (chunk_id,),
        ).fetchone()
    else:
        acl_sql, acl_params = access_where(scope, alias="d")
        row = conn.execute(
            f"""
            SELECT c.id AS chunk_id, c.document_id, c.page_start AS page,
                   c.chunk_type, c.content, c.meta, d.file_path
              FROM chunks c
              JOIN documents d ON d.id = c.document_id
             WHERE c.id = %(chunk_id)s AND {acl_sql}
            """,
            {**acl_params, "chunk_id": chunk_id},
        ).fetchone()

    if not row:
        raise HTTPException(status_code=404, detail="Chunk not found")

    path = Path(row["file_path"])
    if not path.exists():
        raise HTTPException(status_code=404, detail="PDF file not found")

    import fitz

    doc = fitz.open(str(path))
    try:
        page_idx = max(0, min(row["page"] - 1, len(doc) - 1))
        page = doc[page_idx]
        page_w = float(page.rect.width)
        page_h = float(page.rect.height)
        rects = chunk_rects(page, row["chunk_type"], row["content"], row["meta"] or {})
    finally:
        doc.close()

    return {
        "chunk_id": row["chunk_id"],
        "document_id": row["document_id"],
        "page": row["page"],
        "page_width": page_w,
        "page_height": page_h,
        "rects": rects,
    }


@router.get("/chunks/{chunk_id}/highlight")
def get_chunk_highlight(chunk_id: int, user: CurrentUser = Depends(get_current_user)):
    with get_conn() as conn:
        return compute_chunk_highlight(conn, chunk_id, user)
