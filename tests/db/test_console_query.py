"""Query in the console (M3 step 6), from the server's side."""

from __future__ import annotations

import re
import time
import uuid
from html import unescape
from itertools import pairwise

import pytest

HX = {"HX-Request": "true"}
Q = "How does the CHC handle a Chargeback for the Merchant?"


@pytest.fixture
def console(lightrag_db, tmp_path):
    from tests.db.conftest import make_server

    client, _ = make_server(lightrag_db, tmp_path / "home")
    with client:
        yield client


@pytest.fixture
def store(console):
    name = f"q-{uuid.uuid4().hex[:10]}"
    console.post("/api/v1/stores", json={"name": name})
    texts = [
        {
            "source_id": "help/disputes",
            "text": "The CHC handles every Chargeback for the Merchant.",
            "title": "Disputes",
            "url": "https://example.test/disputes",
        },
        {"source_id": "help/fees", "text": "A Card Fee is paid by the Merchant.", "title": "Fees"},
    ]
    run_id = console.post(f"/api/v1/stores/{name}/documents/text", json={"texts": texts, "redact": "never"}).json()[
        "run_id"
    ]
    while console.get(f"/api/v1/runs/{run_id}").json()["status"] == "running":
        time.sleep(0.05)
    return name


def _events(body: str) -> list[tuple[str, str]]:
    out = []
    for block in body.split("\n\n"):
        name = re.search(r"^event: (\w+)$", block, re.MULTILINE)
        if name:
            data = "\n".join(line[6:] for line in block.splitlines() if line.startswith("data: ") or line == "data:")
            out.append((name.group(1), data))
    return out


def test_page(console, store):
    page = console.get(f"/stores/{store}/query")
    html = page.text
    assert page.status_code == 200 and re.search(
        r'<a class="area" href="/stores/[^"]+/query" aria-current="page">', html
    )
    assert 'value="mix" checked' in html and 'value="answer" checked' in html and "query.js?v=" in html
    assert "LightRAG's default, 40" in unescape(html) and "has no documents yet" not in html
    ids = re.findall(r'\sid="([^"]+)"', html)
    assert len(ids) == len(set(ids))
    levels = [int(h) for h in re.findall(r"<h([1-6])[\s>]", html.split("<main", 1)[1])]
    assert levels[0] == 1 and all(b - a <= 1 for a, b in pairwise(levels))


def test_empty_store_says_so(console):
    name = f"q-{uuid.uuid4().hex[:10]}"
    console.post("/api/v1/stores", json={"name": name})
    assert "has no documents yet" in unescape(console.get(f"/stores/{name}/query").text)


def test_answer_stream(console, store):
    with console.stream(
        "POST", f"/stores/{store}/query/stream", data={"question": Q, "mode": "mix", "output": "answer"}, headers=HX
    ) as s:
        assert s.headers["content-type"].startswith("text/event-stream")
        body = "".join(s.iter_text())
    events = _events(body)
    names = [n for n, _ in events]
    assert names[0] == "stage" and "evidence" in names and "answer" in names and names[-1] == "done"
    stages = [d for n, d in events if n == "stage"]
    assert "Extracting keywords" in stages and "Writing the answer" in stages
    evidence = unescape(next(d for n, d in events if n == "evidence"))
    assert "How the answer was found" in evidence and "Keywords" in evidence and "Retrieval numbers" in evidence
    done = unescape(events[-1][1])
    assert "References" in done and "Disputes" in done and 'href="https://example.test/disputes"' in done
    assert "Written by a language model" in done


def test_markdown_is_safe():
    from ailn_graphrag.console.query import markdown

    html = markdown("**Yes**\n\n<script>alert(1)</script>\n\n[x](javascript:alert(1)) [y](https://ok.test)")
    assert "<strong>Yes</strong>" in html and "<script>" not in html and "&lt;script&gt;" in html
    assert 'href="javascript:' not in html and 'href="https://ok.test"' in html


def test_validation_and_prefixes(console, store):
    from ailn_graphrag.console.query import parse

    empty = console.post(f"/stores/{store}/query/stream", data={"question": "  "}, headers=HX)
    assert empty.headers.get("x-query-invalid") == "1" and "Enter a question." in unescape(empty.text)
    bad = console.post(
        f"/stores/{store}/query/run",
        data={"question": Q, "output": "retrieval", "top_k": "0", "chunk_top_k": "x"},
        headers=HX,
    )
    text = unescape(bad.text)
    assert (
        bad.headers.get("x-query-invalid") == "1"
        and "Fix 2 problems" in text
        and "from 1 to 200" in text
        and "whole number" in text
    )
    asked, errors = parse(
        {
            "question": "/local what is a fee",
            "mode": "mix",
            "hl_keywords": "a, b,",
            "use_history": "on",
            "history": '[{"role": "user", "content": "hi"}, {"role": "system", "content": "no"}]',
        }
    )
    assert not errors and asked["mode"] == "local" and asked["question"] == "what is a fee"
    assert asked["params"]["hl_keywords"] == ["a", "b"] and asked["params"]["conversation_history"] == [
        {"role": "user", "content": "hi"}
    ]
    assert parse({"question": "x", "bypass": "on"})[0]["mode"] == "bypass"


def test_other_outputs(console, store):
    retrieval = unescape(
        console.post(f"/stores/{store}/query/run", data={"question": Q, "output": "retrieval"}, headers=HX).text
    )
    assert "How the answer was found" in retrieval and "Chunks used" in retrieval and "every Chargeback" in retrieval
    assert retrieval.count('<details class="fold group" open>') == 2  # keywords and graph open for retrieval
    context = unescape(
        console.post(f"/stores/{store}/query/run", data={"question": Q, "output": "context"}, headers=HX).text
    )
    assert "The context LightRAG assembled" in context and "No model was asked" in context
    prompt = unescape(
        console.post(f"/stores/{store}/query/run", data={"question": Q, "output": "prompt"}, headers=HX).text
    )
    assert "The prompt LightRAG would send" in prompt
    bypass = unescape(
        console.post(
            f"/stores/{store}/query/run", data={"question": Q, "output": "retrieval", "bypass": "on"}, headers=HX
        ).text
    )
    assert "bypass skips retrieval" in bypass


def test_gateway_outage_is_a_notice(console, store, monkeypatch):
    from ailn_graphrag.llm import FakeModelClient, ModelError

    async def down(self, request):
        raise ModelError("unavailable")

    monkeypatch.setattr(FakeModelClient, "complete", down)
    response = console.post(f"/stores/{store}/query/stream", data={"question": Q}, headers=HX)
    text = unescape(response.text)
    assert "event: problem" in text and "We couldn't reach the model gateway." in text and 'role="alert"' in text
