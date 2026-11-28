-- 0006 Entity resolution and the custom legend (C05, LDR-0057): aliases, legend types, resolution
-- jobs and their candidate groups, rejected pairs, and the merge log with its before-state.
-- Applied migrations are frozen: change the schema with a new numbered file (LDR-0023).
-- Entity names are graph metadata (as LightRAG stores them); descriptions appear only in a merge's
-- before-state, which is what undo needs, and in no log or span.

-- An alias maps a name to its canonical entity, per store. ``alias_key`` is LightRAG's normalised
-- name, case-folded (the extraction hook matches on it).
CREATE TABLE ailn.alias (
    store TEXT NOT NULL,
    alias_key TEXT NOT NULL,
    alias TEXT NOT NULL,
    canonical TEXT NOT NULL,
    source TEXT NOT NULL,
    created_by TEXT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    CONSTRAINT pk_alias PRIMARY KEY (store, alias_key),
    CONSTRAINT fk_alias_store FOREIGN KEY (store) REFERENCES ailn.store (name) ON DELETE CASCADE,
    CONSTRAINT ck_alias_source CHECK (source IN ('glossary', 'merge', 'manual')),
    CONSTRAINT ck_alias_created_by CHECK (created_by IN ('cli', 'api', 'console', 'python'))
);
CREATE INDEX ix_alias_canonical ON ailn.alias (store, canonical);

-- A store's legend: the entity types extraction is told to use, with their colour slot (1–8 of the
-- validated palette, LDR-0055) and order.
CREATE TABLE ailn.legend_type (
    store TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    slot INTEGER,
    position INTEGER NOT NULL,
    CONSTRAINT pk_legend_type PRIMARY KEY (store, name),
    CONSTRAINT fk_legend_type_store FOREIGN KEY (store) REFERENCES ailn.store (name) ON DELETE CASCADE,
    CONSTRAINT ck_legend_type_slot CHECK (slot IS NULL OR slot BETWEEN 1 AND 8),
    CONSTRAINT uq_legend_type_slot UNIQUE (store, slot)
);

-- A duplicate-finding job.
CREATE TABLE ailn.resolution_job (
    job_id TEXT NOT NULL,
    store TEXT NOT NULL,
    options JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL DEFAULT 'running',
    progress JSONB NOT NULL DEFAULT '{}'::jsonb,
    counts JSONB NOT NULL DEFAULT '{}'::jsonb,
    error TEXT,
    started_by TEXT NOT NULL,
    started_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    finished_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT pk_resolution_job PRIMARY KEY (job_id),
    CONSTRAINT fk_resolution_job_store FOREIGN KEY (store) REFERENCES ailn.store (name) ON DELETE CASCADE,
    CONSTRAINT ck_resolution_job_status CHECK (status IN ('running', 'succeeded', 'failed', 'cancelled')),
    CONSTRAINT ck_resolution_job_started_by CHECK (started_by IN ('cli', 'api', 'console', 'python'))
);
CREATE INDEX ix_resolution_job_store_started ON ailn.resolution_job (store, started_at DESC);

-- A candidate group: entities that may be one thing, with the evidence for each pair.
CREATE TABLE ailn.resolution_candidate (
    job_id TEXT NOT NULL,
    group_id INTEGER NOT NULL,
    names TEXT[] NOT NULL,
    evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
    score REAL NOT NULL,
    verdict JSONB,
    decision TEXT NOT NULL DEFAULT 'pending',
    canonical TEXT,
    decided_by TEXT,
    decided_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT pk_resolution_candidate PRIMARY KEY (job_id, group_id),
    CONSTRAINT fk_resolution_candidate_job FOREIGN KEY (job_id) REFERENCES ailn.resolution_job (job_id) ON DELETE CASCADE,
    CONSTRAINT ck_resolution_candidate_decision CHECK (decision IN ('pending', 'accepted', 'rejected', 'stale')),
    CONSTRAINT ck_resolution_candidate_names CHECK (cardinality(names) >= 2)
);

-- "Not the same": a pair a reviewer rejected is never proposed again. Keys as ``alias_key``,
-- the lesser first.
CREATE TABLE ailn.resolution_rejection (
    store TEXT NOT NULL,
    a_key TEXT NOT NULL,
    b_key TEXT NOT NULL,
    rejected_by TEXT NOT NULL,
    rejected_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    CONSTRAINT pk_resolution_rejection PRIMARY KEY (store, a_key, b_key),
    CONSTRAINT fk_resolution_rejection_store FOREIGN KEY (store) REFERENCES ailn.store (name) ON DELETE CASCADE,
    -- Byte order, as Python sorts: the database's collation would order 'co-op' and 'coal' otherwise.
    CONSTRAINT ck_resolution_rejection_order CHECK (a_key COLLATE "C" < b_key COLLATE "C")
);

-- Every merge, with what undo needs: the sources' and the target's properties and the sources'
-- relations before the merge.
CREATE TABLE ailn.merge_log (
    merge_id TEXT NOT NULL,
    store TEXT NOT NULL,
    job_id TEXT,
    sources TEXT[] NOT NULL,
    target TEXT NOT NULL,
    target_existed BOOLEAN NOT NULL,
    before_state JSONB NOT NULL,
    merged_by TEXT NOT NULL,
    merged_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    undone_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT pk_merge_log PRIMARY KEY (merge_id),
    CONSTRAINT fk_merge_log_store FOREIGN KEY (store) REFERENCES ailn.store (name) ON DELETE CASCADE,
    CONSTRAINT ck_merge_log_merged_by CHECK (merged_by IN ('cli', 'api', 'console', 'python'))
);
CREATE INDEX ix_merge_log_store_merged ON ailn.merge_log (store, merged_at DESC);
