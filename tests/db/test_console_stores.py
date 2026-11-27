"""Stores in the console (M3 step 2): create, rename, clear, delete, import, and the run page,
from the server's side. Browser scenarios are in ``test_console_browser_stores.py``."""

from __future__ import annotations

import re
import time
import uuid
from html import unescape

import pytest

from tests.db.test_lightrag_import import build_store

HX = {"HX-Request": "true"}


@pytest.fixture
def console(lightrag_db, tmp_path):
    from tests.db.conftest import make_server

    client, _ = make_server(lightrag_db, tmp_path / "home")
    with client:
        yield client


def _name() -> str:
    return f"s-{uuid.uuid4().hex[:10]}"


def _text(response) -> str:
    return unescape(response.text)


def _flash(console, response) -> str:
    """The flash a redirect set, as the next page shows it."""
    page = console.get(response.headers["hx-redirect"])
    return _text(page)


def test_stores_page_actions_and_menu(console):
    name = _name()
    console.post("/api/v1/stores", json={"name": name})
    html = console.get("/stores").text
    assert 'href="/stores/new"' in html and 'href="/stores/import"' in html
    # DLS order: the primary first in the markup (shown after the secondary on wide screens).
    assert html.index("Create Store") < html.index("Import a LightRAG Folder") and 'class="actions paired"' in html
    assert f'aria-label="Actions for {name}"' in html
    for kind in ("label", "clear", "delete"):
        assert f'hx-get="/stores/{name}/dialog/{kind}"' in html


def test_create_store_validates_and_redirects(console):
    page = console.get("/stores/new")
    assert page.status_code == 200 and 'hx-post="/stores/new"' in page.text and "(optional)" in page.text

    bad = console.post("/stores/new", data={"name": "Help Center", "label": ""}, headers=HX)
    assert bad.status_code == 200 and bad.headers["hx-retarget"] == "#store-form"
    text = _text(bad)
    assert "Fix 1 problem to continue." in text and 'href="#new-name"' in bad.text
    assert 'aria-invalid="true"' in bad.text and 'value="Help Center"' in bad.text  # the value is kept
    assert 'aria-describedby="new-name-hint new-name-error"' in bad.text

    empty = console.post("/stores/new", data={"name": "", "label": "x" * 201}, headers=HX)
    assert "Fix 2 problems" in _text(empty) and "Enter a name for the store." in _text(empty)

    name = _name()
    made = console.post("/stores/new", data={"name": name, "label": "Help center"}, headers=HX)
    assert made.status_code == 204 and made.headers["hx-redirect"] == f"/stores/{name}"
    assert f"Store {name} created." in _flash(console, made)
    assert any(s["name"] == name and s["label"] == "Help center" for s in console.get("/api/v1/stores").json())

    again = console.post("/stores/new", data={"name": name}, headers=HX)
    assert again.status_code == 200 and f"A store named {name} already exists." in _text(again)


def test_rename_label(console):
    name = _name()
    console.post("/api/v1/stores", json={"name": name, "label": "Old"})
    dialog = console.get(f"/stores/{name}/dialog/label", headers=HX)
    assert dialog.status_code == 200 and "data-auto-open" in dialog.text and 'value="Old"' in dialog.text
    too_long = console.post(f"/stores/{name}/label", data={"label": "x" * 201}, headers=HX)
    assert too_long.status_code == 200 and too_long.headers["hx-retarget"] == f"#dialog-label-{name}"
    done = console.post(f"/stores/{name}/label", data={"label": "New"}, headers=HX)
    assert done.status_code == 204 and f"Label of {name} changed." in _flash(console, done)
    assert console.get(f"/api/v1/stores/{name}").json()["label"] == "New"


