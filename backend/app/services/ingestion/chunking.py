"""Clause-aware chunking (Phase 3). Tables are kept whole by the caller via table_chunk()."""
from __future__ import annotations

import re
from dataclasses import dataclass

# A clause starts a line with a number like 4.12.3 / 505.2 followed by a capitalised word or "(".
# Requiring the capital letter stops wrapped prose ("...cleared within\n1.5 metres of ...") from
# being mistaken for clause 1.5.
CLAUSE_RE = re.compile(r"^\s*(\d{1,3}(?:\.\d{1,3}){1,4})\.?\s+[A-Z(\"'‘“]", re.M)
MAX_CHARS = 1800
HEADING_MAX_CHARS = 100


@dataclass
class Chunk:
    text: str
    page: int
    clause_no: str | None = None
    chunk_type: str = "text"
    meta: dict | None = None
    heading: str | None = None


def _is_heading_only(body: str) -> bool:
    """A single short line with no sentence in it, e.g. '13.3 Variation Procedure' or 'Section 400 — Bases'."""
    lines = [ln for ln in body.strip().splitlines() if ln.strip()]
    return len(lines) == 1 and len(lines[0]) <= HEADING_MAX_CHARS and not lines[0].rstrip().endswith(".")


def split_by_clause(
    text: str,
    page: int,
    chunk_type: str = "text",
    base_meta: dict | None = None,
    carry_clause: str | None = None,
) -> list[Chunk]:
    """Split one page's text at numbered-clause boundaries; oversized pieces are cut on paragraphs.

    - A heading-only piece (one short line) is folded into the piece that follows it, so headings never
      become stand-alone chunks and "13.3 Title" + "13.3 Title. Body..." does not produce two chunks.
    - `carry_clause` is the clause still open at the end of the previous page: text at the top of this
      page before the first clause number is tagged with it (meta.continuation = True).
    """
    if not text.strip():
        return []

    # (clause_no, body) pieces in page order
    matches = list(CLAUSE_RE.finditer(text))
    pieces: list[tuple[str | None, str]] = []
    lead = text[: matches[0].start()] if matches else text
    if lead.strip():
        pieces.append((None, lead.strip()))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[m.start():end].strip()
        if body:
            pieces.append((m.group(1), body))

    # Fold heading-only pieces into the next piece
    merged: list[tuple[str | None, str]] = []
    pending_heading: tuple[str | None, str] | None = None
    for clause_no, body in pieces:
        if pending_heading is not None:
            h_clause, h_body = pending_heading
            pending_heading = None
            if h_clause and h_clause == clause_no and body.lower().startswith(h_body.lower().rstrip(".")):
                pass  # body already repeats the heading ("13.3 Variation Procedure. ...")
            else:
                body = f"{h_body}\n{body}"
                clause_no = clause_no or h_clause
        if _is_heading_only(body):
            pending_heading = (clause_no, body)
            continue
        merged.append((clause_no, body))
    if pending_heading is not None:
        merged.append(pending_heading)

    chunks: list[Chunk] = []
    for idx, (clause_no, body) in enumerate(merged):
        meta = dict(base_meta) if base_meta else {}
        if clause_no is None and idx == 0 and carry_clause:
            clause_no = carry_clause
            meta["continuation"] = True
        heading = None
        if clause_no:
            first_line = body.splitlines()[0].strip()
            heading = first_line[:160] if first_line else None
        chunks += [
            Chunk(t, page, clause_no=clause_no, chunk_type=chunk_type, meta=meta or None, heading=heading)
            for t in _cap(body)
        ]
    return chunks


def _cap(text: str) -> list[str]:
    """Cut oversized text on paragraphs, then lines, then sentences, so no chunk exceeds MAX_CHARS
    (the embedding model silently truncates long input, which would make the tail unsearchable)."""
    text = text.strip()
    if len(text) <= MAX_CHARS:
        return [text]
    return _pack(text, (r"\n\s*\n", r"\n", r"(?<=[.;:])\s+", r"\s+"))


def _pack(text: str, separators: tuple[str, ...]) -> list[str]:
    if len(text) <= MAX_CHARS:
        return [text.strip()]
    if not separators:
        return [text[i : i + MAX_CHARS] for i in range(0, len(text), MAX_CHARS)]
    sep, rest = separators[0], separators[1:]
    joiner = "\n\n" if sep == r"\n\s*\n" else "\n" if sep == r"\n" else " "
    out: list[str] = []
    cur = ""
    for part in re.split(sep, text):
        if not part.strip():
            continue
        if len(part) > MAX_CHARS:
            if cur:
                out.append(cur.strip())
                cur = ""
            out.extend(_pack(part, rest))
            continue
        if cur and len(cur) + len(joiner) + len(part) > MAX_CHARS:
            out.append(cur.strip())
            cur = ""
        cur = f"{cur}{joiner}{part}" if cur else part
    if cur.strip():
        out.append(cur.strip())
    return out


def _clean_cell(c: str | None) -> str:
    return re.sub(r"\s+", " ", (c or "").strip())


def _format_table_markdown(header: list[str], body: list[list[str]], caption: str = "") -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(_clean_cell(c) for c in r) + " |" for r in body]
    return (caption + "\n" if caption else "") + "\n".join(lines)


def table_chunk(rows: list[list[str]], page: int, caption: str = "") -> Chunk:
    """Render a whole table as ONE chunk (markdown) so rows never lose their header."""
    header = [_clean_cell(c) for c in rows[0]]
    body = [[_clean_cell(c) for c in r] for r in rows[1:]]
    text = _format_table_markdown(header, body, caption=caption)
    return Chunk(
        text,
        page,
        chunk_type="table",
        meta={
            "header": header,
            "rows": len(body),
            "row_data": body,
            "caption": caption,
        },
        heading=caption or None,
    )


def table_chunks(rows: list[list[str]], page: int, caption: str = "", max_chars: int = MAX_CHARS) -> list[Chunk]:
    """Keep a table in one chunk unless oversized; if split, repeat header on every chunk (never split mid-row)."""
    if not rows or len(rows) < 2:
        return []
    whole = table_chunk(rows, page, caption=caption)
    if len(whole.text) <= max_chars:
        return [whole]

    header = [_clean_cell(c) for c in rows[0]]
    body = [[_clean_cell(c) for c in r] for r in rows[1:]]
    chunks: list[Chunk] = []
    cur_rows: list[list[str]] = []
    for row in body:
        candidate = _format_table_markdown(header, cur_rows + [row], caption=caption)
        if len(candidate) > max_chars and cur_rows:
            chunks.append(
                Chunk(
                    _format_table_markdown(header, cur_rows, caption=caption),
                    page,
                    chunk_type="table",
                    meta={"header": header, "rows": len(cur_rows), "row_data": cur_rows, "caption": caption},
                    heading=caption or None,
                )
            )
            cur_rows = [row]
        else:
            cur_rows.append(row)
    if cur_rows:
        chunks.append(
            Chunk(
                _format_table_markdown(header, cur_rows, caption=caption),
                page,
                chunk_type="table",
                meta={"header": header, "rows": len(cur_rows), "row_data": cur_rows, "caption": caption},
                heading=caption or None,
            )
        )
    return chunks
