"""Query through the server (M2 step 5): Postgres, real LightRAG, fake models."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest

from tests.db.test_server_ingest import _finished


@pytest.fixture
def store(server):
    name = f"q-{uuid.uuid4().hex[:10]}"
    assert server.post("/api/v1/stores", json={"name": name}).status_code == 201
    texts = [
        {
            "source_id": "help/disputes",
            "text": "The CHC handles every Chargeback for the Merchant.",
            "title": "Disputes",
            "url": "https://help/d",
        },
        {
            "source_id": "help/cards",
            "text": "A Card Dispute starts with the Merchant and the Chargeback.",
            "title": "Cards",
        },
    ]
    _finished(server, server.post(f"/api/v1/stores/{name}/documents/text", json={"texts": texts}).json()["run_id"])
    return name


Q = "how does the help center handle a chargeback?"


def _sse(response) -> list[tuple[str, dict]]:
    events, name = [], None
    for line in response.iter_lines():
        if line.startswith("event: "):
            name = line[7:]
        elif line.startswith("data: "):
            events.append((name, json.loads(line[6:])))
    return events


def test_retrieve(server, store):
    r = server.post(f"/api/v1/stores/{store}/query/retrieve", json={"query": Q, "mode": "mix", "top_k": 10}).json()
    assert r["status"] == "success" and r["mode"] == "mix" and r["blocked"] == 0
    assert r["keywords"] == {"high_level": ["card disputes"], "low_level": ["chargeback"]}
    assert r["graph"]["nodes"] and r["chunks"] and r["processing"]
    refs = {ref["document"]["title"]: ref["document"]["url"] for ref in r["references"]}
    assert refs.get("Disputes") == "https://help/d"


def test_answer_and_prompt(server, store):
    a = server.post(f"/api/v1/stores/{store}/query/answer", json={"query": Q}).json()
    assert a["text"] == "An answer from the fake model." and a["from_model"] and a["retrieval"]["references"]
    context = server.post(f"/api/v1/stores/{store}/query/prompt", json={"query": Q, "context_only": True}).json()
    whole = server.post(f"/api/v1/stores/{store}/query/prompt", json={"query": Q}).json()
    assert "Chargeback" in context["text"] and whole["text"] != context["text"]


def test_the_streamed_answer(server, store):
    with server.stream("POST", f"/api/v1/stores/{store}/query/answer/stream", json={"query": Q}) as response:
        assert response.status_code == 200 and response.headers["content-type"].startswith("text/event-stream")
        events = _sse(response)
    kinds = [k for k, _ in events]
    assert kinds[0] == "progress" and kinds[-1] == "done"
    assert kinds.index("evidence") < kinds.index("delta")
    evidence = next(d for k, d in events if k == "evidence")
    assert evidence["keywords"]["low_level"] == ["chargeback"] and evidence["references"]
    assert "".join(d["text"] for k, d in events if k == "delta") == "An answer from the fake model."
    assert {d["stage"] for k, d in events if k == "progress"} >= {"extracting_keywords"}
    done = events[-1][1]
    assert done["blocked"] == 0 and done["total_sec"] >= 0


def test_a_refused_streamed_question_is_a_422_not_a_stream(server, store):
    response = server.post(f"/api/v1/stores/{store}/query/answer/stream", json={"query": "hi"})
    assert response.status_code == 422 and response.json()["error"]["code"] == "query_rejected"


def test_closing_the_stream_cancels_the_query(server, store):
    with server.stream("POST", f"/api/v1/stores/{store}/query/answer/stream", json={"query": Q}) as response:
        first = next(response.iter_lines())
        assert first.startswith("event: ")

    async def leftover():
        await asyncio.sleep(0.2)
        return [t for t in asyncio.all_tasks() if t.get_name() == "ailn query stream" and not t.done()]

    assert server.portal.call(leftover) == []


def test_retrieve_many(server, store):
    queries = [
        "how does the CHC handle a Chargeback?",
        "what does the Merchant do?",
        "how does the CHC handle a Chargeback?",
    ]
    results = server.post(
        f"/api/v1/stores/{store}/query/retrieve_many", json={"queries": queries, "mode": "mix"}
    ).json()
    assert [r["query"] for r in results] == queries and all(r["status"] == "success" for r in results)
    assert server.post(f"/api/v1/stores/{store}/query/retrieve_many", json={"queries": []}).status_code == 422


def test_bad_bodies(server, store):
    base = f"/api/v1/stores/{store}/query"
    unknown = server.post(f"{base}/retrieve", json={"query": Q, "temperature": 0})
    assert unknown.status_code == 422 and "temperature" in unknown.json()["error"]["message"]
    assert server.post(f"{base}/retrieve", json={"query": Q, "mode": "deep"}).status_code == 422
    assert server.post(f"{base}/retrieve", json={"query": ""}).status_code == 422
    short = server.post(f"{base}/answer", json={"query": "hi"})
    assert short.status_code == 422 and short.json()["error"]["code"] == "query_rejected"
    missing = server.post("/api/v1/stores/no-such/query/retrieve", json={"query": Q})
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "store_not_found"


def test_query_text_never_reaches_the_spans(server, store, spans):
    server.post(f"/api/v1/stores/{store}/query/retrieve", json={"query": "a secret question about chargebacks"})
    for s in spans.get_finished_spans():
        assert "secret" not in json.dumps({k: str(v) for k, v in (s.attributes or {}).items()})
    route = next(s for s in spans.get_finished_spans() if s.name == "http.request")
    assert route.attributes["ailn.route"] == "/api/v1/stores/{store}/query/retrieve"
