"""Hybrid search with mandatory SQL ACL, amendment enrichment, and Variants A/B/C/D."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from ...config import settings
from ..ingestion.embeddings import embed_query, to_pgvector
from .access import AccessScope, access_where
from .amendments import Amendment, applicable_amendments, load_active_amendments
from .fusion import rrf_fuse

# Dotted numbers followed by a unit are quantities ("4.5 percent"), not clause references.
_UNITS = r"(?:%|percent|per\s?cent|mm\b|cm\b|m\b|km\b|kn\b|mt\b|cum\b|lux\b|tonnes?\b|days?\b|hours?\b|months?\b|degrees?\b|metres?\b|meters?\b|lakh\b|crore\b)"
CLAUSE_QUERY_RE = re.compile(rf"(?<![\d.+])\d{{1,3}}(?:\.\d{{1,3}}){{1,4}}(?![\d+]|\.\d)(?!\s*{_UNITS})", re.I)
NAMED_CLAUSE_RE = re.compile(r"\bclauses?\s+(\d{1,3}(?:\.\d{1,3}){0,4})(?![\d]|\.\d)", re.I)
VERBATIM_INTENT_RE = re.compile(
    r"\b(what\s+does\s+(?:the\s+)?(?:sub-?)?clause|what\s+is\s+the\s+(?:exact\s+)?(?:text|wording)\s+of\s+clause"
    r"|quote\s+(?:the\s+)?clause|exact\s+text|exact\s+wording|word[\s-]+for[\s-]+word|verbatim"
    r"|(?:state|read|reproduce|show)\s+(?:me\s+)?(?:the\s+)?clause)\b",
    re.I,
)
STOPWORDS = {
    "what", "is", "the", "for", "of", "and", "in", "to", "a", "an", "on", "with", "by", "as",
    "from", "at", "are", "be", "or", "which", "how", "per", "all", "this", "that", "between",
    "does", "do", "say", "about", "when", "who", "where", "must", "shall", "should", "minimum",
    "maximum", "required", "it", "its", "was", "were", "has", "have", "many", "much",
}
SPEC_TOKEN_RE = re.compile(
    r"\b(?:VG-?\d+|M\d{2,}|\d+(?:\.\d+)?\s*(?:%|percent|mm|days|kN|lux|degrees|months|MT|cum))(?!\w)", re.I
)
DOC_TYPE_ALIASES = {
    "contract_conditions": ("contract condition", "conditions of contract", "contract"),
    "technical_specification": ("technical spec", "specification", "tech spec"),
    "quality_manual": ("quality manual", "quality assurance manual", "qa manual"),
}
MAX_VERBATIM_CHUNKS = 20


@dataclass
class RetrievedPassage:
    chunk_id: int
    document_id: int
    doc_group_id: str
    document_title: str
    doc_type: str
    effective_date: date | None
    package: str
    page: int
    chunk_index: int
    chunk_type: str
    clause_no: str | None
    heading: str | None
    content: str
    meta: dict
    score: float
    vector_sim: float = 0.0
    amends_group_id: str | None = None
    amends_clause: str | None = None
    amended_by: str | None = None
    amending_doc_ids: list[int] = field(default_factory=list)   # circulars in force on this clause, oldest first
    superseded_by: str | None = None                            # circular replaced by a later circular
    not_in_force: bool = False                                  # circular whose effective date is in the future
    matched_table_rows: list[dict] = field(default_factory=list)


@dataclass
class ConflictInfo:
    passage_a_id: int
    passage_b_id: int
    title_a: str
    date_a: str
    title_b: str
    date_b: str
    reason: str


@dataclass
class RetrievalResult:
    passages: list[RetrievedPassage]
    found_relevant: bool
    best_vector_sim: float
    verbatim_mode: bool = False
    conflicts: list[ConflictInfo] = field(default_factory=list)
    clauses_queried: list[str] = field(default_factory=list)


def extract_clause_numbers(query: str) -> list[str]:
    q = query or ""
    found = NAMED_CLAUSE_RE.findall(q) + CLAUSE_QUERY_RE.findall(q)
    return list(dict.fromkeys(found))


def is_verbatim_clause_query(query: str, clauses: list[str], variant: str | None = None) -> bool:
    if not clauses or not settings.enable_variant_a:
        return False
    if VERBATIM_INTENT_RE.search(query or ""):
        return True
    return (variant or settings.active_variant).upper() == "A"


def _tokenize(text: str) -> set[str]:
    tokens = re.findall(r"[a-z0-9]+(?:[.\-][a-z0-9]+)*", (text or "").lower())
    return {t for t in tokens if len(t) > 1 and t not in STOPWORDS}


def keyword_coverage(query: str, content: str) -> float:
    """Share of the question's meaningful words that occur in a passage."""
    q = _tokenize(query)
    if len(q) < 3:
        return 0.0
    return len(q & _tokenize(content)) / len(q)


