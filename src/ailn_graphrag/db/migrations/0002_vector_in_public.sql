-- 0002 The pgvector extension in schema public, where LightRAG looks for its type (LD-21, LDR-0033).
-- Applied migrations are frozen: change the schema with a new numbered file (LDR-0023).
-- Postgres puts an extension in the first schema of search_path ("$user", public): when the role
-- is named like a schema that exists (role `ailn`, schema `ailn`), a bare CREATE EXTENSION lands
-- there, and LightRAG's register_vector, which looks in public, fails. Creating it here, in public,
-- first makes that impossible. A no-op where the extension already exists (the Docker init SQL
-- creates it), so it needs no superuser there.
CREATE EXTENSION IF NOT EXISTS vector SCHEMA public;
