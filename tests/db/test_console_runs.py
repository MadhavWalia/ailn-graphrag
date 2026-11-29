"""Runs in the console (M3 step 4), from the server's side: views, pages, detail, cancel, retries."""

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


def _store(console) -> str:
    name = f"r-{uuid.uuid4().hex[:10]}"
    assert console.post("/api/v1/stores", json={"name": name}).status_code == 201
    return name


def _ingest(console, store, texts) -> str:
    run_id = console.post(
        f"/api/v1/stores/{store}/documents/text",
        json={"texts": [{"source_id": s, "text": t} for s, t in texts], "redact": "never"},
    ).json()["run_id"]
    for _ in range(400):
        if console.get(f"/api/v1/runs/{run_id}").json()["status"] != "running":
            return run_id
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def _text(r) -> str:
    return unescape(r.text)


def test_views_pages_and_counts(console):
    store = _store(console)
    ok = _ingest(console, store, [("a", "The CHC handles a Chargeback."), ("b", "The Merchant pays a Fee.")])
    bad = _ingest(console, store, [("long", "TOOLONG the CHC.")])
    blocked = _ingest(console, store, [("blk", "BLOCKME the CHC and a Card Dispute.")])

    page = console.get(f"/stores/{store}/runs")
    html, text = page.text, _text(page)
    assert page.status_code == 200 and re.search(
        r'<a class="area" href="/stores/[^"]+/runs" aria-current="page">', html
    )
    assert html.index(blocked) < html.index(bad) < html.index(ok)  # newest first
    assert "2 processed" in text and "1 failed" in text and "Runs 1–3 of 3" in text
    ids = re.findall(r'\sid="([^"]+)"', html)
    assert len(ids) == len(set(ids))
    levels = [int(h) for h in re.findall(r"<h([1-6])[\s>]", html.split("<main", 1)[1])]
    assert levels[0] == 1 and all(b - a <= 1 for a, b in pairwise(levels))

    failed = _text(console.get(f"/stores/{store}/runs?view=failed"))
    assert bad in failed and ok not in failed and "Runs 1–1 of 1" in failed
    finished = console.get(f"/stores/{store}/runs?view=finished").text
    assert ok in finished and bad not in finished
    assert 'aria-current="page">Finished' in finished
    running = _text(console.get(f"/stores/{store}/runs?view=running"))
    assert "No running runs" in running and "every 5s" not in running

    paged = _text(console.get(f"/stores/{store}/runs?per=10&page=9"))  # past the end: the last page
    assert (
        "Runs 1–3 of 3" in paged
        and ">Runs per page</span>" in paged
        and ">of 1</span>" in paged
        and "<select" not in paged
    )
    assert 'aria-disabled="true"' in console.get(f"/stores/{store}/runs").text  # ends disabled
    assert console.get(f"/stores/{store}/runs?view=bogus").status_code == 200  # unknown view: all


def test_empty_runs_and_missing_store(console):
    store = _store(console)
    text = _text(console.get(f"/stores/{store}/runs"))
    assert "No runs yet" in text and f"/stores/{store}/ingest" in text
    assert console.get("/stores/nope/runs").status_code == 404


def test_api_runs_offset(console):
    store = _store(console)
    first = _ingest(console, store, [("a", "The CHC.")])
    second = _ingest(console, store, [("b", "The Merchant.")])
    page1 = console.get(f"/api/v1/stores/{store}/runs", params={"limit": 1}).json()
    page2 = console.get(f"/api/v1/stores/{store}/runs", params={"limit": 1, "offset": 1}).json()
    assert [r["run_id"] for r in page1] == [second] and [r["run_id"] for r in page2] == [first]