def extract_matching_table_rows(content: str, meta: dict, query: str) -> list[dict]:
    """Variant B helper: find the most relevant table row(s) matching the query."""
    header = meta.get("header") or []
    row_data = meta.get("row_data") or []
    if not header or not row_data:
        # Fallback: parse markdown table lines
        lines = [ln.strip() for ln in (content or "").splitlines() if ln.strip().startswith("|")]
        if len(lines) < 3:
            return []
        header = [c.strip() for c in lines[0].strip("|").split("|")]
        row_data = [[c.strip() for c in ln.strip("|").split("|")] for ln in lines[2:]]

    q_tokens = _tokenize(query)
    q_lower = (query or "").lower()
    scored: list[tuple[float, list[str]]] = []
    for row in row_data:
        overlap = float(len(q_tokens & _tokenize(" ".join(str(c) for c in row))))
        # The first column names the row (layer, item...): a whole-word mention of it dominates
        first_col = str(row[0] if row else "").lower().strip()
        if first_col and re.search(rf"(?<!\w){re.escape(first_col)}(?!\w)", q_lower):
            overlap += 5
        if overlap > 0:
            scored.append((overlap, row))
    if not scored:
        return []

    best = max(s for s, _ in scored)
    out: list[dict] = []
    for _, row in [item for item in scored if item[0] == best][:3]:
        md_lines = [
            "| " + " | ".join(header) + " |",
            "|" + "---|" * len(header),
            "| " + " | ".join(str(c) for c in row) + " |",
        ]
        out.append({"header": header, "row": row, "markdown": "\n".join(md_lines)})
    return out


def detect_conflicts(passages: list[RetrievedPassage]) -> list[ConflictInfo]:
    """Variant D helper: find pairs of same-rank docs without amendment link that disagree."""
    conflicts: list[ConflictInfo] = []
    seen_pairs: set[tuple[str, str]] = set()

    for i in range(len(passages)):
        for j in range(i + 1, len(passages)):
            p1, p2 = passages[i], passages[j]
            if p1.doc_group_id == p2.doc_group_id:
                continue
            if p1.doc_type != p2.doc_type or p1.doc_type == "circular":
                continue
            if p1.amended_by or p2.amended_by:
                continue
            if p1.package != p2.package and "all" not in (p1.package, p2.package):
                continue  # rules for two different packages are allowed to differ
            pair_key = tuple(sorted((p1.doc_group_id, p2.doc_group_id)))
            if pair_key in seen_pairs:
                continue

            t1 = _tokenize(p1.content)
            t2 = _tokenize(p2.content)
            if not t1 or not t2:
                continue
            if len(t1 & t2) / len(t1 | t2) < 0.35:
                continue

            specs1 = {" ".join(s.upper().split()) for s in SPEC_TOKEN_RE.findall(p1.content)}
            specs2 = {" ".join(s.upper().split()) for s in SPEC_TOKEN_RE.findall(p2.content)}
            only1, only2 = specs1 - specs2, specs2 - specs1
            if only1 and only2:
                seen_pairs.add(pair_key)
                conflicts.append(
                    ConflictInfo(
                        passage_a_id=p1.chunk_id,
                        passage_b_id=p2.chunk_id,
                        title_a=p1.document_title,
                        date_a=str(p1.effective_date or "unspecified"),
                        title_b=p2.document_title,
                        date_b=str(p2.effective_date or "unspecified"),
                        reason=f"Conflicting values ({', '.join(sorted(only1))} vs {', '.join(sorted(only2))})",
                    )
                )
    return conflicts


