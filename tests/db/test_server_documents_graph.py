"""Documents and the knowledge graph through the server (M2 step 4)."""

from __future__ import annotations

import uuid
from urllib.parse import quote

import pytest

from tests.db.test_server_ingest import _finished


@pytest.fixture
def loaded(server):
    """A store with a processed document, a failed one (the gateway refuses it) and a blocked one."""
    name = f"g-{uuid.uuid4().hex[:10]}"
    assert server.post("/api/v1/stores", json={"name": name}).status_code == 201
    texts = [
        {
            "source_id": "help/disputes",
            "text": "The CHC handles every Chargeback for the Merchant.",
            "title": "Disputes",
        },
        {"source_id": "help/long", "text": "TOOLONG the Merchant.", "title": "Long one"},
        {"source_id": "help/blocked", "text": "BLOCKME the CHC and a Card Dispute.", "title": "Blocked"},
    ]
    run = _finished(
        server, server.post(f"/api/v1/stores/{name}/documents/text", json={"texts": texts}).json()["run_id"]
    )
    ids = {d["name"].split("-")[0]: d["doc_id"] for d in run["documents"]}
    return name, ids


def test_list_filter_search_sort(server, loaded):
    name, ids = loaded
    base = f"/api/v1/stores/{name}/documents"
    page = server.get(base).json()
    assert page["total"] == 3 and page["page"] == 1 and page["page_size"] == 50
    by_id = {d["doc_id"]: d for d in page["documents"]}
    assert by_id[ids["disputes"]]["title"] == "Disputes" and by_id[ids["disputes"]]["status"] == "processed"

    failed = server.get(base, params={"status": "failed"}).json()
    assert [d["doc_id"] for d in failed["documents"]] == [ids["long"]]
    both = server.get(base, params=[("status", "failed"), ("status", "processed_with_blocks")]).json()
    assert {d["doc_id"] for d in both["documents"]} == {ids["long"], ids["blocked"]}
    assert [d["doc_id"] for d in server.get(base, params={"search": "disput"}).json()["documents"]] == [ids["disputes"]]
    names = [
        d["name"] for d in server.get(base, params={"sort": "file_path", "descending": "false"}).json()["documents"]
    ]
    assert names == sorted(names)

    assert server.get(base, params={"page_size": 5}).status_code == 422
    assert server.get(base, params={"status": "lost"}).status_code == 422
    counts = server.get(f"{base}/counts").json()
    assert counts["processed"] == 2 and counts["failed"] == 1 and counts["processed_with_blocks"] == 1


def test_detail_chunks_content_and_errors(server, loaded):
    name, ids = loaded
    base = f"/api/v1/stores/{name}/documents"
    detail = server.get(f"{base}/{ids['disputes']}").json()
    assert detail["info"]["title"] == "Disputes" and {"CHC", "Chargeback"} <= set(detail["entities"])
    failed = server.get(f"{base}/{ids['long']}").json()
    assert "rejected (HTTP 400" in failed["error"]  # LightRAG's stored reason, to the client only
    blocked = server.get(f"{base}/{ids['blocked']}").json()
    assert blocked["blocks"] and blocked["blocks"][0]["kind"] == "chat"

    chunks = server.get(f"{base}/{ids['disputes']}/chunks").json()
    assert chunks[0]["order"] == 0 and "Chargeback" in chunks[0]["content"]
    assert server.get(f"{base}/{ids['disputes']}/chunks", params={"limit": 0}).status_code == 422
    content = server.get(f"{base}/{ids['disputes']}/content").json()
    assert content["doc_id"] == ids["disputes"] and "every Chargeback" in content["content"]

    missing = server.get(f"{base}/doc-missing")
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "document_not_found"
    assert server.get(f"{base}/doc-missing/content").status_code == 404


def test_delete_documents(server, loaded):
    name, ids = loaded
    base = f"/api/v1/stores/{name}/documents"
    results = server.request("DELETE", base, json={"ids": [ids["disputes"], "doc-missing"]}).json()
    assert [(r["doc_id"], r["status"]) for r in results] == [(ids["disputes"], "success"), ("doc-missing", "not_found")]
    assert server.get(base).json()["total"] == 2
    assert server.request("DELETE", base, json={"ids": []}).status_code == 422


