-- 0004 Two more run outcomes (C01, LDR-0035): 'resumed' (LightRAG hadn't finished the document in
-- an earlier run; this run finished it) and 'removed' (pruned: its source is gone).
-- Applied migrations are frozen: change the schema with a new numbered file (LDR-0023).
ALTER TABLE ailn.run_document DROP CONSTRAINT ck_run_document_outcome;
ALTER TABLE ailn.run_document ADD CONSTRAINT ck_run_document_outcome CHECK (
    outcome IN ('new', 'replaced', 'unchanged', 'resumed', 'duplicate', 'unsupported', 'refused', 'failed', 'removed')
);