def build_search_sqls(scope: AccessScope, clauses: list[str], as_on: date | None = None) -> dict[str, tuple[str, dict]]:
    """Build SQL queries for vector, keyword, and exact clause search — all ACL-enforced."""
    acl, acl_params = access_where(scope, alias="d", as_on=as_on)
    vector_sql = f"""
        SELECT c.id, 1 - (c.embedding <=> %(qvec)s::vector) AS score
          FROM chunks c
          JOIN documents d ON d.id = c.document_id
         WHERE {acl} AND c.embedding IS NOT NULL
         ORDER BY c.embedding <=> %(qvec)s::vector
         LIMIT 30
    """
    # Natural-language questions rarely contain only words from the passage, so terms are OR-ed
    keyword_sql = f"""
        WITH q AS (
            SELECT NULLIF(replace(plainto_tsquery('english', %(q)s)::text, ' & ', ' | '), '')::tsquery AS tsq
        )
        SELECT c.id, ts_rank_cd(c.content_tsv, q.tsq) AS score
          FROM q, chunks c
          JOIN documents d ON d.id = c.document_id
         WHERE {acl} AND c.content_tsv @@ q.tsq
         ORDER BY score DESC, c.id
         LIMIT 30
    """
    # A named clause also covers its sub-clauses (4.12 -> 4.12.3)
    clause_sql = f"""
        SELECT c.id, 1.0 AS score, d.title AS document_title, d.doc_type
          FROM chunks c
          JOIN documents d ON d.id = c.document_id
         WHERE {acl} AND (c.clause_no = ANY(%(clauses)s) OR c.clause_no LIKE ANY(%(clause_prefixes)s))
         ORDER BY (c.clause_no = ANY(%(clauses)s)) DESC, d.effective_date DESC NULLS LAST,
                  d.id, c.chunk_index
         LIMIT 60
    """
    clause_params = {**acl_params, "clauses": list(clauses), "clause_prefixes": [f"{c}.%" for c in clauses]}
    return {
        "vector": (vector_sql, dict(acl_params)),
        "keyword": (keyword_sql, dict(acl_params)),
        "clause": (clause_sql, clause_params),
    }


def prefer_named_document(query: str, rows: list) -> list:
    """'clause 13.3 of Technical Specification' must not return clause 13.3 of the contract."""
    q = (query or "").lower()
    titled = [r for r in rows if r["document_title"].lower() in q]
    if titled:
        return titled
    for doc_type, aliases in DOC_TYPE_ALIASES.items():
        if any(a in q for a in aliases):
            typed = [r for r in rows if r["doc_type"] == doc_type]
            if typed:
                return typed
    return rows


def _fetch_passages_by_ids(conn, scope: AccessScope, chunk_ids: list[int], as_on: date | None) -> dict[int, RetrievedPassage]:
    if not chunk_ids:
        return {}
    acl, acl_params = access_where(scope, alias="d", as_on=as_on)
    rows = conn.execute(
        f"""
        SELECT c.id AS chunk_id, c.document_id, d.doc_group_id::text AS doc_group_id,
               d.title AS document_title, d.doc_type, d.effective_date, d.package,
               c.page_start AS page, c.chunk_index, c.chunk_type, c.clause_no, c.heading,
               c.content, c.meta, d.amends_group_id::text AS amends_group_id, d.amends_clause
          FROM chunks c
          JOIN documents d ON d.id = c.document_id
         WHERE {acl} AND c.id = ANY(%(chunk_ids)s)
        """,
        {**acl_params, "chunk_ids": chunk_ids},
    ).fetchall()
    out: dict[int, RetrievedPassage] = {}
    for r in rows:
        data = dict(r)
        data["meta"] = data.get("meta") or {}
        out[r["chunk_id"]] = RetrievedPassage(score=0.0, **data)
    return out


def _fetch_circular_chunks(conn, scope: AccessScope, circular_doc_id: int, qvec_str: str, as_on: date) -> list[int]:
    acl, acl_params = access_where(scope, alias="d", as_on=as_on)
    rows = conn.execute(
        f"""
        SELECT c.id
          FROM chunks c
          JOIN documents d ON d.id = c.document_id
         WHERE {acl} AND d.id = %(circ_id)s
         ORDER BY c.embedding <=> %(qvec)s::vector
         LIMIT 2
        """,
        {**acl_params, "circ_id": circular_doc_id, "qvec": qvec_str},
    ).fetchall()
    return [r["id"] for r in rows]


