-- 0007 A legend's colour slots grow from 8 to 16: slots 9–16 are the second palette, drawn as
-- hollow rings (LDR-0058). Applied migrations are frozen: change the schema with a new numbered
-- file (LDR-0023).
ALTER TABLE ailn.legend_type DROP CONSTRAINT ck_legend_type_slot;
ALTER TABLE ailn.legend_type ADD CONSTRAINT ck_legend_type_slot CHECK (slot IS NULL OR slot BETWEEN 1 AND 16);
