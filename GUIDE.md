# Build Guide — Project Document Assistant (Assignment 3, RAG with cited answers)

This guide takes you from an empty folder to a submission-ready project. Work through the phases in order; each phase ends with a **Done when** checklist so you know when to move on.

---

## 0. Understanding the problem

### What you are building
A chatbot for one road project (~25 PDFs, ~600 pages). Engineers ask questions; the bot answers **only** from the documents, cites **[document, page]** for every statement, uses the **latest amended rule**, and **never leaks** a document the user may not see.

### Users
| Role | Can do |
|---|---|
| Admin | Upload/replace documents with metadata, see indexing status, see feedback |
| Engineer | Chat; sees only documents with package `all` or their assigned package(s) |
| Head office | Chat; sees everything |

### The documents (sent by Rodic on Day 0)
Contract conditions + technical spec (clauses like `4.12.3`), a quality manual (tables, e.g. test frequency per layer), 6 circulars (each amends a named clause from a given date), 8 minutes (some tagged to one package), 2 scanned pages (need OCR).

### Hard parts (and the idea that solves each)
| Challenge | Why it is hard | Approach |
|---|---|---|
| Access control | Filtering the *answer* afterwards leaks content to the LLM | Put the ACL in the **SQL WHERE of the search itself** (`AccessScope` is a required argument of every search function) |
| Citations | LLMs invent page numbers | Give passages ids `S1..Sn`; model writes `[S1]`; **server** maps ids → doc/page and drops unknown ids |
| Latest rule wins | The old clause and the circular are in different files and rank separately | Store `amends_group_id + amends_clause + effective_date`; after retrieval, **pull in the amending circular** and tag the old passage `AMENDED` |
| No guessing | LLMs answer anyway | Relevance threshold **before** calling the LLM + `NOT_FOUND` sentinel + show closest passages |
| Tables | Row/column lose meaning when chunked by length | One chunk per table (markdown, header kept); split only by rows, repeating the header |
| Scanned pages | No text layer | Detect pages with almost no text → OCR (Tesseract) |
| Replace a document | Stale chunks keep answering | Version chain + `is_current` + atomic swap + delete old chunks |
| Clause lookup | Vectors rank `13.3` poorly | **Hybrid search**: exact `clause_no` match + keyword (tsvector) + vector, fused with RRF |
| Follow-ups | "and for DBM?" has no meaning alone | Rewrite to a standalone question using history, then retrieve (ACL still applied) |
| Highlight on click | Need position inside PDF | Backend finds rectangles for the passage with PyMuPDF `search_for` (or OCR word boxes) |

### Expected outputs (what you hand in)
1. Git repo: README (run, architecture, data model, assumptions, LLM name + how to plug a key), runs with **one command** (`docker compose up`) and sample data loaded.
2. Screen recording, 3–5 min.
3. PPT, 10–12 slides, **including the evaluation numbers**.
4. Working features: upload + background indexing with status; replace document; cited answers with clickable highlight; no-guess behaviour; amendment handling; retrieval-level ACL; streaming chat with follow-ups; thumbs + admin feedback view; evaluation script (≥25 questions); tests for chunking, access filter, amendment rule; **your assigned variant (A/B/C/D)**.
5. Panel scenario must pass: 5 hidden questions (circular-only, other-package-minutes, no-answer, scanned page, table) then replace a document and ask about the changed text.

---

## Phase 0 — Decisions & setup (½ day)

**Stack (and the "why" the assignment asks for):**
- **Backend: Python + FastAPI** — best ecosystem for PDF/OCR/embeddings; async SSE streaming is easy.
- **DB: PostgreSQL + pgvector** — vector search, full-text search, metadata and the ACL filter in **one SQL query**. No separate vector DB to keep in sync with permissions.
- **Embeddings: local `BAAI/bge-small-en-v1.5` (384-dim)** — no key, free, fast on CPU. For Hindi stretch swap to `intfloat/multilingual-e5-small` (also 384-dim).
- **LLM: via LiteLLM** — one env var (`LLM_MODEL`, `LLM_API_KEY`) switches between Gemini/Groq/OpenAI/Ollama. The panel can use its own key.
- **Worker:** separate container polling a Postgres queue with `FOR UPDATE SKIP LOCKED` (no Redis needed).
- **Frontend: React + Vite**, `react-pdf` for the PDF viewer.
- **OCR:** Tesseract (`pytesseract`); **PDF text/tables:** PyMuPDF + pdfplumber.