def _fetch_target_clause_chunks(
    conn, scope: AccessScope, target_group_id: str, amends_clause: str, as_on: date | None
) -> list[int]:
    acl, acl_params = access_where(scope, alias="d", as_on=as_on)
    rows = conn.execute(
        f"""
        SELECT c.id
          FROM chunks c
          JOIN documents d ON d.id = c.document_id
         WHERE {acl}
           AND d.doc_group_id = %(grp_id)s::uuid
           AND (c.clause_no = %(cl)s OR c.clause_no LIKE %(cl_prefix)s)
         ORDER BY (c.clause_no = %(cl)s) DESC, c.chunk_index
         LIMIT 3
        """,
        {**acl_params, "grp_id": target_group_id, "cl": amends_clause, "cl_prefix": amends_clause + ".%"},
    ).fetchall()
    return [r["id"] for r in rows]


def _mark_amendment_state(p: RetrievedPassage, amendments: list[Amendment], as_on: date) -> None:
    if p.doc_type != "circular":
        hits = applicable_amendments(amendments, p.doc_group_id, p.clause_no, as_on)
        if hits:
            latest = hits[-1]
            p.amended_by = f"{latest.circular_title} (effective {latest.effective_date})"
            p.amending_doc_ids = [h.circular_doc_id for h in hits]
        return
    p.not_in_force = bool(p.effective_date and p.effective_date > as_on)
    if p.amends_group_id and p.amends_clause and not p.not_in_force:
        hits = applicable_amendments(amendments, p.amends_group_id, p.amends_clause, as_on)
        if hits and hits[-1].circular_doc_id != p.document_id:
            p.superseded_by = f"{hits[-1].circular_title} (effective {hits[-1].effective_date})"


def enrich_with_amendments(
    conn,
    scope: AccessScope,
    passages: list[RetrievedPassage],
    qvec_str: str,
    effective_as_on: date,
    sql_as_on: date | None,
) -> list[RetrievedPassage]:
    """Latest rule wins: place the amending circular right after the clause it changes (and the
    original clause right after a retrieved circular), so both reach the model and the top results."""
    if not passages:
        return passages
    amendments = load_active_amendments(conn, scope, effective_as_on)
    order: list[int] = []
    placed: set[int] = set()
    related: dict[int, list[int]] = {}

    for p in passages:
        _mark_amendment_state(p, amendments, effective_as_on)
        extra: list[int] = []
        if p.doc_type != "circular" and p.amending_doc_ids:
            for doc_id in reversed(p.amending_doc_ids[-2:]):   # latest first, then the one it replaced
                extra.extend(_fetch_circular_chunks(conn, scope, doc_id, qvec_str, effective_as_on))
        elif p.doc_type == "circular" and p.amends_group_id and p.amends_clause:
            extra.extend(
                _fetch_target_clause_chunks(conn, scope, p.amends_group_id, p.amends_clause, sql_as_on)
            )
            if p.superseded_by:
                hits = applicable_amendments(amendments, p.amends_group_id, p.amends_clause, effective_as_on)
                extra.extend(_fetch_circular_chunks(conn, scope, hits[-1].circular_doc_id, qvec_str, effective_as_on))
        related[p.chunk_id] = extra

    for p in passages:
        for cid in [p.chunk_id, *related.get(p.chunk_id, [])]:
            if cid not in placed:
                placed.add(cid)
                order.append(cid)

    known = {p.chunk_id: p for p in passages}
    new_map = _fetch_passages_by_ids(conn, scope, [c for c in order if c not in known], as_on=sql_as_on)
    for p in new_map.values():
        _mark_amendment_state(p, amendments, effective_as_on)
    known.update(new_map)
    return [known[c] for c in order if c in known]


