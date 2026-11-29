"""Documents in the console (M3 step 5), from the server's side."""

from __future__ import annotations

import re
import time
import uuid
from html import unescape
from itertools import pairwise

import pytest

HX = {"HX-Request": "true"}


@pytest.fixture
def console(lightrag_db, tmp_path):
    from tests.db.conftest import make_server

    client, _ = make_server(lightrag_db, tmp_path / "home")
    with client:
        yield client


@pytest.fixture
def loaded(console):
    """A store with a processed document (with a title and URL), a failed one, a blocked one, and
    one whose URL is a javascript: link."""
    store = f"d-{uuid.uuid4().hex[:10]}"
    console.post("/api/v1/stores", json={"name": store})
    texts = [
        {
            "source_id": "help/disputes",
            "text": "The CHC handles every Chargeback for the Merchant.",
            "title": "Disputes",
            "url": "https://example.test/disputes",
        },
        {"source_id": "help/long", "text": "TOOLONG the Merchant.", "title": "Long one"},
        {"source_id": "help/blocked", "text": "BLOCKME the CHC and a Card Dispute.", "title": "Blocked"},
        {
            "source_id": "help/sneaky",
            "text": "The Merchant files a Claim.",
            "title": "Sneaky",
            "url": "javascript:alert(1)",
        },
    ]
    run_id = console.post(f"/api/v1/stores/{store}/documents/text", json={"texts": texts, "redact": "never"}).json()[
        "run_id"
    ]
    for _ in range(400):
        report = console.get(f"/api/v1/runs/{run_id}").json()
        if report["status"] != "running":
            break
        time.sleep(0.05)
    ids = {d["name"].split("-")[0]: d["doc_id"] for d in report["documents"]}
    return store, ids


def _text(r) -> str:
    return unescape(r.text)


def _rows(html: str) -> list[str]:
    """The documents listed, in order (each row links its document twice: name and menu)."""
    return list(dict.fromkeys(re.findall(r'<a href="/stores/[^/]+/documents/(doc-[0-9a-f]+)">', html)))


def test_list_counts_filters_search_sort(console, loaded):
    store, ids = loaded
    page = console.get(f"/stores/{store}/documents")
    html, text = page.text, _text(page)
    assert (
        page.status_code == 200
        and "4 documents in" in text
        and "1 failed" in text
        and "1 processed with blocks" in text
    )
    assert re.search(r'<a class="area" href="/stores/[^"]+/documents" aria-current="page">', html)
    assert "Retry Failed Documents" in text
    assert set(_rows(html)) == set(ids.values())
    ids_in_page = re.findall(r'\sid="([^"]+)"', html)
    assert len(ids_in_page) == len(set(ids_in_page))
    levels = [int(h) for h in re.findall(r"<h([1-6])[\s>]", html.split("<main", 1)[1])]
    assert levels[0] == 1 and all(b - a <= 1 for a, b in pairwise(levels))

    failed = console.get(f"/stores/{store}/documents?status=failed").text
    assert _rows(failed) == [ids["long"]] and "Remove the filter Failed" in failed and "Clear Filters" in failed
    both = console.get(f"/stores/{store}/documents?status=failed&status=processed_with_blocks").text
    assert set(_rows(both)) == {ids["long"], ids["blocked"]} and "2 selected" in both
    found = console.get(f"/stores/{store}/documents?q=disput").text
    assert _rows(found) == [ids["disputes"]] and "“disput”" in unescape(found)
    nothing = _text(console.get(f"/stores/{store}/documents?q=zzz"))
    assert "No documents match these filters" in nothing

    by_name = console.get(f"/stores/{store}/documents?sort=name&dir=asc").text
    assert 'aria-sort="ascending"' in by_name and "sorted by name, A to Z first" in by_name
    names = [unescape(n) for n in re.findall(r'<td data-label="Name" class="wrap"><a [^>]+>([^<]+)</a>', by_name)]
    assert names  # titles shown
    assert console.get(f"/stores/{store}/documents?sort=bogus&status=bogus&per=7").status_code == 200  # ignored


def test_empty_store(console):
    store = f"d-{uuid.uuid4().hex[:10]}"
    console.post("/api/v1/stores", json={"name": store})
    text = _text(console.get(f"/stores/{store}/documents"))
    assert "No documents yet" in text and f"/stores/{store}/ingest" in text
    assert console.get("/stores/nope/documents").status_code == 404


def test_document_page(console, loaded):
    store, ids = loaded
    ok = console.get(f"/stores/{store}/documents/{ids['disputes']}")
    text = _text(ok)
    assert ok.status_code == 200 and "<h1>Disputes</h1>" in text and 'href="https://example.test/disputes"' in ok.text
    assert 'rel="noopener noreferrer"' in ok.text and "Why it failed" not in text
    assert 'aria-current="step"' not in ok.text or "Processed" in text
    assert "Chunks" in text and "Entities" in text and "Merchant" in text  # entities it produced

    failed = _text(console.get(f"/stores/{store}/documents/{ids['long']}"))
    assert (
        "Why it failed" in failed
        and "rejected (HTTP 400" in failed
        and "usually because a prompt was too long" in failed
    )
    assert 'class="failed"' in console.get(f"/stores/{store}/documents/{ids['long']}").text  # timeline

    blocked = _text(console.get(f"/stores/{store}/documents/{ids['blocked']}"))
    assert "The gateway blocked 1 call" in blocked and "Retry Redacted" in blocked

    sneaky = console.get(f"/stores/{store}/documents/{ids['sneaky']}").text
    assert 'href="javascript:' not in sneaky and "not a web address, so not linked" in unescape(sneaky)

    missing = console.get(f"/stores/{store}/documents/doc-nope")
    assert missing.status_code == 404 and "We couldn't find that document." in _text(missing)