**Steps**
1. `git init`; use the skeleton in this repo (folder layout is in section "Project structure" at the end).
2. `cp .env.example .env`, put an LLM key in it (Gemini free tier is the easiest).
3. `docker compose up --build` → confirm `GET http://localhost:8000/api/health` returns `{"ok": true}` and Postgres has the tables from `backend/migrations/init.sql`.
4. Run `scripts/dev.sh` → the 15 starter tests pass.

**Done when:** all 4 containers start with one command and the health endpoint responds.

---

## Phase 1 — Dataset (½–1 day)

Rodic sends the real PDFs on Day 0. Until then (and for your own eval questions) build a small fake set so you can develop.

1. Create `data/sample_pdfs/manifest.json` listing every file with: `title, doc_type, issue_date, effective_date, package, amends_title, amends_clause`.
2. Make sure your set (real or fake) has all the panel cases:
   - A clause that a circular amends (spec clause `4.12.3` → circular effective 2025-06-01).
   - Minutes tagged `PKG-2` containing a unique fact.
   - A table (test frequency per layer).
   - A scanned page (print a page to image-PDF).
   - A question with no answer anywhere.
3. Write **eval questions as you read the documents** (target 30): record `question, expected_doc, expected_page, user, kind`. Put them in `eval/questions.jsonl` (see `questions.example.jsonl`).

**Done when:** manifest + PDFs are in place and ≥25 questions with expected page are written.

---

## Phase 2 — Auth, users, roles (½ day)

1. `security.py`: bcrypt hashing, JWT (`sub`, `role`), `get_current_user` dependency returning `CurrentUser(id, role, packages)` (packages loaded from `user_packages`), `require_role("admin")`.
2. `api/auth.py`: `POST /api/auth/login`, `GET /api/auth/me`.
3. `seed.py`: idempotently create `admin@demo`, `eng1@demo` (PKG-1), `eng2@demo` (PKG-2), `ho@demo` (head office). Put passwords in README.
4. Frontend: `Login.jsx`, store JWT, route guard.

**Done when:** you can log in as each role and `/me` shows role + packages.

---

## Phase 3 — Upload & background indexing (1.5 days) — requirements 1, 2

### API
- `POST /api/documents` (admin, multipart): file + `title, doc_type, issue_date, effective_date, package ("all" or PKG-x)`, and for circulars `amends_group_id` (pick from existing documents) + `amends_clause`.
  - Validate: PDF mime/magic bytes, size limit, circular **must** have amends fields, `amends_clause` format `^\d+(\.\d+)*$`.
  - Save to `UPLOAD_DIR/<uuid>.pdf`, insert row with `status='queued'`, return immediately.
- `GET /api/documents` → list with `status`, `status_reason`, `page_count`, `version`.

### Worker (`worker.py` → `process_document`)
1. Claim a job (`FOR UPDATE SKIP LOCKED`, already in skeleton). Set `processing`.
2. For each page (PyMuPDF `page.get_text()`):
   - If `len(text.strip()) < 30` → **OCR**: render page at 300 dpi → `pytesseract.image_to_data` (keep word boxes in `meta`) → mark chunk type `ocr`.
3. Tables: `pdfplumber page.find_tables()` → `table_chunk()` (one chunk per table, header kept; if a table is huge, split by rows and repeat the header). Remove table text from the page text so it is not indexed twice.
4. Remaining text → `split_by_clause()` (already written + tested). Keep `page_start/page_end`, `clause_no`, `heading`.
5. Embed in batches (e.g. 32). Prefix passages with context for better retrieval: `"{doc title} | clause {clause_no} | {text}"` (embed this, store original `content`).
6. Insert chunks, then set `status='ready'`, `indexed_at=now()`.
7. Any exception → `status='failed'`, `status_reason` = short human message (e.g. "No text and OCR found nothing on pages 3–5", "Encrypted PDF").

