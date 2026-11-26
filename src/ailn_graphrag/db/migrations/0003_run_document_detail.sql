-- 0003 What a run did with each document, beyond LightRAG's status (C01, LDR-0034).
-- Applied migrations are frozen: change the schema with a new numbered file (LDR-0023).
-- name: the unique LightRAG name the source was ingested under (LDR-0032).
-- redacted: the text LightRAG indexed was redacted (policy "always", or a redacted retry).
-- outcome: AILN's view: new, replaced, unchanged, duplicate, unsupported, refused, failed.
ALTER TABLE ailn.run_document
    ADD COLUMN name TEXT,
    ADD COLUMN redacted BOOLEAN NOT NULL DEFAULT false,
    ADD COLUMN outcome TEXT NOT NULL DEFAULT 'new',
    ADD CONSTRAINT ck_run_document_outcome CHECK (
        outcome IN ('new', 'replaced', 'unchanged', 'duplicate', 'unsupported', 'refused', 'failed')
    );