def test_chunks_and_text_load_on_demand(console, loaded):
    store, ids = loaded
    chunks = _text(console.get(f"/stores/{store}/documents/{ids['disputes']}/chunks", headers=HX))
    assert "Chunk 1" in chunks and "every Chargeback" in chunks and "Show More Chunks" not in chunks
    past = console.get(f"/stores/{store}/documents/{ids['disputes']}/chunks?offset=50", headers=HX)
    assert past.status_code == 200 and "Chunk" not in past.text
    full = _text(console.get(f"/stores/{store}/documents/{ids['disputes']}/text", headers=HX))
    assert "every Chargeback" in full and 'role="region"' in full
    assert console.get(f"/stores/{store}/documents/doc-nope/chunks", headers=HX).status_code == 404


def test_delete_dialog_and_delete(console, loaded):
    store, ids = loaded
    back = f"/stores/{store}/documents?status=processed&page=1"
    dialog = _text(
        console.post(
            f"/stores/{store}/documents/actions/delete-dialog",
            data={"ids": [ids["disputes"], ids["sneaky"]], "back": back},
            headers=HX,
        )
    )
    assert "Delete 2 documents?" in dialog and "disputes-" in dialog and "sneaky-" in dialog  # names listed
    assert f'value="{back}"' in unescape(dialog).replace("&amp;", "&")
    done = console.post(
        f"/stores/{store}/documents/actions/delete", data={"ids": [ids["sneaky"]], "back": back}, headers=HX
    )
    assert done.status_code == 204 and done.headers["hx-redirect"] == back
    assert "1 document deleted." in _text(console.get(done.headers["hx-redirect"]))
    assert console.get(f"/stores/{store}/documents/{ids['sneaky']}").status_code == 404
    # A foreign "back" never leaves the list.
    elsewhere = console.post(
        f"/stores/{store}/documents/actions/delete",
        data={"ids": [ids["disputes"]], "back": "https://evil.test/"},
        headers=HX,
    )
    assert elsewhere.headers["hx-redirect"] == f"/stores/{store}/documents"
    assert console.post(f"/stores/{store}/documents/actions/delete", data={}, headers=HX).status_code == 422


def test_delete_refused_while_a_run_goes(console, loaded):
    store, ids = loaded

    async def mark():
        await console.app.state.rag.registry.pool.execute(
            "INSERT INTO ailn.ingest_run (run_id, store, source, started_by) VALUES ($1, $2, 'x', 'python')",
            f"ingest_{uuid.uuid4().hex}",
            store,
        )

    console.portal.call(mark)
    try:
        refused = console.post(f"/stores/{store}/documents/actions/delete", data={"ids": [ids["disputes"]]}, headers=HX)
        assert refused.status_code == 200 and refused.headers["hx-retarget"] == "#dialog-delete-docs"
        assert "has a run going" in _text(refused)
        assert console.get(f"/stores/{store}/documents/{ids['disputes']}").status_code == 200
    finally:

        async def done():
            await console.app.state.rag.registry.pool.execute(
                "UPDATE ailn.ingest_run SET status = 'succeeded', finished_at = now() WHERE store = $1", store
            )

        console.portal.call(done)


def test_retries_start_runs(console, loaded):
    store, ids = loaded
    redacted = console.post(
        f"/stores/{store}/documents/actions/retry-redacted", data={"ids": [ids["blocked"]]}, headers=HX
    )
    assert redacted.status_code == 204 and "/runs/" in redacted.headers["hx-redirect"]
    for _ in range(400):
        if (
            console.get(f"/api/v1/runs/{redacted.headers['hx-redirect'].rsplit('/', 1)[1]}").json()["status"]
            != "running"
        ):
            break
        time.sleep(0.05)
    everything = console.post(f"/stores/{store}/documents/actions/retry-failed", headers=HX)
    assert everything.status_code == 204 and "/runs/" in everything.headers["hx-redirect"]


def test_helpers():
    from ailn_graphrag.console.documents import meaning, safe_url

    assert safe_url("https://a.test/x") == "https://a.test/x" and safe_url("javascript:alert(1)") is None
    assert safe_url("//evil.test") is None and safe_url("") is None
    assert meaning("chunk 3: rejected (HTTP 400, BadRequestError: context_length_exceeded)")[0].startswith(
        "The gateway refused"
    )
    assert meaning("something else") is None
    refused = "Refusing to purge document doc-1: recovery anchor row(s) missing or unusable (full_entities)"
    assert "Check Sources, then Repair" in meaning(refused)[1]
    assert "Check Sources, then Repair" in meaning("delete:needs-repair")[1]