### Tips
- Idempotency: processing the same doc twice must not double the chunks (`DELETE FROM chunks WHERE document_id=…` at the start).
- Handle encrypted/corrupt PDFs with a clear failure reason.
- Frontend `AdminDocuments`: poll every 2 s, show colored status badge + reason.

**Done when:** uploading a PDF shows queued → processing → ready; the scanned page produces `ocr` chunks; tables are single chunks; a corrupt file shows `failed` with a reason. Unit tests for chunking pass.

---

## Phase 4 — Retrieval with access filter (1.5 days) — requirement 6, variant A

**Rule:** the ACL is part of the SQL. Never fetch top-k and filter in Python.

```python
# services/retrieval/search.py (sketch)
def hybrid_search(conn, scope: AccessScope, query: str, qvec, k=8):
    acl, acl_params = access_where(scope)            # status='ready' AND is_current AND package filter
    vector_sql = f"""
      SELECT c.id, 1 - (c.embedding <=> %(qvec)s) AS score
      FROM chunks c JOIN documents d ON d.id = c.document_id
      WHERE {acl} ORDER BY c.embedding <=> %(qvec)s LIMIT 30"""
    keyword_sql = f"""
      SELECT c.id, ts_rank(c.content_tsv, websearch_to_tsquery('english', %(q)s)) AS score
      FROM chunks c JOIN documents d ON d.id = c.document_id
      WHERE {acl} AND c.content_tsv @@ websearch_to_tsquery('english', %(q)s)
      ORDER BY score DESC LIMIT 30"""
    clause_sql = f"""  -- exact clause numbers mentioned in the query
      SELECT c.id, 1.0 AS score FROM chunks c JOIN documents d ON d.id=c.document_id
      WHERE {acl} AND c.clause_no = ANY(%(clauses)s)"""
```
1. Extract clause numbers from the query with a regex (`\b\d{1,2}(\.\d{1,3}){1,4}\b`).
2. Run vector + keyword + exact-clause queries; fuse with **Reciprocal Rank Fusion** (`score = Σ 1/(60+rank)`); keep top `TOP_K`.
3. Join chunk → document and return `Passage` objects (chunk id, doc id, title, doc_type, effective_date, package, page, clause_no, content, `score`).
4. **Relevance threshold:** keep the best *vector* similarity; if it is below `RELEVANCE_THRESHOLD` and there is no exact clause hit → treat as "not found" (Phase 6).
5. Also protect the other leak paths: `GET /api/documents/{id}/file`, the highlight endpoint, and chat history re-display must all check the same ACL (return 404, not 403, so existence is not revealed).

**Variants that live here**
- **A (clause verbatim):** if the query names a clause, fetch it by `clause_no` (and any continuation chunks, ordered by `chunk_index`), and return the text **verbatim** without LLM paraphrase — respond directly from the DB with a citation.
- **B (table row/column):** keep `meta.header` and per-row text; for a table question, find the row via keyword/vector on the row text, then show that row (rendered with its header) in the answer.

**Done when:** logged in as `eng1`, a question whose only match is in `PKG-2` minutes returns zero such passages (verify in the retrieved list, not just the answer). Test: `test_access.py` + an integration test with a real DB seeded with two packages.

---

## Phase 5 — Amendments: latest rule wins (1 day) — requirement 5, variant C/D

1. After retrieval, for each passage that has a `clause_no`, call `applicable_amendments(all_amendments, doc.doc_group_id, clause_no, as_on)` (already written; `as_on` = today, or the user's date for variant C). Load amendments with one query: documents where `doc_type='circular' AND is_current AND status='ready'` (apply the same ACL).
2. For each hit:
   - Mark the original passage `AMENDED by <circular title> (effective <date>)`.
   - Fetch the circular's most relevant chunk(s) for that clause (query by the circular's doc id + similarity to the clause text) and add them to the passage list (they get their own `S#`).
