"""M4 steps 2–7 from the server's side: graph fragment, compare, filter and edits; Overview;
Settings; Ingest → Loader; the Runs date filter; source repair; Query's drawn Graph Looked At."""

from __future__ import annotations

import json
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from html import unescape

import pytest

HX = {"HX-Request": "true"}


@pytest.fixture
def console(lightrag_db, tmp_path):
    from tests.db.conftest import make_server

    client, _ = make_server(lightrag_db, tmp_path / "home")
    with client:
        yield client


def _wait(console, run_id):
    while console.get(f"/api/v1/runs/{run_id}").json()["status"] == "running":
        time.sleep(0.05)


@pytest.fixture
def graph_store(console):
    name = f"m-{uuid.uuid4().hex[:10]}"
    console.post("/api/v1/stores", json={"name": name})
    base = f"/api/v1/stores/{name}/graph"
    for n, kind in (("Alpha", "person"), ("Beta", "person"), ("Gamma", "place"), ("Delta", "place")):
        console.post(
            f"{base}/entities", json={"name": n, "data": {"entity_type": kind, "description": f"{n} desc."}}
        ).raise_for_status()
    for s, t in (("Alpha", "Beta"), ("Beta", "Gamma"), ("Gamma", "Delta")):
        console.post(
            f"{base}/relations",
            json={"source": s, "target": t, "data": {"keywords": "near", "description": f"{s} near {t}."}},
        ).raise_for_status()
    return name


def _post(console, url, data, back=None):
    headers = {**HX, **({"HX-Current-URL": back} if back else {})}
    return console.post(url, data=data, headers=headers)


# ---- Graph: fragment, compare, filter, edits -----------------------------------------------------


def test_fragment_compare_and_filter(console, graph_store):
    frag = console.get(f"/stores/{graph_store}/graph/fragment", params={"label": "Beta", "depth": 1}).json()
    assert {n["id"] for n in frag["nodes"]} == {"Alpha", "Beta", "Gamma"} and len(frag["edges"]) == 2
    assert console.get(f"/stores/{graph_store}/graph/fragment", params={"label": "Nobody"}).json()["missing"] is True
    cmp_html = unescape(console.get(f"/stores/{graph_store}/graph/compare", params={"a": "Alpha", "b": "Gamma"}).text)
    assert 'Shared neighbours <span class="count">1' in cmp_html and "Beta" in cmp_html
    assert "None: they aren't related directly." in cmp_html and "Merge These Two" in cmp_html
    table = unescape(console.get(f"/stores/{graph_store}/graph?label=*&view=table&q=gam").text)
    names = re.findall(r'data-label="Name" class="wrap"><a [^>]*>([^<]+)</a>', table)
    assert names == ["Gamma"] and "Clear Filter" in table
    page = unescape(console.get(f"/stores/{graph_store}/graph?label=*&sel=Beta").text)
    assert 'Relations <span class="count">2' in page and "Edit Entity" in page and 'data-expand="Beta"' in page
    assert 'data-fold="relations"' in page and 'data-fold="overview" open' in page and "→" not in page


def test_entity_edits(console, graph_store):
    base = f"/stores/{graph_store}/graph/edit"
    back = f"http://testserver/stores/{graph_store}/graph?label=Alpha&depth=2"
    dialog = unescape(console.get(f"{base}/entity", params={"name": "Alpha"}, headers=HX).text)
    assert 'id="graph-dialog"' in dialog and "Edit Alpha" in dialog and "Save Entity" in dialog
    # Create: a description is required (LightRAG refuses without one); a taken name is said.
    r = _post(console, f"{base}/new-entity", {"name": "Epsilon", "type": "thing", "description": ""})
    assert "Enter a description" in unescape(r.text) and r.headers["HX-Retarget"] == "#graph-dialog"
    r = _post(console, f"{base}/new-entity", {"name": "Alpha", "type": "x", "description": "d"})
    assert "Alpha already exists" in unescape(r.text)
    r = _post(console, f"{base}/new-entity", {"name": "Epsilon", "type": "thing", "description": "New."})
    assert r.status_code == 204 and "sel=Epsilon" in r.headers["HX-Redirect"]
    assert console.get(f"/stores/{graph_store}/graph/edit-check", params={"name": "Epsilon"}).json()["exists"] is True
    # Rename into an existing name: refused unless Merge Into It is checked.
    r = _post(
        console, f"{base}/entity", {"old": "Epsilon", "name": "Delta", "type": "thing", "description": "New."}, back
    )
    assert "Delta already exists" in unescape(r.text) and "Merge into it" in unescape(r.text)
    r = _post(
        console, f"{base}/entity", {"old": "Alpha", "name": "Alef", "type": "person", "description": "Renamed."}, back
    )
    assert r.status_code == 204 and "label=Alef" in r.headers["HX-Redirect"]  # the view started from it: it follows
    assert console.get(f"/api/v1/stores/{graph_store}/graph/entities/Alef/exists").json()["exists"] is True
    r = _post(
        console,
        f"{base}/entity",
        {"old": "Epsilon", "name": "Delta", "type": "place", "description": "Merged.", "merge": "on"},
        back,
    )
    assert r.status_code == 204
    assert console.get(f"/api/v1/stores/{graph_store}/graph/entities/Epsilon/exists").json()["exists"] is False
    # Delete: the name must be typed.
    r = _post(console, f"{base}/delete-entity", {"old": "Delta", "confirm": "delta"})
    assert "Type Delta exactly" in unescape(r.text)
    r = _post(console, f"{base}/delete-entity", {"old": "Delta", "confirm": "Delta"})
    assert r.status_code == 204
    gone = unescape(console.get(f"{base}/entity", params={"name": "Delta"}, headers=HX).text)
    assert "isn't in" in gone