def test_run_detail_documents_filter_and_retries(console):
    store = _store(console)
    run_id = _ingest(
        console,
        store,
        [("a", "The CHC handles a Chargeback."), ("long", "TOOLONG the CHC."), ("blk", "BLOCKME the CHC.")],
    )
    page = _text(console.get(f"/stores/{store}/runs/{run_id}"))
    assert "Documents 3" in page.replace("\n", " ").replace("  ", " ") or 'class="count">3<' in page
    assert "Retry Failed Documents" in page and "Retry Blocked Documents Redacted" in page
    assert "processed with blocks" in page and "model:rejected:400" in page
    assert "every failed and unfinished document" in page

    only_failed = _text(console.get(f"/stores/{store}/runs/{run_id}?status=failed"))
    assert "Documents 1–1 of 1" in only_failed and "long" in only_failed
    assert 'value="failed" checked' in console.get(f"/stores/{store}/runs/{run_id}?status=failed").text

    redacted = console.post(f"/stores/{store}/runs/{run_id}/retry-redacted", headers=HX)
    assert redacted.status_code == 204
    new_run = redacted.headers["hx-redirect"].rsplit("/", 1)[1]
    assert new_run != run_id
    for _ in range(400):
        report = console.get(f"/api/v1/runs/{new_run}").json()
        if report["status"] != "running":
            break
        time.sleep(0.05)
    assert [d["redacted"] for d in report["documents"]] == [True]

    retried = console.post(f"/stores/{store}/runs/{run_id}/retry-failed", headers=HX)
    assert retried.status_code == 204 and retried.headers["hx-redirect"] != f"/stores/{store}/runs/{run_id}"


def test_cancel_dialog_and_finished_runs(console):
    store = _store(console)
    run_id = _ingest(console, store, [("a", "The CHC.")])
    dialog = _text(console.get(f"/stores/{store}/runs/{run_id}/dialog/cancel", headers=HX))
    assert "Cancel this run?" in dialog and "Keep Running" in dialog and "data-auto-open" in dialog
    done = console.post(f"/stores/{store}/runs/{run_id}/cancel", headers=HX)
    assert done.status_code == 204
    assert "The run had already ended." in _text(console.get(done.headers["hx-redirect"]))
    assert "Cancel Run" not in _text(console.get(f"/stores/{store}/runs/{run_id}"))  # nothing to cancel
    assert console.post(f"/stores/{store}/runs/run_nope/cancel", headers=HX).status_code == 404


def test_cancel_a_waiting_run(console):
    store = _store(console)

    async def hold():
        opened = await console.app.state.rag.registry.open(store)
        await opened.write_lock.acquire()
        return opened

    opened = console.portal.call(hold)
    try:
        run_id = console.post(
            f"/api/v1/stores/{store}/documents/text", json={"texts": [{"source_id": "w", "text": "The CHC."}]}
        ).json()["run_id"]
        page = _text(console.get(f"/stores/{store}/runs/{run_id}"))
        assert "Cancel Run" in page and "sse-connect" in page and 'id="run-log"' in page
        cancelled = console.post(f"/stores/{store}/runs/{run_id}/cancel", headers=HX)
        assert "Cancel requested." in _text(console.get(cancelled.headers["hx-redirect"]))
    finally:

        async def release():
            opened.write_lock.release()

        console.portal.call(release)


def test_new_log_lines():
    from ailn_graphrag.console.runs import _new_lines

    assert _new_lines(["a", "b"], []) == ["a", "b"]
    assert _new_lines(["a", "b", "c"], ["a", "b"]) == ["c"]
    assert _new_lines(["b", "c", "d"], ["a", "b"]) == ["c", "d"]  # trimmed at the front
    assert _new_lines(["x", "y"], ["a", "b"]) == ["x", "y"]  # the last line sent is gone
    assert _new_lines(["a", "b"], ["a", "b"]) == []


