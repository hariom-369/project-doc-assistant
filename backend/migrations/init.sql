CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE TABLE users (
  id            SERIAL PRIMARY KEY,
  email         TEXT UNIQUE NOT NULL,
  name          TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  role          TEXT NOT NULL CHECK (role IN ('admin','engineer','head_office')),
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Engineers are assigned to one or more packages
CREATE TABLE user_packages (
  user_id INT  NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  package TEXT NOT NULL,
  PRIMARY KEY (user_id, package)
);

CREATE TABLE documents (
  id                 SERIAL PRIMARY KEY,
  doc_group_id       UUID NOT NULL DEFAULT gen_random_uuid(),  -- stable across versions
  version            INT  NOT NULL DEFAULT 1,
  title              TEXT NOT NULL,
  doc_type           TEXT NOT NULL CHECK (doc_type IN
                       ('contract_conditions','technical_specification','quality_manual','circular','minutes','other')),
  issue_date         DATE,
  effective_date     DATE,
  package            TEXT NOT NULL DEFAULT 'all',              -- 'all' or e.g. 'PKG-1'
  -- circulars only: what they amend (by group id so replacing the target keeps the link)
  amends_group_id    UUID,
  amends_clause      TEXT,
  file_path          TEXT NOT NULL,
  original_filename  TEXT NOT NULL,
  sha256             TEXT,
  page_count         INT,
  status             TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','processing','ready','failed')),
  status_reason      TEXT,
  is_current         BOOLEAN NOT NULL DEFAULT TRUE,            -- FALSE once replaced by a newer version
  uploaded_by        INT REFERENCES users(id),
  created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
  indexed_at         TIMESTAMPTZ,
  claimed_at         TIMESTAMPTZ                               -- set when a worker takes the job
);
CREATE INDEX documents_group_idx  ON documents (doc_group_id);
CREATE INDEX documents_status_idx ON documents (status);
CREATE UNIQUE INDEX documents_one_current_per_group ON documents (doc_group_id) WHERE is_current;

CREATE TABLE chunks (
  id          BIGSERIAL PRIMARY KEY,
  document_id INT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  chunk_index INT NOT NULL,
  page_start  INT NOT NULL,
  page_end    INT NOT NULL,
  chunk_type  TEXT NOT NULL CHECK (chunk_type IN ('text','table','ocr')),
  clause_no   TEXT,                 -- e.g. '4.12.3' when the chunk starts at a numbered clause
  heading     TEXT,
  content     TEXT NOT NULL,
  meta        JSONB NOT NULL DEFAULT '{}',   -- table header, row count, ocr confidence, word boxes...
  content_tsv TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
  embedding   vector(384)
);
CREATE INDEX chunks_doc_idx    ON chunks (document_id);
CREATE INDEX chunks_clause_idx ON chunks (clause_no);
CREATE INDEX chunks_tsv_idx    ON chunks USING GIN (content_tsv);
CREATE INDEX chunks_vec_idx    ON chunks USING hnsw (embedding vector_cosine_ops);

CREATE TABLE conversations (
  id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id    INT NOT NULL REFERENCES users(id),
  as_on_date DATE,                   -- variant C
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE messages (
  id              BIGSERIAL PRIMARY KEY,
  conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  role            TEXT NOT NULL CHECK (role IN ('user','assistant')),
  content         TEXT NOT NULL,
  citations       JSONB NOT NULL DEFAULT '[]',   -- validated [{chunk_id, document, page}]
  retrieved       JSONB NOT NULL DEFAULT '[]',   -- chunk ids + scores, for debugging/eval
  found_answer    BOOLEAN,
  created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE feedback (
  id         BIGSERIAL PRIMARY KEY,
  message_id BIGINT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
  user_id    INT NOT NULL REFERENCES users(id),
  rating     SMALLINT NOT NULL CHECK (rating IN (-1, 1)),
  comment    TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- stretch: time & cost per answer
CREATE TABLE query_log (
  message_id   BIGINT PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
  retrieval_ms INT, llm_ms INT, tokens_in INT, tokens_out INT, cost_usd NUMERIC(10,6)
);
