"""Why a delete didn't happen, as a run records it: a refused precondition points at Repair."""

from __future__ import annotations

from types import SimpleNamespace

from ailn_graphrag.ingest.runs import _delete_error


def test_a_refused_delete_says_it_needs_repair():
    assert _delete_error(SimpleNamespace(status="fail", status_code=409)) == "delete:needs-repair"
    assert _delete_error(SimpleNamespace(status="fail", status_code=500)) == "delete:fail"
    assert _delete_error(None) == "delete:unknown"
