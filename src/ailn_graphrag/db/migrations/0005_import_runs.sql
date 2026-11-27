-- 0005 Imports of LightRAG folders are runs too (LDR-0040): their kind, and their progress for the
-- CLI and the console to follow (phase, done, total, phases done, timings).
-- Applied migrations are frozen: change the schema with a new numbered file (LDR-0023).
ALTER TABLE ailn.ingest_run
    ADD COLUMN kind TEXT NOT NULL DEFAULT 'ingest',
    ADD COLUMN progress JSONB NOT NULL DEFAULT '{}'::jsonb,
    ADD CONSTRAINT ck_ingest_run_kind CHECK (kind IN ('ingest', 'import'));