def test_graph_reads(server, loaded):
    name, _ = loaded
    base = f"/api/v1/stores/{name}/graph"
    assert "Chargeback" in server.get(f"{base}/labels", params={"q": "charge"}).json()
    assert server.get(f"{base}/labels").json() == server.get(f"{base}/labels/popular").json()
    assert set(server.get(f"{base}/labels/popular", params={"limit": 3}).json()) <= set(
        server.get(f"{base}/labels/all").json()
    )

    whole = server.get(base, params={"label": "*"}).json()
    assert {"CHC", "Chargeback"} <= {n["id"] for n in whole["nodes"]} and whole["edges"]
    capped = server.get(base, params={"label": "*", "max_nodes": 1}).json()
    assert len(capped["nodes"]) == 1 and capped["truncated"] is True
    assert server.get(base, params={"label": "*", "depth": 0}).status_code == 422
    assert server.get(base).status_code == 422  # label is required

    chc = server.get(f"{base}/entities/CHC").json()
    assert chc["name"] == "CHC" and chc["degree"] >= 1
    assert {d["title"] for d in chc["documents"]} >= {"Disputes"}
    neighbour = chc["neighbours"][0]
    pair = server.get(f"{base}/relations", params={"src": "CHC", "tgt": neighbour})
    if pair.status_code == 404:
        pair = server.get(f"{base}/relations", params={"src": neighbour, "tgt": "CHC"})
    assert pair.status_code == 200 and pair.json()["documents"]

    nobody = server.get(f"{base}/entities/Nobody")
    assert nobody.status_code == 404 and nobody.json()["error"]["code"] == "entity_not_found"
    assert server.get(f"{base}/entities/CHC/exists").json() == {"name": "CHC", "exists": True}
    assert server.get(f"{base}/relations", params={"src": "CHC", "tgt": "Nobody"}).status_code == 404


def test_graph_edits(server, loaded):
    name, _ = loaded
    base = f"/api/v1/stores/{name}/graph"
    created = server.post(
        f"{base}/entities", json={"name": "Card/Fee", "data": {"entity_type": "Fee", "description": "A fee."}}
    )
    assert created.status_code == 201
    # Names with a slash work raw or URL-encoded.
    assert server.get(f"{base}/entities/Card/Fee").json()["description"] == "A fee."
    assert server.get(f"{base}/entities/{quote('Card/Fee', safe='')}").json()["name"] == "Card/Fee"
    assert server.get(f"{base}/entities/Card/Fee/exists").json()["exists"] is True
    again = server.post(
        f"{base}/entities", json={"name": "Card/Fee", "data": {"entity_type": "Fee", "description": "x"}}
    )
    assert again.status_code == 422 and again.json()["error"]["code"] == "graph_edit_refused"

    assert server.patch(f"{base}/entities/Card/Fee", json={"data": {"description": "A card fee."}}).status_code == 200
    assert server.get(f"{base}/entities/Card/Fee").json()["description"] == "A card fee."
    rel = server.post(
        f"{base}/relations",
        json={"source": "Card/Fee", "target": "Merchant", "data": {"description": "paid by", "keywords": "pays"}},
    )
    assert rel.status_code == 201
    assert (
        server.patch(
            f"{base}/relations", json={"source": "Card/Fee", "target": "Merchant", "data": {"weight": 3.0}}
        ).status_code
        == 200
    )
    assert server.get(f"{base}/relations", params={"src": "Card/Fee", "tgt": "Merchant"}).json()["weight"] == 3.0

    renamed = server.patch(f"{base}/entities/Card/Fee", json={"data": {"entity_name": "Card Fee"}})
    assert renamed.status_code == 200
    assert server.get(f"{base}/entities/Card Fee").json()["neighbours"] == ["Merchant"]

    merged = server.post(f"{base}/entities/merge", json={"sources": ["CHC"], "target": "Customer Help Center"})
    assert merged.status_code == 200 and server.get(f"{base}/entities/CHC").status_code == 404
    assert server.post(f"{base}/entities/merge", json={"sources": [], "target": "x"}).status_code == 422

    assert server.delete(f"{base}/relations", params={"src": "Card Fee", "tgt": "Merchant"}).status_code == 204
    assert server.delete(f"{base}/entities/Card Fee").status_code == 204
    gone = server.delete(f"{base}/entities/Card Fee")
    assert gone.status_code == 404 and gone.json()["error"]["code"] == "entity_not_found"


def test_unknown_store(server):
    for path in ("/api/v1/stores/no-such/documents", "/api/v1/stores/no-such/graph/labels"):
        response = server.get(path)
        assert response.status_code == 404 and response.json()["error"]["code"] == "store_not_found"
