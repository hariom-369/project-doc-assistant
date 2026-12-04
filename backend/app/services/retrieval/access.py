"""Access control applied INSIDE the search SQL (requirement 6).

Every search function must take an AccessScope. There is deliberately no way to
search without one, so a restricted passage can never reach the LLM.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class AccessScope:
    role: str
    packages: tuple[str, ...] = ()

    @property
    def sees_everything(self) -> bool:
        return self.role in ("head_office", "admin")


def package_where(scope: AccessScope, alias: str = "d") -> tuple[str, dict]:
    """Package rule alone (no status/version filter). Used to re-check stored chat history."""
    if scope.sees_everything:
        return "TRUE", {}
    return (
        f"({alias}.package = 'all' OR {alias}.package = ANY(%(acl_packages)s))",
        {"acl_packages": list(scope.packages)},
    )


def access_where(scope: AccessScope, alias: str = "d", as_on: date | None = None) -> tuple[str, dict]:
    """Return (SQL fragment, params) to AND into any query joining documents as `alias`."""
    clauses = [f"{alias}.status = 'ready'", f"{alias}.is_current"]
    params: dict = {}

    if not scope.sees_everything:
        pkg_sql, pkg_params = package_where(scope, alias)
        clauses.append(pkg_sql)
        params.update(pkg_params)

    if as_on is not None:
        # Variant C: a document not yet issued, or not yet effective, on that date must not appear at all
        clauses.append(f"({alias}.effective_date IS NULL OR {alias}.effective_date <= %(acl_as_on)s)")
        clauses.append(f"({alias}.issue_date IS NULL OR {alias}.issue_date <= %(acl_as_on)s)")
        params["acl_as_on"] = as_on

    return " AND ".join(clauses), params