def test_relation_edits_and_merge(console, graph_store):
    base = f"/stores/{graph_store}/graph/edit"
    r = _post(
        console, f"{base}/new-relation", {"source": "Alpha", "target": "Nobody", "description": "x", "weight": "1"}
    )
    assert "No entity named Nobody" in unescape(r.text)
    r = _post(
        console, f"{base}/new-relation", {"source": "Alpha", "target": "Gamma", "description": "", "weight": "-2"}
    )
    text = unescape(r.text)
    assert "refuses a relation without one" in text and "above 0" in text
    r = _post(
        console,
        f"{base}/new-relation",
        {"source": "Alpha", "target": "Gamma", "keywords": "far", "description": "Far.", "weight": "2"},
    )
    assert r.status_code == 204 and "rsrc=Alpha" in r.headers["HX-Redirect"]
    r = _post(
        console,
        f"{base}/relation",
        {"source": "Alpha", "target": "Gamma", "keywords": "far, edited", "description": "Edited.", "weight": "3"},
    )
    assert r.status_code == 204
    rel = console.get(f"/api/v1/stores/{graph_store}/graph/relations", params={"src": "Alpha", "tgt": "Gamma"}).json()
    assert "edited" in rel["keywords"] and float(rel["weight"]) == 3.0
    assert _post(console, f"{base}/delete-relation", {"source": "Alpha", "target": "Gamma"}).status_code == 204
    # Merge: pick the other, then the survivor, then type it.
    first = unescape(_post(console, f"{base}/merge", {"a": "Alpha", "b": "Beta"}).text)
    assert "The name that stays" in first and "Type the name that stays" in first
    assert "form-error" not in first  # step 2 opens without an error (errors only after an attempt)
    r = _post(
        console, f"{base}/merge", {"a": "Alpha", "b": "Beta", "survivor": "Beta", "confirm": "Beta", "step": "confirm"}
    )
    assert r.status_code == 204 and "sel=Beta" in r.headers["HX-Redirect"]
    assert console.get(f"/api/v1/stores/{graph_store}/graph/entities/Alpha/exists").json()["exists"] is False


# ---- Overview ------------------------------------------------------------------------------------


def test_overview(console):
    name = f"o-{uuid.uuid4().hex[:10]}"
    console.post("/api/v1/stores", json={"name": name})
    assert console.get(f"/stores/{name}", follow_redirects=False).headers["location"] == f"/stores/{name}/overview"
    empty = unescape(console.get(f"/stores/{name}/overview").text)
    assert f"{name} is empty" in empty and "Ingest Documents" in empty
    texts = [
        {"source_id": "a", "text": "The CHC handles every Chargeback."},
        {"source_id": "b", "text": "TOOLONG the CHC."},
    ]
    _wait(
        console,
        console.post(f"/api/v1/stores/{name}/documents/text", json={"texts": texts, "redact": "never"}).json()[
            "run_id"
        ],
    )
    page = console.get(f"/stores/{name}/overview")
    html = unescape(page.text)
    assert re.search(r'<a class="area" href="/stores/[^"]+/overview" aria-current="page">', page.text)
    assert "Needs attention" in html and "1 document failed." in html and "Retry Failed" in html
    assert f'href="/stores/{name}/documents?status=failed"' in page.text and "Documents by status" in html
    assert "Entities" in html and "Latest runs" in html


# ---- Settings ------------------------------------------------------------------------------------


def test_settings(console):
    html = unescape(console.get("/settings").text)
    assert "AILN_DATABASE_URL" in html and "ailn:***@" in html or "***" in html
    assert "LightRAG" in html and "Postgres" in html and "Check the Gateway" in html
    doctor = unescape(console.post("/settings/doctor", headers=HX).text)
    assert "Doctor:" in doctor and "check-list" in doctor
    gateway = unescape(console.post("/settings/gateway-check", headers=HX).text)
    assert "Gateway check" in gateway  # here safechain isn't installed: nothing is sent
    assert "Nothing was sent" in gateway or "Passed" in gateway


