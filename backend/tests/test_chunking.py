from pathlib import Path
from app.services.ingestion.chunking import split_by_clause, table_chunk, table_chunks
from app.services.ingestion.extract import extract_document_chunks


def test_splits_at_clause_numbers():
    page = "4.12.1 Scope\nApplies to WMM.\n4.12.2 Density\nMin 98 percent.\n"
    chunks = split_by_clause(page, page=5)
    assert [c.clause_no for c in chunks] == ["4.12.1", "4.12.2"]
    assert all(c.page == 5 for c in chunks)


def test_oversized_clause_is_split_but_keeps_clause_no():
    big = "4.1 Long\n" + "\n\n".join(["para " * 100] * 10)
    chunks = split_by_clause(big, 1)
    assert len(chunks) > 1 and all(c.clause_no == "4.1" for c in chunks)


def test_table_stays_in_one_chunk_with_header():
    rows = [["Layer", "Test", "Frequency"], ["WMM", "Gradation", "1 per 400 m3"], ["DBM", "Density", "1 per 700 m2"]]
    c = table_chunk(rows, page=9, caption="Table 5.1")
    assert c.chunk_type == "table" and "| Layer | Test | Frequency |" in c.text and "DBM" in c.text


def test_oversized_table_splits_by_rows_repeating_header():
    header = ["Layer", "Test", "Criteria"]
    rows = [header] + [[f"L{i}", f"Test {i} " + ("x" * 60), f"Pass {i}"] for i in range(15)]
    chunks = table_chunks(rows, page=3, caption="Table 9", max_chars=450)
    assert len(chunks) > 1
    for ch in chunks:
        assert "| Layer | Test | Criteria |" in ch.text
        assert ch.page == 3
        assert ch.chunk_type == "table"


def test_morth_three_digit_clause_numbers_preserved():
    page = "305.3 Embankment\n95 percent MDD.\n505.2 DBM\nMin 4.5 percent binder."
    chunks = split_by_clause(page, page=2)
    assert [c.clause_no for c in chunks] == ["305.3", "505.2"]
    assert all(c.page == 2 for c in chunks)


def test_ocr_fallback_triggers_for_scanned_pdf():
    sample_scanned = Path(__file__).resolve().parents[2] / "data" / "sample_pdfs" / "scanned_site_order_01.pdf"
    called = []

    def fake_ocr(fitz_page):
        called.append(fitz_page.number + 1)
        return "1. Target Slump: M40 bridge deck concrete slump 100 mm.", {"ocr_confidence": 95.0, "word_boxes": []}

    pages, chunks = extract_document_chunks(sample_scanned, ocr_fn=fake_ocr)
    assert pages == 1
    assert called == [1]
    assert len(chunks) == 1
    assert chunks[0].chunk_type == "ocr"
    assert chunks[0].page == 1


def test_table_extraction_from_quality_manual_keeps_pages_and_tables():
    qm = Path(__file__).resolve().parents[2] / "data" / "sample_pdfs" / "quality_manual.pdf"
    pages, chunks = extract_document_chunks(qm)
    assert pages == 2
    table_chunks_found = [c for c in chunks if c.chunk_type == "table"]
    assert len(table_chunks_found) == 2
    assert {c.page for c in table_chunks_found} == {1, 2}
    assert any("DBM" in c.text and "Bitumen Extraction" in c.text for c in table_chunks_found)