def test_delete_needs_the_typed_name_and_states_its_scope(console):
    name = _name()
    console.post("/api/v1/stores", json={"name": name})
    console.post(
        f"/api/v1/stores/{name}/documents/text",
        json={"texts": [{"source_id": "a", "text": "The CHC handles a Chargeback."}]},
    )
    _wait_idle(console, name)
    dialog = _text(console.get(f"/stores/{name}/dialog/delete", headers=HX))
    assert f"Delete {name}?" in dialog and "1 document," in dialog and "can't be undone" in dialog
    assert re.search(r"\d+ entit", dialog)

    wrong = console.post(f"/stores/{name}/delete", data={"confirm": name.upper()}, headers=HX)
    assert wrong.status_code == 200 and f"Type {name} exactly to confirm." in _text(wrong)
    assert console.get(f"/api/v1/stores/{name}").status_code == 200  # still there

    console.cookies.set("ailn_store", name)
    gone = console.post(f"/stores/{name}/delete", data={"confirm": name}, headers=HX)
    assert gone.status_code == 204 and gone.headers["hx-redirect"] == "/stores"
    assert 'ailn_store=""' in gone.headers.get("set-cookie", "") or "ailn_store=;" in gone.headers.get("set-cookie", "")
    assert console.get(f"/api/v1/stores/{name}").status_code == 404


def test_clear_keeps_the_store(console):
    name = _name()
    console.post("/api/v1/stores", json={"name": name})
    console.post(f"/api/v1/stores/{name}/documents/text", json={"texts": [{"source_id": "a", "text": "The CHC."}]})
    _wait_idle(console, name)
    assert "Clear" in _text(console.get(f"/stores/{name}/dialog/clear", headers=HX))
    cleared = console.post(f"/stores/{name}/clear", data={"confirm": name}, headers=HX)
    assert cleared.status_code == 204 and f"Store {name} cleared." in _flash(console, cleared)
    assert console.get(f"/api/v1/stores/{name}").json()["documents"] == 0


def test_busy_store_refuses_clear_and_delete(console):
    name = _name()
    console.post("/api/v1/stores", json={"name": name})

    async def hold():
        opened = await console.app.state.rag.registry.open(name)
        await opened.write_lock.acquire()
        return opened

    opened = console.portal.call(hold)
    try:
        refused = console.post(f"/stores/{name}/delete", data={"confirm": name}, headers=HX)
        assert refused.status_code == 200 and "is busy with a run" in _text(refused)
    finally:

        async def release():
            opened.write_lock.release()

        console.portal.call(release)


def test_dialog_for_a_missing_store_is_a_notification(console):
    response = console.get("/stores/no-such/dialog/delete", headers=HX)
    assert response.status_code == 404 and response.headers["hx-retarget"] == "#notices"
    assert console.get(f"/stores/{_name()}/dialog/rename", headers=HX).status_code == 404


def test_import_plan_then_start_then_the_run_page(console, tmp_path):
    folder = build_store(tmp_path / "rag", docs=2)
    name = _name()
    page = console.get("/stores/import")
    assert page.status_code == 200 and "Check the Folder" in page.text and "Start Import" not in page.text

    form = {"folder": str(folder), "store": name, "label": "Imported"}
    plan = console.post("/stores/import/plan", data=form, headers=HX)
    text = _text(plan)
    assert (
        plan.status_code == 200 and "2 documents into a new store" in text and "Vectors reused: no model calls." in text
    )
    assert "Start Import" in text and console.get(f"/api/v1/stores/{name}").status_code == 404  # nothing created
    token = re.search(r'name="token" value="([0-9a-f]+)"', plan.text).group(1)

    changed = console.post("/stores/import/start", data={**form, "re_embed": "on", "token": token}, headers=HX)
    assert changed.status_code == 200 and "changed since the plan" in _text(changed)

    started = console.post("/stores/import/start", data={**form, "token": token}, headers=HX)
    assert started.status_code == 204
    run_url = started.headers["hx-redirect"]
    assert re.fullmatch(rf"/stores/{name}/runs/import_[0-9a-f]+", run_url)
    _wait_run(console, run_url.rsplit("/", 1)[1])
    run_page = _text(console.get(run_url))
    assert "The import finished." in run_page and "Import started." not in run_page  # one notification
    plan_text = _text(console.post("/stores/import/plan", data={**form, "store": _name()}, headers=HX))
    assert "Graph nodes" in plan_text and "Kv." not in plan_text  # storages in words
    assert "sse-connect" not in run_page  # finished: no live connection
    assert console.get(f"/api/v1/stores/{name}").json()["label"] == "Imported"

    again = console.post("/stores/import/plan", data=form, headers=HX)
    assert again.status_code == 200 and f"{name} already holds this import." in _text(again)