def test_live_stream_of_an_ingest_ends_with_its_documents(console):
    store = _store(console)
    run_id = console.post(
        f"/api/v1/stores/{store}/documents/text",
        json={"texts": [{"source_id": "a", "text": "The CHC handles a Chargeback."}], "redact": "never"},
    ).json()["run_id"]
    with console.stream("GET", f"/stores/{store}/runs/{run_id}/live") as live:
        body = "".join(live.iter_text())
    events = re.findall(r"^event: (\w+)$", body, re.MULTILINE)
    assert events[-1] == "done"
    done = unescape(body.rsplit("event: done", 1)[1])
    assert 'id="documents"' in done and "document done." in done


def test_delete_failed_runs(console):
    store = _store(console)
    ok = _ingest(console, store, [("a", "The CHC handles a Chargeback.")])
    bad1 = _ingest(console, store, [("long1", "TOOLONG the CHC.")])
    bad2 = _ingest(console, store, [("long2", "TOOLONG the Merchant.")])
    bad3 = _ingest(console, store, [("long3", "TOOLONG a Fee.")])
    # The Failed tab offers the bulk delete with its count; other tabs don't.
    failed = _text(console.get(f"/stores/{store}/runs?view=failed"))
    assert "Delete 3 Failed Runs" in failed and 'id="delete-failed"' in failed
    assert "Delete 3 Failed Runs" not in _text(console.get(f"/stores/{store}/runs"))
    # A failed run's page offers Delete This Run; a succeeded one's doesn't.
    assert "Delete This Run" in _text(console.get(f"/stores/{store}/runs/{bad1}"))
    assert "Delete This Run" not in _text(console.get(f"/stores/{store}/runs/{ok}"))
    # One from the console: gone, back to Failed; a succeeded run is refused.
    r = console.post(f"/stores/{store}/runs/{bad1}/delete", headers=HX)
    assert r.status_code == 204 and r.headers["HX-Redirect"] == f"/stores/{store}/runs?view=failed"
    assert console.get(f"/stores/{store}/runs/{bad1}").status_code == 404
    kept = console.post(f"/stores/{store}/runs/{ok}/delete", headers=HX)
    assert kept.headers["HX-Redirect"] == f"/stores/{store}/runs/{ok}"
    assert console.get(f"/stores/{store}/runs/{ok}").status_code == 200
    # The bulk delete keeps to the dates shown: none started next century.
    none = console.post(f"/stores/{store}/runs/delete-failed", data={"from": "2199-01-01"}, headers=HX)
    assert none.status_code == 204 and "from=2199-01-01" in none.headers["HX-Redirect"]
    assert bad2 in console.get(f"/stores/{store}/runs?view=failed").text
    # A count that no longer matches what the dialog showed deletes nothing.
    stale = console.post(f"/stores/{store}/runs/delete-failed", data={"expected": "5"}, headers=HX)
    assert stale.status_code == 204 and bad2 in console.get(f"/stores/{store}/runs?view=failed").text
    # The API: one run (404 elsewhere, 409 not failed), then the rest.
    assert console.delete(f"/api/v1/stores/{store}/runs/{ok}").status_code == 409
    assert console.delete(f"/api/v1/stores/{store}/runs/nope").status_code == 404
    assert console.delete(f"/api/v1/stores/{store}/runs/{bad2}").status_code == 204
    assert console.post(f"/api/v1/stores/{store}/runs/delete-failed", json={"expected": 3}).status_code == 409
    assert console.post(f"/api/v1/stores/{store}/runs/delete-failed", json={"expected": 1}).json() == {"deleted": 1}
    assert bad3 not in console.get(f"/stores/{store}/runs?view=failed").text
    assert "No failed runs" in _text(console.get(f"/stores/{store}/runs?view=failed"))
    # History only: the failed documents are still in the store, and the succeeded run stays.
    docs = console.get(f"/api/v1/stores/{store}/documents").json()
    names = {d.get("name") or d.get("source_id") for d in (docs["documents"] if isinstance(docs, dict) else docs)}
    assert all(any(n.startswith(f"long{i}-") for n in names) for i in (1, 2, 3))
    assert ok in console.get(f"/stores/{store}/runs").text
