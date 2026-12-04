"""Latest-rule-wins logic (requirement 5). Pure functions so they are easy to test."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .access import AccessScope, access_where


@dataclass(frozen=True)
class Amendment:
    circular_doc_id: int
    amends_group_id: str
    amends_clause: str          # e.g. '4.12' amends 4.12, 4.12.1, 4.12.3 ...
    effective_date: date
    circular_title: str = ""


def clause_matches(amended_clause: str, chunk_clause: str | None) -> bool:
    if not chunk_clause:
        return False
    return chunk_clause == amended_clause or chunk_clause.startswith(amended_clause + ".")


def applicable_amendments(
    amendments: list[Amendment],
    group_id: str,
    chunk_clause: str | None,
    as_on: date,
) -> list[Amendment]:
    """Amendments in force on `as_on` that touch this clause, oldest -> newest.
    The last item is the rule that currently applies."""
    hits = [
        a
        for a in amendments
        if str(a.amends_group_id) == str(group_id)
        and clause_matches(a.amends_clause, chunk_clause)
        and a.effective_date <= as_on
    ]
    return sorted(hits, key=lambda a: a.effective_date)


def load_active_amendments(conn, scope: AccessScope, as_on: date) -> list[Amendment]:
    """Load all ready, current circulars accessible under `scope` and in force on `as_on`."""
    acl_sql, acl_params = access_where(scope, alias="d", as_on=as_on)
    rows = conn.execute(
        f"""
        SELECT d.id, d.title, d.amends_group_id::text AS amends_group_id,
               d.amends_clause, d.effective_date
          FROM documents d
         WHERE {acl_sql}
           AND d.doc_type = 'circular'
           AND d.amends_group_id IS NOT NULL
           AND d.amends_clause IS NOT NULL
           AND d.effective_date IS NOT NULL
        """,
        acl_params,
    ).fetchall()
    return [
        Amendment(
            circular_doc_id=r["id"],
            amends_group_id=r["amends_group_id"],
            amends_clause=r["amends_clause"],
            effective_date=r["effective_date"],
            circular_title=r["title"],
        )
        for r in rows
    ]
