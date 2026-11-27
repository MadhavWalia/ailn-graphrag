"""Ingest and runs through the server (M2 step 3): Postgres, real LightRAG, fake models."""

from __future__ import annotations

import json
import uuid

import pytest

from tests.db.test_lightrag_import import build_store


def _store(server) -> str:
    name = f"i-{uuid.uuid4().hex[:10]}"
    assert server.post("/api/v1/stores", json={"name": name}).status_code == 201
    return name


def _events(server, run_id: str) -> list[tuple[str, dict]]:
    """Read the run's SSE stream to its end."""
    events, name = [], None
    with server.stream("GET", f"/api/v1/runs/{run_id}/events") as response:
        assert response.status_code == 200 and response.headers["content-type"].startswith("text/event-stream")
        for line in response.iter_lines():
            if line.startswith("event: "):
                name = line[len("event: ") :]
            elif line.startswith("data: "):
                events.append((name, json.loads(line[len("data: ") :])))
    return events


def _finished(server, run_id: str) -> dict:
    events = _events(server, run_id)
    assert events[-1][0] == "done"
    return server.get(f"/api/v1/runs/{run_id}").json()


def test_upload_streams_files_ingests_them_and_removes_the_upload(server):
    name = _store(server)
    files = [
        (
            "files",
            ("disputes.md", b"# Disputes\n\nThe CHC handles every Chargeback for the Merchant.\n", "text/markdown"),
        ),
        ("files", ("tool.exe", b"MZ", "application/octet-stream")),
    ]
    accepted = server.post(f"/api/v1/stores/{name}/documents/upload", files=files)
    assert accepted.status_code == 202
    body = accepted.json()
    assert body["run"] == f"/api/v1/runs/{body['run_id']}" and body["events"].endswith("/events")

    report = _finished(server, body["run_id"])
    outcomes = {d["name"].split("-")[0]: (d["outcome"], d["status"]) for d in report["documents"]}
    assert outcomes == {"disputes": ("new", "processed"), "tool": ("unsupported", "skipped")}
    assert report["started_by"] == "api" and report["status"] == "succeeded"
    uploads = server.app.state.settings.home / "uploads"
    server.portal.call(_settle, server)  # let the cleanup task finish
    assert not uploads.exists() or list(uploads.iterdir()) == []

    again = server.post(f"/api/v1/stores/{name}/documents/upload", files=files[:1])
    assert [d["outcome"] for d in _finished(server, again.json()["run_id"])["documents"]] == ["unchanged"]


async def _settle(server) -> None:
    import asyncio

    await asyncio.gather(*server.app.state.cleanups, return_exceptions=True)


def test_text_ingest_and_its_events(server):
    name = _store(server)
    accepted = server.post(
        f"/api/v1/stores/{name}/documents/text",
        json={"texts": [{"source_id": "a-1", "text": "The CHC handles a Chargeback.", "title": "A"}], "chunking": "R"},
    )
    assert accepted.status_code == 202
    events = _events(server, accepted.json()["run_id"])
    kinds = [e for e, _ in events]
    assert kinds[0] == "status" and kinds[-1] == "done"
    done = events[-1][1]
    assert done["status"] == "succeeded" and done["statuses"] == {"processed": 1} and done["outcomes"] == {"new": 1}
    assert done["kind"] == "ingest" and done["store"] == name
    bad = server.post(f"/api/v1/stores/{name}/documents/text", json={"texts": []})
    assert bad.status_code == 422
    assert (
        server.post(
            f"/api/v1/stores/{name}/documents/text", json={"texts": [{"source_id": "x", "text": "y"}], "chunking": "V"}
        ).status_code
        == 422
    )


def test_loader_ingest_and_its_plan(server, tmp_path):
    name = _store(server)
    root = tmp_path / "docs"
    root.mkdir()
    (root / "a.md").write_text("The CHC and a Chargeback.\n")
    body = {"loader": "files", "options": {"path": str(root)}}
    plan = server.post(f"/api/v1/stores/{name}/ingest/plan", json=body).json()
    assert plan["counts"] == {"new": 1} and plan["to_index"] == 1
    run = _finished(server, server.post(f"/api/v1/stores/{name}/ingest", json=body).json()["run_id"])
    assert [d["status"] for d in run["documents"]] == ["processed"] and run["source"] == "loader files"
    missing = server.post(f"/api/v1/stores/{name}/ingest", json={"loader": "nope", "options": {}})
    assert missing.status_code == 404 and "installed" in missing.json()["error"]["message"]


