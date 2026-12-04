"""OCR helper for image-only scanned PDF pages (Phase 3)."""
from __future__ import annotations

import io
from typing import Any

from PIL import Image
import pytesseract

from ...config import settings

MAX_WORD_BOXES = 3000


def ocr_page(fitz_page: Any, dpi: int = 300, lang: str | None = None) -> tuple[str, dict]:
    """Render a PyMuPDF page to 300 DPI and run Tesseract OCR, returning (text, meta_with_word_boxes)."""
    pix = fitz_page.get_pixmap(dpi=dpi)
    img = Image.open(io.BytesIO(pix.tobytes("png")))
    ocr_lang = lang or settings.ocr_lang
    data = pytesseract.image_to_data(img, lang=ocr_lang, output_type=pytesseract.Output.DICT)

    scale_x = fitz_page.rect.width / max(img.width, 1)
    scale_y = fitz_page.rect.height / max(img.height, 1)

    lines: dict[tuple[int, int, int], list[str]] = {}
    word_boxes: list[dict] = []
    confs: list[float] = []

    n = len(data.get("text", []))
    for i in range(n):
        word = (data["text"][i] or "").strip()
        if not word:
            continue
        try:
            conf = float(data["conf"][i])
        except (ValueError, TypeError):
            conf = -1.0
        if conf >= 0:
            confs.append(conf)

        key = (int(data["block_num"][i]), int(data["par_num"][i]), int(data["line_num"][i]))
        lines.setdefault(key, []).append(word)

        x0 = round(float(data["left"][i]) * scale_x, 2)
        y0 = round(float(data["top"][i]) * scale_y, 2)
        x1 = round((float(data["left"][i]) + float(data["width"][i])) * scale_x, 2)
        y1 = round((float(data["top"][i]) + float(data["height"][i])) * scale_y, 2)
        word_boxes.append({"text": word, "x0": x0, "y0": y0, "x1": x1, "y1": y1})

    text = "\n".join(" ".join(words) for _, words in sorted(lines.items()))
    avg_conf = round(sum(confs) / len(confs), 2) if confs else 0.0
    meta = {
        "ocr_confidence": avg_conf,
        "word_boxes": word_boxes[:MAX_WORD_BOXES],  # cap stored boxes for compact JSONB
    }
    return text.strip(), meta
