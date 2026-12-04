"""Create demo users and ingest data/sample_pdfs on first start (idempotent)."""
from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from pathlib import Path

from .config import settings
from .db import ensure_schema, get_conn
from .security import hash_password

DEMO_USERS = [
    ("admin@demo", "Project Admin", "admin123", "admin", []),
    ("eng1@demo", "Site Engineer (PKG-1)", "eng123", "engineer", ["PKG-1"]),
    ("eng2@demo", "Site Engineer (PKG-2)", "eng123", "engineer", ["PKG-2"]),
    ("ho@demo", "Head Office Director", "ho123", "head_office", []),
]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _find_sample_dir() -> Path | None:
    candidates = [
        Path(settings.sample_pdfs_dir),
        Path(__file__).resolve().parent.parent.parent / "data" / "sample_pdfs",
    ]
    for p in candidates:
        if (p / "manifest.json").exists():
            return p
    return None


def seed_users() -> int | None:
    admin_id: int | None = None
    with get_conn() as conn:
        for email, name, password, role, packages in DEMO_USERS:
            row = conn.execute("SELECT id FROM users WHERE email = %s", (email,)).fetchone()
            if row:
                uid = row["id"]
            else:
                uid = conn.execute(
                    """
                    INSERT INTO users (email, name, password_hash, role)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id
                    """,
                    (email, name, hash_password(password), role),
                ).fetchone()["id"]
            for pkg in packages:
                conn.execute(
                    "INSERT INTO user_packages (user_id, package) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                    (uid, pkg),
                )
            if role == "admin":
                admin_id = uid
        conn.commit()
    return admin_id


def seed_sample_documents(admin_id: int | None) -> int:
    sample_dir = _find_sample_dir()
    if not sample_dir:
        print("seed: no sample_pdfs/manifest.json found; skipping document seed")
        return 0

    manifest = json.loads((sample_dir / "manifest.json").read_text(encoding="utf-8"))
    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)

    inserted = 0
    with get_conn() as conn:
        # All versions count: a replaced (and possibly renamed) sample must not be seeded again
        existing_rows = conn.execute("SELECT title, original_filename, doc_group_id FROM documents").fetchall()
        title_to_group: dict[str, str] = {r["title"]: str(r["doc_group_id"]) for r in existing_rows}
        seeded_files = {r["original_filename"]: str(r["doc_group_id"]) for r in existing_rows}

        # Two passes: non-circulars first so circulars can resolve amends_title -> amends_group_id
        ordered = [m for m in manifest if m.get("doc_type") != "circular"] + [
            m for m in manifest if m.get("doc_type") == "circular"
        ]

        for item in ordered:
            title = item["title"]
            if title in title_to_group:
                continue
            if item["file"] in seeded_files:
                title_to_group[title] = seeded_files[item["file"]]
                continue
            src = sample_dir / item["file"]
            if not src.exists():
                print(f"seed: missing file {src}, skipping")
                continue

            dest_name = f"{uuid.uuid4()}.pdf"
            dest = upload_dir / dest_name
            shutil.copyfile(src, dest)
            digest = _sha256_file(dest)

            amends_group_id = None
            amends_clause = item.get("amends_clause")
            if item.get("doc_type") == "circular" and item.get("amends_title"):
                amends_group_id = title_to_group.get(item["amends_title"])

            row = conn.execute(
                """
                INSERT INTO documents (
                    title, doc_type, issue_date, effective_date, package,
                    amends_group_id, amends_clause, file_path, original_filename,
                    sha256, status, is_current, uploaded_by
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'queued', TRUE, %s)
                RETURNING doc_group_id
                """,
                (
                    title,
                    item["doc_type"],
                    item.get("issue_date"),
                    item.get("effective_date"),
                    item.get("package", "all"),
                    amends_group_id,
                    amends_clause,
                    str(dest),
                    item["file"],
                    digest,
                    admin_id,
                ),
            ).fetchone()
            title_to_group[title] = str(row["doc_group_id"])
            inserted += 1

        conn.commit()
    return inserted


def main() -> None:
    ensure_schema()
    admin_id = seed_users()
    count = seed_sample_documents(admin_id)
    print(f"seed: users verified, {count} sample documents queued")


if __name__ == "__main__":
    main()