def test_import_through_the_api(server, tmp_path):
    folder = build_store(tmp_path / "rag", docs=2)
    name = _store(server)
    plan = server.post(f"/api/v1/stores/{name}/import/plan", json={"folder": str(folder)}).json()
    assert plan["documents"] == 2 and plan["vectors"] == "reuse"
    accepted = server.post(f"/api/v1/stores/{name}/import", json={"folder": str(folder)})
    assert accepted.status_code == 202
    events = _events(server, accepted.json()["run_id"])
    assert events[-1][1]["status"] == "succeeded" and events[-1][1]["kind"] == "import"
    assert events[-1][1]["progress"]["phase"] == "verify"
    again = server.post(f"/api/v1/stores/{name}/import", json={"folder": str(folder)})
    assert again.status_code == 409 and again.json()["error"]["code"] == "import_refused"
    (tmp_path / "empty").mkdir()
    nowhere = server.post(f"/api/v1/stores/{name}/import/plan", json={"folder": str(tmp_path / "empty")})
    assert nowhere.status_code == 422 and nowhere.json()["error"]["code"] == "not_a_lightrag_store"


def test_retries(server):
    name = _store(server)
    first = server.post(
        f"/api/v1/stores/{name}/documents/text",
        json={
            "texts": [{"source_id": "long", "text": "TOOLONG the CHC."}, {"source_id": "b", "text": "BLOCKME the CHC."}]
        },
    ).json()
    report = _finished(server, first["run_id"])
    failed = next(d for d in report["documents"] if d["status"] == "failed")
    blocked = next(d for d in report["documents"] if d["blocks"])
    assert failed["error_class"] == "model:rejected:400"

    retried = _finished(server, server.post(f"/api/v1/stores/{name}/documents/retry", json={}).json()["run_id"])
    assert retried["source"] == "retry failed" and [d["doc_id"] for d in retried["documents"]] == [failed["doc_id"]]
    redacted = server.post(
        f"/api/v1/stores/{name}/documents/retry", json={"redacted": True, "doc_ids": [blocked["doc_id"]]}
    )
    assert _finished(server, redacted.json()["run_id"])["documents"][0]["redacted"] is True

    assert server.post(f"/api/v1/stores/{name}/documents/retry", json={"redacted": True}).status_code == 422
    assert server.post(f"/api/v1/stores/{name}/documents/retry", json={"doc_ids": ["x"]}).status_code == 422
    unknown = server.post(f"/api/v1/stores/{name}/documents/retry", json={"redacted": True, "doc_ids": ["doc-nope"]})
    assert unknown.status_code == 404


def test_runs_list_detail_and_cancel(server):
    name = _store(server)
    done = _finished(
        server,
        server.post(
            f"/api/v1/stores/{name}/documents/text", json={"texts": [{"source_id": "a", "text": "The CHC."}]}
        ).json()["run_id"],
    )
    runs = server.get(f"/api/v1/stores/{name}/runs").json()
    assert [r["run_id"] for r in runs] == [done["run_id"]] and runs[0]["statuses"] == {"processed": 1}
    assert "documents" not in runs[0]  # the list is light
    assert server.get("/api/v1/runs/ingest_nope").status_code == 404
    assert server.post(f"/api/v1/runs/{done['run_id']}/cancel").json()["result"] == "not_running"

    # A run waiting for its store is cancelled at once.
    async def hold():
        opened = await server.app.state.rag.registry.open(name)
        await opened.write_lock.acquire()
        return opened

    opened = server.portal.call(hold)
    try:
        waiting = server.post(
            f"/api/v1/stores/{name}/documents/text", json={"texts": [{"source_id": "w", "text": "The CHC."}]}
        )
        run_id = waiting.json()["run_id"]
        assert server.post(f"/api/v1/runs/{run_id}/cancel").json()["result"] == "cancelled"
    finally:
        server.portal.call(_release, opened)
    assert _events(server, run_id)[-1][1]["status"] == "cancelled"


async def _release(opened) -> None:
    opened.write_lock.release()


def test_pipeline_and_file_types(server):
    name = _store(server)
    pipeline = server.get(f"/api/v1/stores/{name}/pipeline").json()
    assert pipeline["busy"] is False and pipeline["write_locked"] is False
    assert {".md", ".pdf", ".txt"} <= set(server.get("/api/v1/file-types").json()["suffixes"])


async def test_cancel_request_reaches_lightrags_pipeline_only_when_it_is_busy(registry):
    from ailn_graphrag.engine import lightrag_api

    name = f"c-{uuid.uuid4().hex[:8]}"
    await registry.create(name)
    opened = await registry.open(name)
    assert await lightrag_api.request_cancel(opened.rag) is False  # nothing running

    from lightrag.kg.shared_storage import get_namespace_data

    status = await get_namespace_data("pipeline_status", workspace=opened.rag.workspace)
    status["busy"] = True
    try:
        assert await lightrag_api.request_cancel(opened.rag) is True
        assert status["cancellation_requested"] is True
    finally:
        status.update({"busy": False, "cancellation_requested": False})


@pytest.mark.parametrize("path", ["/api/v1/stores/no-such/documents/text", "/api/v1/stores/no-such/ingest"])
def test_unknown_store(server, path):
    response = server.post(path, json={"texts": [{"source_id": "a", "text": "b"}], "loader": "files", "options": {}})
    assert response.status_code == 404 and response.json()["error"]["code"] == "store_not_found"