def hybrid_search(
    conn,
    scope: AccessScope,
    query: str,
    qvec: list[float] | None = None,
    k: int | None = None,
    as_on: date | None = None,
    variant: str | None = None,
) -> RetrievalResult:
    """Execute ACL-enforced hybrid search + amendment resolution + variant helpers."""
    top_k = k or settings.top_k
    sql_as_on = as_on if (as_on is not None and settings.enable_variant_c) else None
    effective_as_on = sql_as_on or date.today()
    active_var = (variant or settings.active_variant).upper()

    if qvec is None:
        qvec = embed_query(query)
    qvec_str = to_pgvector(qvec)

    clauses = extract_clause_numbers(query)
    sqls = build_search_sqls(scope, clauses, as_on=sql_as_on)

    # HNSW filters after the index scan; a wide candidate list keeps ACL-filtered recall intact
    conn.execute("SELECT set_config('hnsw.ef_search', '400', true)")

    vec_sql, vec_params = sqls["vector"]
    vec_rows = conn.execute(vec_sql, {**vec_params, "qvec": qvec_str}).fetchall()
    vec_ids = [r["id"] for r in vec_rows]
    vec_sims = {r["id"]: float(r["score"]) for r in vec_rows}
    best_vector_sim = max(vec_sims.values(), default=0.0)

    kw_sql, kw_params = sqls["keyword"]
    kw_ids = [r["id"] for r in conn.execute(kw_sql, {**kw_params, "q": query}).fetchall()]

    clause_ids: list[int] = []
    if clauses:
        cl_sql, cl_params = sqls["clause"]
        cl_rows = conn.execute(cl_sql, cl_params).fetchall()
        clause_ids = [r["id"] for r in prefer_named_document(query, cl_rows)]

    # Variant A: exact verbatim clause lookup, independent of how the vectors rank it
    verbatim_mode = bool(clause_ids) and is_verbatim_clause_query(query, clauses, variant=active_var)

    ranked_lists = [vec_ids, kw_ids]
    weights = [1.0, 0.9]
    if clause_ids:
        ranked_lists.append(clause_ids)
        weights.append(2.2)

    fused = rrf_fuse(ranked_lists, weights=weights)
    score_map = dict(fused)
    top_ids = [cid for cid, _ in fused[:top_k]]
    if verbatim_mode:
        exact = clause_ids[:MAX_VERBATIM_CHUNKS]
        top_ids = list(dict.fromkeys(exact + top_ids))[: max(top_k, len(exact))]

    passage_map = _fetch_passages_by_ids(conn, scope, top_ids, as_on=sql_as_on)
    passages = [passage_map[cid] for cid in top_ids if cid in passage_map]
    if verbatim_mode:
        # Clause continuation chunks read in document order
        exact_set = set(clause_ids)
        head = sorted((p for p in passages if p.chunk_id in exact_set), key=lambda p: (p.document_id, p.chunk_index))
        passages = head + [p for p in passages if p.chunk_id not in exact_set]

    # Relevance threshold check (no-guess gate)
    found_relevant = bool(passages) and (
        best_vector_sim >= settings.relevance_threshold
        or bool(clause_ids)
        or any(keyword_coverage(query, p.content) >= 0.8 for p in passages[:3])
    )

    # Phase 5: Amendment enrichment (latest rule wins)
    passages = enrich_with_amendments(conn, scope, passages, qvec_str, effective_as_on, sql_as_on)
    for p in passages:
        p.score = round(score_map.get(p.chunk_id, 0.0), 6)
        p.vector_sim = round(vec_sims.get(p.chunk_id, 0.0), 4)

    # Variant B: Extract matching table rows for any table chunks
    if settings.enable_variant_b:
        for p in passages:
            if p.chunk_type == "table":
                p.matched_table_rows = extract_matching_table_rows(p.content, p.meta, query)

    # Variant D: surface conflicting same-rank documents among the strongest passages
    conflicts: list[ConflictInfo] = []
    if settings.enable_variant_d:
        conflicts = detect_conflicts(passages[:top_k])
        leading = {p.chunk_id for p in passages[:3]}
        conflicts = [c for c in conflicts if c.passage_a_id in leading or c.passage_b_id in leading]

    return RetrievalResult(
        passages=passages,
        found_relevant=found_relevant,
        best_vector_sim=round(best_vector_sim, 4),
        verbatim_mode=verbatim_mode,
        conflicts=conflicts,
        clauses_queried=clauses,
    )
