-- 0001 Core tables: stores, ingest runs, the document catalog, run results, gateway blocks.
-- Applied migrations are frozen: change the schema with a new numbered file (LDR-0023).
-- No content is stored here: titles and source ids are metadata; blocks keep a hash, never text.

CREATE EXTENSION IF NOT EXISTS pg_trgm;  -- trigram search on document titles and sources (LD-04)

-- A store is a LightRAG workspace (LDR-0018). Its name is the workspace name.
CREATE TABLE ailn.store (
    name TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    embedding_model TEXT NOT NULL,
    embedding_dimensions INTEGER NOT NULL,
    chunking JSONB NOT NULL DEFAULT '{}'::jsonb,
    legend_profile TEXT,
    ailn_version TEXT NOT NULL,
    lightrag_version TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    CONSTRAINT pk_store PRIMARY KEY (name),
    CONSTRAINT ck_store_name CHECK (name ~ '^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$'),
    CONSTRAINT ck_store_embedding_dimensions CHECK (embedding_dimensions > 0)
);

-- One call to ingest (C01). run_id is LightRAG's track id.
CREATE TABLE ailn.ingest_run (
    run_id TEXT NOT NULL,
    store TEXT NOT NULL,
    source TEXT NOT NULL,
    options JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL DEFAULT 'running',
    started_by TEXT NOT NULL,
    started_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    finished_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT pk_ingest_run PRIMARY KEY (run_id),
    CONSTRAINT fk_ingest_run_store FOREIGN KEY (store) REFERENCES ailn.store (name) ON DELETE CASCADE,
    CONSTRAINT ck_ingest_run_status CHECK (status IN ('running', 'succeeded', 'failed', 'cancelled')),
    CONSTRAINT ck_ingest_run_started_by CHECK (started_by IN ('cli', 'api', 'console', 'python')),
    CONSTRAINT ck_ingest_run_finished CHECK (finished_at IS NULL OR finished_at >= started_at)
);
CREATE INDEX ix_ingest_run_store_started ON ailn.ingest_run (store, started_at DESC);

-- The document catalog (LDR-0020): what LightRAG's insert API can't hold.
CREATE TABLE ailn.document (
    store TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    url TEXT,
    loader TEXT NOT NULL,
    loader_fields JSONB NOT NULL DEFAULT '{}'::jsonb,
    content_sha256 TEXT NOT NULL,
    run_id TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    CONSTRAINT pk_document PRIMARY KEY (store, doc_id),
    CONSTRAINT uq_document_source UNIQUE (store, source_id),
    CONSTRAINT fk_document_store FOREIGN KEY (store) REFERENCES ailn.store (name) ON DELETE CASCADE,
    CONSTRAINT fk_document_run FOREIGN KEY (run_id) REFERENCES ailn.ingest_run (run_id) ON DELETE SET NULL,
    CONSTRAINT ck_document_sha256 CHECK (content_sha256 ~ '^[0-9a-f]{64}$')
);
CREATE INDEX ix_document_title_trgm ON ailn.document USING gin (title gin_trgm_ops);
CREATE INDEX ix_document_source_trgm ON ailn.document USING gin (source_id gin_trgm_ops);

-- Each document's outcome in a run, from LightRAG's aget_docs_by_track_id. No foreign key to
-- ailn.document: a run's history outlives a deleted document. status is LightRAG's DocStatus value.
CREATE TABLE ailn.run_document (
    run_id TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    status TEXT NOT NULL,
    chunks INTEGER,
    error_class TEXT,
    CONSTRAINT pk_run_document PRIMARY KEY (run_id, doc_id),
    CONSTRAINT fk_run_document_run FOREIGN KEY (run_id) REFERENCES ailn.ingest_run (run_id) ON DELETE CASCADE,
    CONSTRAINT ck_run_document_chunks CHECK (chunks IS NULL OR chunks >= 0)
);

-- The blocked-content ledger (LDR-0019): a gateway block during a run. doc_id and chunk_id are
-- filled by the reconcile step at the end of the run. Never text: the chunk's SHA-256 only.
CREATE TABLE ailn.block (
    block_id BIGINT GENERATED ALWAYS AS IDENTITY,
    run_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    chunk_sha256 TEXT NOT NULL,
    doc_id TEXT,
    chunk_id TEXT,
    blocked_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    CONSTRAINT pk_block PRIMARY KEY (block_id),
    CONSTRAINT fk_block_run FOREIGN KEY (run_id) REFERENCES ailn.ingest_run (run_id) ON DELETE CASCADE,
    CONSTRAINT ck_block_kind CHECK (kind IN ('chat', 'embedding')),
    CONSTRAINT ck_block_sha256 CHECK (chunk_sha256 ~ '^[0-9a-f]{64}$')
);
CREATE INDEX ix_block_run ON ailn.block (run_id);
