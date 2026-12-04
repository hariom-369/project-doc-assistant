"""Citations come from retrieved passages, never from model-written text (requirement 3).

The prompt gives each passage an id like S1, S2. The model may only write [S#].
The server maps those ids back to (document, page) using the retrieval result and
drops any id that was not retrieved.
"""
import re
from dataclasses import dataclass

_TAG = re.compile(r"\[\s*(S\d+(?:\s*(?:,|;|and|&)\s*S\d+)*)\s*\]")
_SPLIT_IDS = re.compile(r"S\d+")
# "text. [S1]" -> "text [S1]." so the tag counts for the sentence it follows
_TRAILING_TAG = re.compile(r"([.!?])([ \t]*)((?:\[\s*S\d+[^\]\n]*\][ \t]*)+)")


@dataclass(frozen=True)
class Passage:
    sid: str          # 'S1'
    chunk_id: int
    document_id: int
    document_title: str
    page: int


def resolve_citations(text: str, passages: dict[str, Passage]):
    """Return (rendered_text, citations, invalid_ids)."""
    used: dict[str, Passage] = {}
    invalid: list[str] = []

    def repl(m: re.Match) -> str:
        parts = []
        for sid in _SPLIT_IDS.findall(m.group(1)):
            p = passages.get(sid)
            if p is None:
                invalid.append(sid)
                continue
            used[sid] = p
            label = f"[{p.document_title}, p.{p.page}]"
            if label not in parts:
                parts.append(label)
        return " ".join(parts)

    rendered = _TAG.sub(repl, text)
    if invalid:
        rendered = re.sub(r"[ \t]+([.,;:!?])", r"\1", rendered)
    citations = [{"sid": s, "chunk_id": p.chunk_id, "document_id": p.document_id,
                  "document": p.document_title, "page": p.page} for s, p in used.items()]
    return rendered, citations, invalid


def uncited_sentences(text: str) -> list[str]:
    """Sentences with no [S#] tag. Use to retry/flag; headings and lead-ins are exempt."""
    normalised = _TRAILING_TAG.sub(lambda m: f" {m.group(3).strip()}{m.group(1)}{m.group(2)}", text.strip())
    out: list[str] = []
    for line in normalised.splitlines():
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z\[\"(*-])", line.strip()):
            s = sentence.strip()
            if not s or s.endswith(":") or len(re.findall(r"[A-Za-z]{2,}", s)) < 2:
                continue
            if not _TAG.search(s):
                out.append(s)
    return out
