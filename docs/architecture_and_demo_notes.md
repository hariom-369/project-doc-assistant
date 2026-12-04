# Demo Script, Rehearsal Checklist & Slide Content

## 1. Screen recording (3–5 min)

1. **Start and log in (20 s):** `docker compose up --build`, open `http://localhost:5173`, sign in as `admin@demo`, show documents reaching `ready`.
2. **Upload a circular (40 s):** upload one amending Technical Specification clause `507.2` with an effective date today or earlier; watch `queued → processing → ready`.
3. **Cited answer (40 s):** as `eng1@demo`, ask "What is the minimum soaked CBR required for Granular Sub-Base (GSB)?" and click the citation to show the highlight.
4. **Latest rule wins (40 s):** ask "What is the minimum field dry density required for WMM?" (99% from Circular 03/2025, changed from 98%). Set the as-on date to `2025-01-01` and ask again (98%).
5. **Access control (40 s):** as `eng1@demo`, ask "Who operates the PKG-2 batching plant at km 24+800?" (not found). Ask the same as `ho@demo` (answered).
6. **No answer (20 s):** "What is the toll plaza fee structure for commercial vehicles on NH-44?"
7. **Scan and table (30 s):** "What is the target slump for M40 bridge deck concrete?" and "What is the QC test frequency for Bitumen Extraction and Marshall on DBM?", then follow up with "and for BC?".
8. **Replace (40 s):** replace a document with a corrected PDF, wait for `ready`, ask about the changed text.
9. **Tests and evaluation (20 s).**

## 2. Panel rehearsal checklist (fresh `docker compose up`)

- [ ] Circular-only question: amended rule, both documents cited, change explained
- [ ] Other-package minutes: engineer gets not-found, head office gets an answer
- [ ] No-answer question: refusal plus closest passages
- [ ] Scanned-page question: correct page cited and highlighted
- [ ] Table question: correct row and column
- [ ] Replace a document: new text answered, old text gone
- [ ] Panel's own API key works by editing only `.env`

## 3. Slides (12)

1. **Problem and goals:** ~25 project PDFs; every statement cited; latest amended rule; no cross-package leaks; no guessing.
2. **Architecture:** React + nginx, FastAPI, Postgres + pgvector, queue worker, LiteLLM.
3. **Data model:** version chain on `documents`, page-anchored `chunks`, conversations, feedback, query log.
4. **Ingestion:** clause-aware chunks, one chunk per table with caption and header, OCR with word boxes, visible failure reasons.
5. **Hybrid retrieval:** vector + keyword (terms OR-ed) + exact clause and sub-clause, fused with RRF.
6. **Access control:** the filter is inside the search SQL; 404 on restricted file and highlight; history re-checked.
7. **Citations by construction:** model writes `[S#]`, server maps to document and page, invented ids dropped, uncited answers refused.
8. **Latest rule wins:** `amends_group_id` + clause + effective date; superseded and future circulars flagged.
9. **Replace and no-guess:** atomic version swap; out-of-order uploads cannot win; relevance gate before the LLM.
10. **Evaluation:** insert the numbers from `eval/results.json` (hit@5, citation hit-rate, behaviour, leaks).
11. **Tests and security:** unit and database integration tests, bcrypt and JWT, parameterised SQL, upload validation, prompt-injection fencing.
12. **Variants, trade-offs and next steps:** your assigned variant in detail; known limits from the README; Hindi support, reranker, multi-page tables.
