# Project Document Assistant (Cited RAG Chatbot)

An assistant for one road project's documents (contract conditions, technical specification, quality manual, amending circulars, package-restricted minutes and scanned memos). Answers come only from retrieved documents, cite `[Document, p.N]` with click-to-highlight, apply the latest circular in force, and enforce access control inside the search SQL.

---

## Live Demo

Use the links below to open and test the deployed application directly (sign in using any of the [Demo accounts](#demo-accounts) below):

- **Web Application (Direct Public Link):** https://frontend-production-f0445db0.up.railway.app
- **Backend API & Interactive Docs (Swagger):** https://backend-production-74eb892a.up.railway.app/docs
- **Backend Health Check:** https://backend-production-74eb892a.up.railway.app/api/health
- **Vercel Frontend Deployment:** https://project-doc-assistant-janardana.vercel.app *(requires Vercel team login if Deployment Protection is enabled; use the direct public link above for instant access)*

---

## Quick start

```bash
cp .env.example .env      # then add LLM_API_KEY and set your own JWT_SECRET
docker compose up --build
```

- Web UI: http://localhost:5173
- API docs: http://localhost:8000/docs
- Health: http://localhost:8000/api/health

On first boot the backend creates the demo users and queues the sample PDFs listed in `data/sample_pdfs/manifest.json`; the worker indexes them in the background. The first image build is large and slow (PyTorch and the embedding model are baked in).

**Upgrading an existing install:** chunking and the sample quality manual have changed, so documents indexed earlier should be rebuilt. `docker compose down -v` deletes the database and uploads, and the next `up` re-seeds the samples. Do this only if you have nothing uploaded that you need to keep.

### Demo accounts

| Email | Password | Role | Sees |
|---|---|---|---|
| `admin@demo` | `admin123` | admin | everything; upload, replace, feedback, stats |
| `eng1@demo` | `eng123` | engineer | `all` + `PKG-1` |
| `eng2@demo` | `eng123` | engineer | `all` + `PKG-2` |
| `ho@demo` | `ho123` | head office | everything |

These are demo credentials; change or remove them for any real deployment.

---

## LLM: which model, and how to plug in a key

The backend calls the LLM through **LiteLLM**. The default is `gemini/gemini-3.8-flash`. Model names are retired over time, and free-tier availability should be checked with the provider. Switching needs only `.env`:

```env
# Gemini
LLM_MODEL=gemini/gemini-3.8-flash
LLM_API_KEY=<key>

# Groq
LLM_MODEL=groq/llama-3.3-70b-versatile
LLM_API_KEY=<key>

# Local Ollama (no key):  docker compose --profile local-llm up --build
LLM_MODEL=ollama/llama3.1:8b
LLM_API_BASE=http://ollama:11434
```

Restart the `backend` container after editing. Embeddings run locally (`BAAI/bge-small-en-v1.5`, 384 dimensions) and need no key.

Without a key, login, upload, indexing, search, verbatim clause lookup (variant A), conflict display (variant D) and the not-found response still work; written answers return an error explaining that the key is missing.

---

## Architecture

```
React + Vite (nginx :5173)
      |  /api  (JSON + Server-Sent Events)
      v
FastAPI backend ---- LiteLLM ----> Gemini / Groq / Ollama
      |
      |  one SQL query = ACL + vector + keyword + clause lookup
      v
PostgreSQL 16 + pgvector <---- worker (FOR UPDATE SKIP LOCKED)
                                PyMuPDF, pdfplumber, Tesseract, BGE embeddings
```

**Why this stack:** Python has the strongest PDF, OCR and embedding libraries. Keeping vectors, full-text index, metadata and permissions in one Postgres means the access filter is part of the search itself and there is no second store to keep in sync. The job queue is a Postgres query, so no Redis is needed.

### Ingestion
- Running text is split at numbered clauses (`4.12.3`, `505.2`); text continuing onto the next page keeps its clause number.
- Each table is one markdown chunk with its caption; oversized tables split only between rows and repeat the header.
- Pages with almost no text layer are OCR'd at 300 dpi; word boxes are kept for highlighting.
- A failed document shows a reason. A job abandoned by a crashed worker is retried after `STALE_JOB_MINUTES`.

### Question pipeline
1. Follow-ups are rewritten into standalone questions.
2. Hybrid search (vector, keyword, exact clause and sub-clauses) fused with Reciprocal Rank Fusion, filtered by the user's access scope in SQL.
3. No-guess gate: if nothing is relevant enough, the LLM is not called and the closest passages are shown.
4. Amendment enrichment places the circular in force next to the clause it changes; older circulars are flagged superseded and future ones "not yet in force".
5. The model cites passage ids only (`[S1]`); the server maps them to document and page and drops invented ids. An answer with no valid citation is replaced by the not-found response.

### Access control
`AccessScope` is required by every search. File download and highlight return **404** for documents the user cannot see. Stored chat answers are hidden if the user has since lost access to a document they used.

---

## Data model (`backend/migrations/init.sql`)

| Table | Contents |
|---|---|
| `users`, `user_packages` | bcrypt hashes, role, assigned packages |
| `documents` | version chain (`doc_group_id`, `version`, `is_current`), type, dates, package, `amends_group_id`, `amends_clause`, status and reason |
| `chunks` | page, type (`text`, `table`, `ocr`), `clause_no`, content, metadata, `tsvector`, `vector(384)` |
| `conversations`, `messages` | per-conversation as-on date, citations, retrieved passages |
| `feedback`, `query_log` | ratings and comments; latency, tokens, cost |

---

## Variants

| Variant | Behaviour |
|---|---|
| A: verbatim clause | "What does clause 13.3 say?" quotes the stored text without the LLM. Naming a document narrows the lookup. With variant A selected, any clause query is quoted. |
| B: table row | The matching row is shown with its header under answers that cite a table. |
| C: as-on date (default) | Documents issued or effective after the date are excluded in SQL, as are later amendments. |
| D: conflicting documents | Two same-type documents that disagree, with no amendment link, are both quoted with their dates; the LLM is not asked to choose. |

Set `ACTIVE_VARIANT` and `ENABLE_VARIANT_A..D` in `.env`, or pick a mode in the chat sidebar.

---

## Tests

```bash
docker compose run --rm backend pytest -q
```

The suite covers chunking, OCR fallback, access filtering, amendments, citations, no-guess, variants, highlighting and version replacement, with the LLM mocked. `tests/test_integration_db.py` creates and drops a separate `<db>_test` database and is skipped when PostgreSQL is not reachable.

## Sample data and evaluation

`python scripts/generate_sample_pdfs.py` regenerates the 21 synthetic PDFs, the manifest and 33 evaluation questions (needs `reportlab` and `pillow`).

With the stack running:

```bash
python eval/run_eval.py --retrieval-only   # retrieval hit@5 and leak checks, no key needed
python eval/run_eval.py --delay 4          # full run with citations; delay helps with rate limits
```

### Results

| Metric | Value |
|---|---|
| Retrieval hit@5 | not yet measured |
| Citation hit-rate | not yet measured |
| No-answer / restricted behaviour | not yet measured |
| Questions with access leaks | not yet measured |

Fill this table from `eval/results.json` after a run.

**Calibrating `RELEVANCE_THRESHOLD`:** the default `0.55` is a starting estimate, not a measured value. After a retrieval-only run, compare `best_vector_sim` in `eval/results_retrieval.json` for answerable and no-answer questions and set the threshold between them. Too high refuses real questions; too low leaves refusal to the LLM.

---

## Assumptions

- Admin and head office see all packages; engineers see `all` plus their assigned packages.
- The latest rule is the circular with the newest effective date on or before today (or the as-on date).
- Amending `4.12` also covers `4.12.x`, but not `4.1`.
- During replacement the old version keeps serving until the new one is indexed, then they swap in one transaction and old chunks are deleted. If indexing fails the old version stays.
- Circulars require an effective date and amend a base document, not another circular.
- As-on date queries use current document versions; replaced versions are not kept searchable.

## Known limits

- Conflict detection relies on word overlap plus differing numbers or grades, so purely qualitative contradictions are missed.
- Clause detection expects numbered lines followed by a capitalised word.
- Tables continuing across pages are indexed as one table per page.
- Highlighting on scans depends on OCR quality.
- OCR defaults to English; set `OCR_LANG=eng+hin` for Hindi scans (the embedding model remains English).

See [docs/architecture_and_demo_notes.md](docs/architecture_and_demo_notes.md) for the demo script and slide content.
