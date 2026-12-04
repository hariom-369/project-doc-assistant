"""PDF text, table, and OCR extraction (Phase 3)."""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Callable

import fitz
import pdfplumber

from .chunking import Chunk, split_by_clause, table_chunks
from .ocr import ocr_page

logger = logging.getLogger(__name__)

MIN_TEXT_CHARS = 30  # fewer embedded characters than this = treat the page as scanned
CAPTION_RE = re.compile(r"^\s*(table|annex|appendix|schedule)\b", re.I)
CAPTION_MAX_GAP = 60  # points between caption baseline and the table's top edge


def _rect_overlaps(b1: tuple[float, float, float, float], b2: tuple[float, float, float, float]) -> bool:
    cx = (b1[0] + b1[2]) / 2.0
    cy = (b1[1] + b1[3]) / 2.0
    return b2[0] - 2 <= cx <= b2[2] + 2 and b2[1] - 2 <= cy <= b2[3] + 2


def _find_caption(blocks: list, table_bbox: tuple[float, float, float, float]) -> tuple[int | None, str]:
    """Return (block index, text) of a 'Table N: ...' line sitting just above the table."""
    best: tuple[float, int, str] | None = None
    for i, blk in enumerate(blocks):
        text = " ".join((blk[4] or "").split())
        if not CAPTION_RE.match(text) or len(text) > 200:
            continue
        gap = table_bbox[1] - blk[3]
        if -2 <= gap <= CAPTION_MAX_GAP and (best is None or gap < best[0]):
            best = (gap, i, text)
    return (best[1], best[2]) if best else (None, "")


def extract_document_chunks(
    file_path: str | Path,
    ocr_fn: Callable = ocr_page,
) -> tuple[int, list[Chunk]]:
    """Extract chunks from a PDF. Returns (page_count, chunks).
    Raises ValueError with human-readable message on encrypted, corrupt, or empty PDFs.
    """
    path = Path(file_path)
    if not path.exists():
        raise ValueError("Uploaded PDF file is missing on disk")

    try:
        doc = fitz.open(str(path))
    except Exception as exc:
        raise ValueError(f"Corrupt or unreadable PDF: {exc}") from exc

    if doc.needs_pass:
        doc.close()
        raise ValueError("Encrypted PDF is password-protected and cannot be indexed")

    page_count = len(doc)
    if page_count == 0:
        doc.close()
        raise ValueError("Corrupt or unreadable PDF: it contains zero pages")

    all_chunks: list[Chunk] = []
    empty_pages: list[int] = []
    open_clause: str | None = None  # clause still running at the end of the previous text page

    try:
        plumber_doc = pdfplumber.open(str(path))
    except Exception as exc:
        doc.close()
        raise ValueError(f"Failed to parse PDF layout: {exc}") from exc

    try:
        for idx in range(page_count):
            page_no = idx + 1
            fitz_page = doc[idx]
            plumber_page = plumber_doc.pages[idx]

            raw_text = (fitz_page.get_text("text") or "").strip()
            try:
                detected_tables = plumber_page.find_tables() or []
            except Exception:
                logger.warning("Table detection failed on page %s of %s", page_no, path.name, exc_info=True)
                detected_tables = []

            blocks = fitz_page.get_text("blocks") or []
            table_bboxes: list[tuple[float, float, float, float]] = []
            caption_blocks: set[int] = set()
            page_table_chunks: list[Chunk] = []
            for tbl in detected_tables:
                rows = tbl.extract() or []
                non_empty_rows = [r for r in rows if any((c or "").strip() for c in r)]
                if len(non_empty_rows) < 2 or max(len(r) for r in non_empty_rows) < 2:
                    continue
                bbox = tuple(tbl.bbox)
                cap_idx, caption = _find_caption(blocks, bbox)
                made = table_chunks(non_empty_rows, page_no, caption=caption)
                for c in made:
                    c.meta = {**(c.meta or {}), "bbox": [round(float(v), 2) for v in bbox]}
                if made:
                    table_bboxes.append(bbox)
                    page_table_chunks.extend(made)
                    if cap_idx is not None:
                        caption_blocks.add(cap_idx)

            # Virtually no embedded text and no tables -> scanned page -> OCR
            if len(raw_text) < MIN_TEXT_CHARS and not page_table_chunks:
                open_clause = None
                try:
                    ocr_text, ocr_meta = ocr_fn(fitz_page)
                except Exception as exc:
                    raise ValueError(f"OCR failed on page {page_no}: {exc}") from exc
                if not ocr_text:
                    empty_pages.append(page_no)
                    if raw_text:
                        all_chunks.extend(split_by_clause(raw_text, page_no))
                    continue
                all_chunks.extend(split_by_clause(ocr_text, page_no, chunk_type="ocr", base_meta=ocr_meta))
                continue

            # Exclude table cells (and their captions) from running text so tables aren't indexed twice
            if table_bboxes:
                parts: list[str] = []
                for i, blk in enumerate(blocks):
                    btext = (blk[4] or "").strip()
                    if not btext or i in caption_blocks:
                        continue
                    if any(_rect_overlaps(tuple(blk[:4]), tb) for tb in table_bboxes):
                        continue
                    parts.append(btext)
                remaining_text = "\n\n".join(parts)
            else:
                remaining_text = raw_text

            if remaining_text.strip():
                made = split_by_clause(remaining_text, page_no, carry_clause=open_clause)
                all_chunks.extend(made)
                if made:
                    open_clause = made[-1].clause_no
            all_chunks.extend(page_table_chunks)
    finally:
        plumber_doc.close()
        doc.close()

    if not all_chunks:
        pages_str = ", ".join(map(str, empty_pages[:10])) if empty_pages else "all"
        raise ValueError(f"No text and OCR found nothing on pages {pages_str}")

    return page_count, all_chunks
