"""Ingest in the console (M3 step 3), from the server's side: staging, plans, starts, Text."""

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
def store(console):
    name = f"i-{uuid.uuid4().hex[:10]}"
    assert console.post("/api/v1/stores", json={"name": name}).status_code == 201
    return name


def _text(r) -> str:
    return unescape(r.text)


def _stage(console, store, files, redact="never"):
    return console.post(
        f"/stores/{store}/ingest/stage",
        files=[("files", (name, body, "text/plain")) for name, body in files],
        data={"redact": redact},
        headers=HX,
    )


def _hidden(html: str) -> dict[str, str]:
    return dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)"', html))


def _wait(console, run_id):
    for _ in range(400):
        if console.get(f"/api/v1/runs/{run_id}").json()["status"] != "running":
            return console.get(f"/api/v1/runs/{run_id}").json()
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def test_page_and_area(console, store):
    page = console.get(f"/stores/{store}/ingest")
    assert page.status_code == 200
    html = page.text
    assert 'value="files" checked' in html and "Choose Files" in html and "Choose Folder" in html
    assert re.search(rf'<a class="area" href="/stores/{store}/ingest" aria-current="page">', html)
    assert "ingest.js?v=" in html and ".md" in html  # the readable suffixes are listed
    assert 'value="text" checked' in console.get(f"/stores/{store}/ingest?mode=text").text
    ids = re.findall(r'\sid="([^"]+)"', html)
    assert len(ids) == len(set(ids)), sorted({i for i in ids if ids.count(i) > 1})
    assert console.get("/stores/no-such/ingest").status_code == 404
    # A store's first page is Documents (Overview comes in M4).
    assert console.get(f"/stores/{store}", follow_redirects=False).headers["location"] == f"/stores/{store}/documents"


def test_stage_plan_start_and_cleanup(console, store):
    files = [
        ("disputes.md", b"# Disputes\n\nThe CHC handles every Chargeback for the Merchant.\n"),
        ("articles/fees.md", b"# Fees\n\nA Card Fee is paid by the Merchant.\n"),
        ("tool.exe", b"MZ"),
    ]
    plan = _stage(console, store, files)
    assert plan.status_code == 200 and plan.headers["hx-retarget"] == "#files-plan"
    text = _text(plan)
    assert "3 documents into" in text and "2 to extract" in text
    assert "articles/fees.md" in text  # a folder's file is named by its path inside the folder
    assert "a file type LightRAG can't read (skipped)" in text.lower() or "can't read" in text
    hidden = _hidden(plan.text)
    assert set(hidden) == {"stage", "redact", "token"}
    staged = console.app.state.settings.home / "staging" / hidden["stage"]
    assert (staged / "files" / "articles" / "fees.md").exists()

    tampered = console.post(f"/stores/{store}/ingest/files/start", data={**hidden, "redact": "always"}, headers=HX)
    assert tampered.status_code == 200 and "no longer available" in _text(tampered)

    started = console.post(f"/stores/{store}/ingest/files/start", data=hidden, headers=HX)
    assert started.status_code == 204
    run_url = started.headers["hx-redirect"]
    run = _wait(console, run_url.rsplit("/", 1)[1])
    assert run["started_by"] == "console" and run["source"] == "disputes.md and 2 more"
    outcomes = {d["name"].rsplit("-", 1)[0]: d["outcome"] for d in run["documents"]}
    assert set(outcomes.values()) == {"new", "unsupported"}
    again = console.post(f"/stores/{store}/ingest/files/start", data=hidden, headers=HX)
    assert "no longer available" in _text(again)  # a plan starts once
    for _ in range(100):  # the staged files go once the run ends
        if not staged.exists():
            break
        time.sleep(0.05)
    assert not staged.exists()

    page = _text(console.get(run_url))
    assert "documents done." in page or "document done." in page
    levels = [int(h) for h in re.findall(r"<h([1-6])[\s>]", page.split("<main", 1)[1])]
    assert levels[0] == 1 and all(b - a <= 1 for a, b in pairwise(levels)), levels

    # The same files again: unchanged, nothing to extract, no Start.
    replan = _text(_stage(console, store, files[:2]))
    assert "Nothing to extract" in replan and "Start Ingest" not in replan