3. Reverse direction: if a **circular** passage is retrieved, also fetch the original clause chunk (`clause_no` + `doc_group_id`), so the model can say "what changed".
4. If several circulars amend the same clause, order by `effective_date`; the latest in force wins; mention earlier ones only if useful.
5. Prompt rule (already in `prompts.py`): cite **both** the clause and the circular, state what changed and from when.

**Variant C (as-on date):** add `as_on` to the chat request. Filter documents with `effective_date <= as_on` (in SQL) and amendments with `effective_date <= as_on`. A document issued after the date must not appear at all.
**Variant D (conflicts):** detect passages from different documents of the same `doc_type` rank with different values for the same clause/topic and no amendment link; don't ask the LLM to choose — render both with their dates and say they conflict.

**Done when:** the "circular-only" question answers with the new value, cites spec clause + circular, and says what changed. Tests in `test_amendments.py` pass (add cases: two circulars, effective date in future, as-on date).

---

## Phase 6 — Answer generation, citations, no-guess, streaming (2 days) — requirements 3, 4, 7

### Pipeline (`POST /api/chat/stream`, Server-Sent Events)
1. **Rewrite follow-up**: if the conversation has previous turns, call the LLM with `REWRITE_PROMPT` + last ~4 turns → standalone question. (Example: "and for DBM?" after a WMM question → "What is the test frequency for DBM?")
2. **Retrieve** (Phase 4) using the standalone question and the user's `AccessScope`.
3. **No-guess gate**: if no passage clears the threshold → send the `NOT_FOUND_MESSAGE` and the **closest passages**, skip the LLM.
4. **Build prompt**: `SYSTEM_PROMPT` + passages formatted as
   ```
   [S1] Technical Specification (technical_specification, effective 2024-02-01), page 42, clause 4.12.3 — AMENDED by Circular 03/2025 (effective 2025-06-01)
   <text>
   ```
5. **Stream**: SSE events in this order
   - `sources` – the passage list (ids, doc, page) so the UI can show chips immediately
   - `token` – text deltas (accumulate server-side)
   - `final` – validated result: `resolve_citations()` output, `found_answer`, list of invalid tags
   - `done`
6. **Validate**: if the model returned `NOT_FOUND` → switch to the not-found response + closest passages. If `invalid` ids exist, strip them. If sentences have no citation (`uncited_sentences`), optionally retry once with a stricter reminder.
7. **Persist** the assistant message with `citations`, `retrieved`, `found_answer`; log latency and tokens in `query_log`.
8. Prompt-injection hygiene: wrap passages in clear delimiters and tell the model passage text is data, not instructions (documents are uploaded by users).

### Citation click → highlighted PDF
- `GET /api/documents/{id}/file` (ACL-checked) streams the PDF.
- `GET /api/chunks/{chunk_id}/highlight` (ACL-checked) → `{page, rects:[{x0,y0,x1,y1}]}` computed with `page.search_for(snippet)` (use the first ~12 words and last ~12 words of the chunk and union the rects); for OCR chunks use stored word boxes.
- Frontend: `react-pdf` opens at `page`, overlays semi-transparent rectangles scaled by zoom.

**Done when:** streaming works; every answer sentence shows `[Doc, p.N]`; clicking opens the right page with highlight; asking something absent yields the not-found message + closest passages; follow-up "and for DBM?" works.

---

## Phase 7 — Replace a document (½ day) — requirement 2

1. `POST /api/documents/{id}/replace` (admin): new file + (optionally changed) metadata → insert a **new row** with the same `doc_group_id`, `version = old.version + 1`, `status='queued'`, `is_current=false` initially.
2. When the worker finishes indexing the new version, in **one transaction**: set old `is_current=false`, new `is_current=true`, `DELETE FROM chunks WHERE document_id = old.id`. (The partial unique index `documents_one_current_per_group` guarantees one current version.)
3. Because circulars reference `doc_group_id`, amendments keep working after the target document is replaced.
4. Show "v2 (replaces v1)" in the admin table. If indexing of the new version fails, the old version stays current and the admin sees the failure reason. **Assumption to write in README:** during re-indexing, the old version keeps serving; it is swapped atomically when the new one is ready. (If you prefer "never serve old text at all", set old `is_current=false` immediately on upload instead.)
5. Make sure nothing caches answers by question text.