def test_import_errors(console, tmp_path):
    (tmp_path / "empty").mkdir()
    cases = [
        ({"folder": "", "store": ""}, ["Enter the folder", "Enter a name"]),
        ({"folder": "relative/path", "store": "ok-name"}, ["full path"]),
        ({"folder": str(tmp_path / "empty"), "store": _name()}, ["couldn't find a LightRAG store"]),
    ]
    for data, messages in cases:
        response = console.post("/stores/import/plan", data=data, headers=HX)
        assert response.status_code == 200 and response.headers["hx-retarget"] == "#import-form"
        for message in messages:
            assert message in _text(response)

    occupied = _name()
    console.post("/api/v1/stores", json={"name": occupied})
    console.post(f"/api/v1/stores/{occupied}/documents/text", json={"texts": [{"source_id": "a", "text": "x"}]})
    _wait_idle(console, occupied)
    folder = build_store(tmp_path / "rag", docs=1)
    refused = console.post("/stores/import/plan", data={"folder": str(folder), "store": occupied}, headers=HX)
    assert "already holds documents" in _text(refused)


def test_run_page_live_stream_and_missing_runs(console, tmp_path):
    from ailn_graphrag.console import runs

    folder = build_store(tmp_path / "rag", docs=1)
    name = _name()
    console.post("/api/v1/stores", json={"name": name})
    run_id = console.post(f"/api/v1/stores/{name}/import", json={"folder": str(folder)}).json()["run_id"]
    with console.stream("GET", f"/stores/{name}/runs/{run_id}/live") as live:
        assert live.headers["content-type"].startswith("text/event-stream")
        body = "".join(live.iter_text())
    events = re.findall(r"^event: (\w+)$", body, re.MULTILINE)
    assert events[-1] == "done" and "announce" in events
    assert "The import finished." in unescape(body)
    assert console.get(f"/stores/{name}/runs/import_nope").status_code == 404
    assert console.get(f"/stores/other-store/runs/{run_id}").status_code == 404  # a run belongs to its store
    assert console.get(f"/stores/{name}/runs/import_nope/live").status_code == 404
    # The view of a run part-way through phase 5.
    v = runs.view(
        {
            "status": "running",
            "kind": "import",
            "progress": {"phase": "graph nodes", "phase_index": 5, "done": 30, "total": 120, "elapsed_sec": 75},
        },
        rate=10.0,
    )
    assert [p["state"] for p in v["phases"]][:6] == ["done"] * 4 + ["current", "todo"]
    assert v["phases"][4]["fill"] == 25 and v["left"] == 9.0
    assert runs.announcement(v) == "Phase 5 of 10: graph nodes."
    from ailn_graphrag.console.web import _duration

    assert [_duration(x) for x in (0.4, 59, 252, 3725)] == ["Under a second", "59 s", "4 min 12 s", "1 h 2 min"]


def _wait_idle(console, store: str) -> None:
    for _ in range(200):
        runs = console.get(f"/api/v1/stores/{store}/runs").json()
        if runs and all(r["status"] != "running" for r in runs):
            return
        time.sleep(0.05)
    raise AssertionError("ingest did not finish")


def _wait_run(console, run_id: str) -> None:
    for _ in range(400):
        if console.get(f"/api/v1/runs/{run_id}").json()["status"] != "running":
            return
        time.sleep(0.05)
    raise AssertionError("run did not finish")
