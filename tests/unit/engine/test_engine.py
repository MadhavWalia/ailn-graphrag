"""Engine parts that need no database: source names, the LightRAG adapter's contract, registry checks."""

from __future__ import annotations

import inspect
import logging
import sys
from pathlib import Path

import pytest

from ailn_graphrag.config import load_settings
from ailn_graphrag.engine import StoreMismatchError, lightrag_api, registry, unique_name
from ailn_graphrag.engine.registry import StoreRecord, StoreRegistry

NO_TOML = Path("/nonexistent/ailn.toml")


# --- unique source names (LDR-0032) ---------------------------------------------------------------


def test_same_file_name_in_two_places_gets_two_names():
    a, b = unique_name("docs/index.md"), unique_name("other/index.md")
    assert a != b and a.startswith("index-") and b.endswith(".md")
    assert unique_name("docs/index.md") == a  # stable: same source, same name, same doc id


@pytest.mark.parametrize(
    "source, file_name, expected",
    [
        ("article-42", None, r"article-42-[0-9a-f]{8}\.txt"),
        ("https://help.example/a?b=1", "How to [dispute].HTML", r"How-to-dispute-[0-9a-f]{8}\.html"),
        ("weird name (v2).PDF", None, r"weird-name-v2-[0-9a-f]{8}\.pdf"),
        ("C:\\docs\\notes.txt", None, r"notes-[0-9a-f]{8}\.txt"),
        (".env", None, r"env-[0-9a-f]{8}\.txt"),
        ("x" * 200 + ".md", None, r"x{80}-[0-9a-f]{8}\.md"),
    ],
)
def test_names_are_safe_and_keep_their_suffix(source, file_name, expected):
    import re

    assert re.fullmatch(expected, unique_name(source, file_name))


def test_a_source_needs_an_id():
    with pytest.raises(ValueError):
        unique_name("  ")


# --- the adapter's contract with LightRAG 1.5.8 (LD-01) ------------------------------------------


def test_the_route_helpers_take_what_the_adapter_passes():
    lightrag_api._ready()
    from lightrag.api.routers import document_routes as dr

    enqueue = inspect.signature(dr.pipeline_enqueue_file).parameters
    assert list(enqueue)[:3] == ["rag", "file_path", "track_id"]
    index = inspect.signature(dr.pipeline_index_texts).parameters
    assert {"rag", "texts", "file_sources", "track_id", "chunking"} <= set(index)
    import typing

    strategies = set(typing.get_args(dr.TextChunkingStrategy))
    assert {"fixed_token", "recursive_character", "paragraph_semantic"} <= strategies


def test_doc_ids_follow_lightrags_rule():
    from lightrag.utils import compute_mdhash_id

    assert lightrag_api.source_name("folder/sub/index-1a2b3c4d.md") == "index-1a2b3c4d.md"  # LD-17
    assert lightrag_api.doc_id_for("folder/index-1a2b3c4d.md") == compute_mdhash_id("index-1a2b3c4d.md", prefix="doc-")


def test_ready_hides_argv_from_lightrag_and_quietens_its_logger(monkeypatch):
    monkeypatch.setattr(lightrag_api, "_config_ready", False)
    monkeypatch.setattr(sys, "argv", ["ailn-graphrag", "ingest", "--not-a-lightrag-flag"])
    lightrag_api._ready()
    assert sys.argv == ["ailn-graphrag", "ingest", "--not-a-lightrag-flag"]
    assert logging.getLogger("lightrag").level == logging.ERROR  # the TOKEN_SECRET warning stays out (LD-14)


def test_chunking_letters_exclude_v():
    assert lightrag_api.CHUNKING_STRATEGIES == ("F", "R", "P")  # LDR-0028


# --- registry checks ------------------------------------------------------------------------------


def _record(model="text-embedding-3-large", dims=3072):
    from datetime import UTC, datetime

    now = datetime.now(UTC)
    return StoreRecord("chc", "", model, dims, {}, None, "0.1.0", "1.5.8", now, now)


def _registry(**env):
    return StoreRegistry(load_settings(env=env, toml_path=NO_TOML), pool=None, chat=None, embedder=None)


def test_an_embedding_mismatch_is_refused_with_what_to_do():
    _registry()._check_embedding(_record())  # matches the defaults
    with pytest.raises(StoreMismatchError, match="built with text-embedding-3-large .3072") as err:
        _registry(AILN_EMBEDDING_DIMENSIONS="1536")._check_embedding(_record())
    assert "AILN_EMBEDDING_DIMENSIONS" in str(err.value) and "lightrag-rebuild-vdb" in str(err.value)
    with pytest.raises(StoreMismatchError):
        _registry(AILN_EMBEDDING_MODEL_ID="other-model")._check_embedding(_record())


def test_lightrag_environment_is_exported_once_per_database(monkeypatch, tmp_path):
    import os

    monkeypatch.setattr(registry, "_exported_database", None)
    first = _registry(AILN_DATABASE_URL="postgresql://a:b@h:5433/one", AILN_HOME=str(tmp_path))
    first._export_environment()
    assert os.environ["POSTGRES_DATABASE"] == "one" and os.environ["INPUT_DIR"] == str(tmp_path / "inputs")
    first._export_environment()  # the same database again is fine
    with pytest.raises(RuntimeError, match="one per process"):
        _registry(AILN_DATABASE_URL="postgresql://a:b@h:5433/two")._export_environment()


def test_the_retry_protocol_takes_what_the_adapter_passes():
    """retry_failed publishes LightRAG's manual-retry request (LD-28): pin its parts."""
    from lightrag.kg import shared_storage as ss

    params = list(inspect.signature(ss.commit_manual_retry_request).parameters)
    assert params == ["pipeline_status", "pipeline_status_lock", "ingress", "request_id", "state"]
    for name in ("get_namespace_data", "get_namespace_lock", "get_pipeline_ingress"):
        assert callable(getattr(ss, name))
    from lightrag.base import DocStatusStorage

    assert "statuses" in inspect.signature(DocStatusStorage.get_docs_by_statuses).parameters
