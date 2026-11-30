"""Renaming an imported store's documents (LDR-0040) when a document's id is also its name."""

from __future__ import annotations

from ailn_graphrag.engine import lightrag_api, unique_name
from ailn_graphrag.lightrag_import.renames import plan_renames


def test_an_id_that_is_also_the_file_name_becomes_the_new_id():
    # A passage store inserts each passage with ids= equal to file_paths=.
    old = "p-0123456789abcdef-0002"
    renames = plan_renames(
        {old: {"status": "processed", "file_path": old, "chunks_list": [f"{old}-chunk-000"]}},
        {f"{old}-chunk-000": {"full_doc_id": old, "file_path": old}},
    )
    new_name = unique_name(old)
    new_id = lightrag_api.doc_id_for(new_name)
    assert renames.key(old) == new_id  # the status row's key: the id, not the name
    row = renames.apply({"file_path": old, "full_doc_id": old, "chunks_list": [f"{old}-chunk-000"]})
    assert row == {"file_path": new_name, "full_doc_id": new_id, "chunks_list": [f"{new_id}-chunk-000"]}
    assert renames.apply({"file_path": f"{old}<SEP>other"})["file_path"] == f"{new_name}<SEP>other"
    assert renames.apply({"source_id": f"{old}-chunk-000<SEP>x"})["source_id"] == f"{new_id}-chunk-000<SEP>x"
    assert renames.apply({"description": old}) == {"description": new_id}  # ids anywhere else, as before