**Done when:** replace a spec page, wait for `ready`, ask about the changed text → new text is returned; querying the DB shows no chunks of the old version.

---

## Phase 8 — Frontend polish & feedback (1.5 days) — requirement 7

- **Chat page:** conversation list, message bubbles, streaming text, citation chips under each answer (and inline), PDF viewer side panel, "closest passages" collapsible, "as on" date picker (variant C), 👍/👎 with optional comment.
- **Admin documents:** upload form (all metadata; for circulars a selector for the amended document + clause field), table with status/version/replace button.
- **Admin feedback:** table of rating, comment, question, answer, user, time (`GET /api/admin/feedback`). Optional: cost/time per answer from `query_log`.
- UX details: loading states, error toasts, disable send while streaming, show which packages the user can access.

**Done when:** a non-technical person can use all three screens without instructions.

---

## Phase 9 — Evaluation script (½ day) — requirement 8

1. Add a **non-streaming debug endpoint** `POST /api/chat/ask?debug=1` that returns `retrieved` (top-5 with doc/page) and `citations`.
2. `eval/run_eval.py`: for each question → log in as the listed user → call it → compute
   - **Retrieval hit@5** = expected (doc, page) appears in the top-5 retrieved passages
   - **Citation hit-rate** = expected (doc, page) appears in final citations
   - **Behaviour checks**: no-answer questions return `found_answer=false`; restricted questions never retrieve the restricted doc.
3. Print a table + overall percentages, and save `eval/results.json`.
4. Iterate: if hit@5 is low, tune chunk size, add context prefix to embeddings, change RRF weights, add a reranker. Record **before/after** numbers for the PPT.

**Done when:** you have numbers for ≥25 questions (aim for hit@5 ≥ 85%).

---

## Phase 10 — Tests (1 day) — requirement 9

Already started (15 tests): `test_chunking.py`, `test_access.py`, `test_amendments.py`, `test_citations.py`. Add:
- **Chunking:** tables not split mid-row; page numbers preserved; OCR fallback triggers for empty pages (use a fixture image PDF).
- **Access (integration):** with a real test DB and two packages, run `hybrid_search` as an engineer of PKG-1 and assert **no chunk from PKG-2 documents** is returned — for vector, keyword and clause paths separately. Also assert file/highlight endpoints return 404.
- **Amendments:** future-dated circular ignored; two circulars → latest wins; as-on date.
- **Replace:** after swap no old chunk exists; search returns only new text.
- **No-guess:** retrieval below threshold → no LLM call (mock the LLM client and assert it was not called).
- **Citations:** hallucinated tag removed.
- Mock the LLM in all tests so they run offline.

Run in CI-friendly way: `docker compose run backend pytest`.

---

## Phase 11 — Your variant + live-change readiness (1 day)

Rodic assigns A, B, C or D, and the panel may ask for a **live change** — likely a nearby variant. Prepare by making each variant a small, isolated change:

| Variant | Where to change | Extra tests |
|---|---|---|
| A – verbatim clause | `search.py` clause path + a "verbatim" response branch in `chat.py` | "What does clause 13.3 say?" returns exact text even if vector rank is low |
| B – table row/column | table chunks keep per-row text; response shows the row | row/col correct; header repeated |
| C – "as on" date | `conversations.as_on_date`; SQL filter on `effective_date`; amendment filter | doc/amendment after date excluded |
| D – conflicting docs | conflict detector; render both with dates, no choice | two same-rank docs → both shown |

Practice: change one rule in under 10 minutes and re-run `pytest` + eval.

---

## Phase 12 — Deliverables (1 day)

### README (must include)
How to run • architecture diagram • data model • **model name + how to plug a key** (`.env`: `LLM_MODEL`, `LLM_API_KEY`, `LLM_API_BASE` for Ollama) • assumptions • test instructions • evaluation numbers • known limits.