# ---- Ingest → Loader -----------------------------------------------------------------------------


def test_loaders(console, tmp_path):
    from ailn_graphrag.ingest.loaders import check_options

    loaders = console.get("/api/v1/loaders").json()
    files = next(d for d in loaders if d["name"] == "files")
    assert [o["name"] for o in files["options"]] == ["path", "recursive"] and files["options"][0]["required"]
    assert check_options(None, {"json": "[1]"})[1]["json"].startswith("Enter a JSON object")
    assert check_options(None, {"json": '{"a": 1}'}) == ({"a": 1}, {})
    name = f"l-{uuid.uuid4().hex[:10]}"
    console.post("/api/v1/stores", json={"name": name})
    page = unescape(console.get(f"/stores/{name}/ingest?mode=loader").text)
    assert 'value="loader" checked' in page and "File or folder" in page and 'id="loader-form"' in page
    missing = unescape(
        _post(console, f"/stores/{name}/ingest/loader/plan", {"loader": "files", "path": str(tmp_path / "nope")}).text
    )
    assert "There's no file or folder" in missing
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "a.md").write_text("The CHC handles every Chargeback.")
    plan = unescape(
        _post(
            console,
            f"/stores/{name}/ingest/loader/plan",
            {"loader": "files", "path": str(folder), "recursive": "on", "redact": "never"},
        ).text
    )
    assert "What will happen" in plan and "docs/a.md" in plan and "Start Ingest" in plan
    token = re.search(r'name="token" value="([^"]+)"', plan).group(1)
    bad = _post(
        console,
        f"/stores/{name}/ingest/loader/start",
        {"loader": "files", "path": str(folder), "recursive": "on", "redact": "never", "token": "x"},
    )
    assert "What will happen" in unescape(bad.text)  # a stale plan is planned again, not started
    r = _post(
        console,
        f"/stores/{name}/ingest/loader/start",
        {"loader": "files", "path": str(folder), "recursive": "on", "redact": "never", "token": token},
    )
    assert r.status_code == 204 and "/runs/" in r.headers["HX-Redirect"]


# ---- Runs date filter, repair, Query embed ---------------------------------------------------------


def test_runs_dates(console):
    from ailn_graphrag.console.runs import date_range

    name = f"d-{uuid.uuid4().hex[:10]}"
    console.post("/api/v1/stores", json={"name": name})
    _wait(
        console,
        console.post(
            f"/api/v1/stores/{name}/documents/text",
            json={"texts": [{"source_id": "a", "text": "The CHC."}], "redact": "never"},
        ).json()["run_id"],
    )
    today = datetime.now(UTC).date().isoformat()  # the filter is in UTC days
    page = unescape(console.get(f"/stores/{name}/runs", params={"from": today, "to": today}).text)
    assert "Started between (YYYY-MM-DD)" in page and 'value="' + today in page and "Clear Dates" in page
    assert page.count('data-label="Started"') == 1
    tomorrow = (datetime.now(UTC).date() + timedelta(days=1)).isoformat()
    later = unescape(console.get(f"/stores/{name}/runs", params={"from": tomorrow}).text)
    assert "No runs started between those dates" in later
    bad = unescape(console.get(f"/stores/{name}/runs", params={"from": "28/11/2026"}).text)
    assert "Enter dates as year-month-day" in bad and 'aria-invalid="true"' in bad
    assert date_range("2026-11-28", "2026-11-01")[1].startswith("The end date is before")


def test_repair(console, graph_store):
    page = unescape(console.get(f"/stores/{graph_store}/documents/repair").text)
    assert "Check the sources" in page and "Check Sources" in page
    result = unescape(console.post(f"/stores/{graph_store}/documents/repair/check", headers=HX).text)
    assert "entities and" in result and ("Every source is in order" in result or "The check found" in result)
    assert "hx-confirm" not in result  # never the platform's confirm box


def test_query_graph_looked_at_is_drawable(console):
    name = f"q-{uuid.uuid4().hex[:10]}"
    console.post("/api/v1/stores", json={"name": name})
    _wait(
        console,
        console.post(
            f"/api/v1/stores/{name}/documents/text",
            json={
                "texts": [{"source_id": "a", "text": "The CHC handles every Chargeback for the Merchant."}],
                "redact": "never",
            },
        ).json()["run_id"],
    )
    html = console.post(
        f"/stores/{name}/query/run",
        data={"question": "How does the CHC handle a Chargeback?", "output": "retrieval"},
        headers=HX,
    ).text
    assert "data-graph-embed" in html and "graph_embed.js?v=" in html and "Open in Graph" in unescape(html)
    data = json.loads(
        re.search(r"<script type=\"application/json\" data-embed-data>(.*?)</script>", html, re.DOTALL).group(1)
    )
    assert data["nodes"] and all({"id", "type", "slot"} <= set(n) for n in data["nodes"])
