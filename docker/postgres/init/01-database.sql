-- Runs once, on first start of an empty data volume (docker-entrypoint-initdb.d).
-- ailn_graphrag: LightRAG's tables (it creates and migrates them itself) and AILN's schema `ailn`
-- (numbered migrations, `ailn-graphrag db migrate`). LDR-0011, LDR-0023.
CREATE DATABASE ailn_graphrag OWNER ailn;
\connect ailn_graphrag
-- LightRAG's Postgres storages run CREATE EXTENSION IF NOT EXISTS vector themselves, which needs a
-- superuser unless the extension already exists; create it here so a non-superuser role also works.
CREATE EXTENSION IF NOT EXISTS vector;
