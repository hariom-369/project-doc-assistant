"""Locate a chunk's text on its PDF page so a citation click can highlight it."""
from __future__ import annotations

import re
from difflib import SequenceMatcher

MIN_RUN = 3  # shorter runs are usually coincidences ("of the")


def _norm(token: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", token.lower())


def match_word_boxes(content: str, words: list[dict]) -> list[dict]:
    """words: [{text, x0, y0, x1, y1}] in reading order. Returns one rectangle per highlighted line."""
    chunk = [t for t in (_norm(w) for w in (content or "").split()) if t]
    page = [(t, w) for t, w in ((_norm(w["text"]), w) for w in words) if t]
    if not chunk or not page:
        return []
    matcher = SequenceMatcher(None, [t for t, _ in page], chunk, autojunk=False)
    blocks = [b for b in matcher.get_matching_blocks() if b.size >= min(MIN_RUN, len(chunk))]
    hits = [page[i][1] for b in blocks for i in range(b.a, b.a + b.size)]
    return merge_lines(hits)


def merge_lines(boxes: list[dict]) -> list[dict]:
    """Join neighbouring word boxes that sit on the same line."""
    lines: list[dict] = []
    for b in boxes:  # already in reading order
        mid = (b["y0"] + b["y1"]) / 2
        last = lines[-1] if lines else None
        if last and last["y0"] <= mid <= last["y1"] and -5 <= b["x0"] - last["x1"] < 40:
            last.update(
                x0=min(last["x0"], b["x0"]), y0=min(last["y0"], b["y0"]),
                x1=max(last["x1"], b["x1"]), y1=max(last["y1"], b["y1"]),
            )
        else:
            lines.append({k: b[k] for k in ("x0", "y0", "x1", "y1")})
    return [{k: round(float(v), 1) for k, v in r.items()} for r in lines]


def chunk_rects(page, chunk_type: str, content: str, meta: dict) -> list[dict]:
    """page is a PyMuPDF page."""
    if chunk_type == "ocr" and meta.get("word_boxes"):
        return match_word_boxes(content, meta["word_boxes"])
    if chunk_type == "table" and meta.get("bbox"):
        x0, y0, x1, y1 = meta["bbox"]
        return [{"x0": x0, "y0": y0, "x1": x1, "y1": y1}]
    words = [
        {"x0": w[0], "y0": w[1], "x1": w[2], "y1": w[3], "text": w[4]}
        for w in page.get_text("words")
    ]
    return match_word_boxes(content, words)