def test_stage_refuses_unsafe_names_and_empty_uploads(console, store):
    plan = _stage(console, store, [("../escape.md", b"x"), ("/abs.md", b"y"), ("ok.md", b"The CHC.")])
    text = _text(plan)
    assert "1 document into" in text and "has a name we can't use" in text
    assert not (console.app.state.settings.home / "escape.md").exists()
    empty = _stage(console, store, [("../only.md", b"x")])
    assert "Choose at least one file to ingest." in _text(empty)


def test_redaction_always_refuses_files_it_cannot_redact(console, store):
    plan = _text(_stage(console, store, [("a.pdf", b"%PDF-1.4 not really"), ("b.md", b"The CHC.")], redact="always"))
    assert "refused" in plan


def test_text_plan_start_and_validation(console, store):
    bad = console.post(
        f"/stores/{store}/ingest/text/plan", data={"source_id": "", "text": " ", "url": "ftp://x"}, headers=HX
    )
    text = _text(bad)
    assert bad.status_code == 200 and bad.headers["hx-retarget"] == "#text-form"
    assert "Fix 3 problems" in text and "Enter a source ID" in text and "Enter the text" in text
    assert "starting with https://" in text

    form = {
        "title": "Disputes",
        "source_id": "help/disputes",
        "url": "https://example.test/disputes",
        "text": "The CHC handles every Chargeback.",
        "chunking": "R",
        "redact": "never",
    }
    plan = console.post(f"/stores/{store}/ingest/text/plan", data=form, headers=HX)
    text = _text(plan)
    assert "help/disputes: new." in text and "Start Ingest" in text
    token = _hidden(plan.text)["token"]
    changed = console.post(
        f"/stores/{store}/ingest/text/start", data={**form, "chunking": "P", "token": token}, headers=HX
    )
    assert "changed since the plan" in _text(changed)
    started = console.post(f"/stores/{store}/ingest/text/start", data={**form, "token": token}, headers=HX)
    assert started.status_code == 204
    run = _wait(console, started.headers["hx-redirect"].rsplit("/", 1)[1])
    assert run["documents"][0]["status"] == "processed" and run["source"] == "help/disputes"
    doc = console.get(f"/api/v1/stores/{store}/documents/{run['documents'][0]['doc_id']}").json()
    assert doc["info"]["title"] == "Disputes" and doc["info"]["url"] == "https://example.test/disputes"

    again = _text(console.post(f"/stores/{store}/ingest/text/plan", data=form, headers=HX))
    assert "help/disputes: unchanged (skipped)." in again and "Start Ingest" not in again


def test_failed_and_blocked_runs_say_so(console, store):
    plan = console.post(
        f"/stores/{store}/ingest/text/plan",
        data={"source_id": "long", "text": "TOOLONG the CHC.", "chunking": "F", "redact": "never"},
        headers=HX,
    )
    started = console.post(
        f"/stores/{store}/ingest/text/start",
        data={
            "source_id": "long",
            "text": "TOOLONG the CHC.",
            "chunking": "F",
            "redact": "never",
            "token": _hidden(plan.text)["token"],
        },
        headers=HX,
    )
    url = started.headers["hx-redirect"]
    _wait(console, url.rsplit("/", 1)[1])
    page = _text(console.get(url))
    assert "1 document failed." in page and 'role="alert"' in page


def test_upload_limit_applies_to_staging():
    from ailn_graphrag.server.security import UPLOAD_PATH_SUFFIXES

    assert "/stores/x/ingest/stage".endswith(UPLOAD_PATH_SUFFIXES)