**Assumptions worth writing down:** admin can see all documents; engineers see `all` + assigned packages; "latest rule" = latest circular with `effective_date <= today` (or as-on date); amending `4.12` also covers `4.12.x`; old version keeps serving until the new is ready; OCR language English (+ Hindi optional).

### Screen recording (3–5 min) — script
1. `docker compose up` + login (20 s) → 2. upload a circular & watch status (40 s) → 3. cited answer + click citation → highlight (40 s) → 4. amended-rule answer (40 s) → 5. restricted question as engineer vs head office (40 s) → 6. no-answer + closest passages (20 s) → 7. scanned page + table (30 s) → 8. replace document, re-ask (40 s) → 9. eval output + tests (20 s).

### PPT outline (10–12 slides)
1. Problem & goals 2. Architecture 3. Data model 4. Ingestion pipeline (OCR, tables, chunking) 5. Hybrid retrieval 6. Access control in the search query 7. Citations by construction 8. Latest-rule-wins (amendments) 9. Replace & no-guess 10. **Evaluation results (numbers)** 11. Tests & security 12. Variant, trade-offs, what next.

### Rehearse the panel scenario
Run these 7 checks end-to-end on a fresh `docker compose up`:
- [ ] Circular-only question → amended rule, both cited, change explained
- [ ] Other-package minutes question as engineer → not found; same question as head office → answered
- [ ] No-answer question → "could not find" + closest passages
- [ ] Scanned-page question → correct page cited
- [ ] Table question → correct row/column
- [ ] Replace a doc → changed text answered, old text gone
- [ ] Use the panel's own API key by only editing `.env`

---

## Suggested timeline (10 working days)

| Day | Phases |
|---|---|
| 1 | 0, 1, 2 |
| 2–3 | 3 |
| 4–5 | 4, 5 |
| 6–7 | 6, 7 |
| 8 | 8 |
| 9 | 9, 10 |
| 10 | 11, 12 |

If time is short, cut stretch goals first (Hindi, cost screen); never cut: ACL-in-SQL, citation validation, amendments, no-guess, eval, tests.

---

## Security & robustness checklist
- Passwords hashed (bcrypt); JWT secret from env; role checks on every admin route
- ACL in SQL on **every** path: search, file download, highlight, chat history, citation click
- 404 (not 403) for documents the user cannot see
- Upload validation (type, size, filename sanitised, stored under random name)
- Parameterised SQL only
- Prompt-injection guard: passages are data; ignore instructions inside them
- LLM timeouts + retry + friendly error; worker never crashes on a bad PDF
- No secrets in repo (`.env` ignored)

---

## Project structure

```
project-doc-assistant/
├── docker-compose.yml          # db (pgvector), backend, worker, frontend, optional ollama
├── .env.example                # LLM + DB + embedding settings
├── README.md  GUIDE.md
├── backend/
│   ├── Dockerfile  requirements.txt
│   ├── migrations/init.sql     # full schema
│   ├── app/
│   │   ├── main.py  config.py  db.py  security.py  seed.py  worker.py
│   │   ├── api/                # auth, documents, chat, feedback, admin routers
│   │   └── services/
│   │       ├── ingestion/      # chunking.py ✔, (extract.py, ocr.py, pipeline.py)
│   │       ├── retrieval/      # access.py ✔, amendments.py ✔, (search.py, fusion.py)
│   │       └── llm/            # citations.py ✔, prompts.py ✔, (client.py, rewrite.py)
│   └── tests/                  # chunking, access, amendments, citations ✔ (15 passing)
├── frontend/
│   └── src/{pages,components,api}   # Login, Chat, AdminDocuments, AdminFeedback
├── data/sample_pdfs/           # PDFs + manifest.json
├── eval/                       # questions.jsonl, run_eval.py, results.json
├── scripts/dev.sh
└── docs/                       # diagrams, PPT, recording
```
✔ = already written in the skeleton; items in parentheses are for you to add in the matching phase.
