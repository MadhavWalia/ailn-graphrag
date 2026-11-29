"""M4 steps 2–7 in a real browser: the Graph toolbar, legend, find, settings, keyboard, focus,
compare and edits; Query's drawn Graph Looked At; Overview, Settings, Loader, the Runs calendar,
Repair. Every page is checked with axe and for sideways scroll."""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime

import httpx
import pytest

from tests.db.graph_seed import seed_graph
from tests.db.test_console_browser import _axe, _no_sideways_scroll, _page

pytestmark = pytest.mark.browser
H = {"X-AILN-Client": "tests"}


@pytest.fixture(scope="module")
def graph_store(site):
    return seed_graph(site, hubs=4, leaves=5)


def _wait(site, run_id):
    while httpx.get(f"{site}/api/v1/runs/{run_id}").json()["status"] == "running":
        time.sleep(0.05)


def test_graph_toolbar_legend_find_and_settings(chromium, site, graph_store):
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{graph_store}/graph?label=*")
    page.locator("#graph-canvas canvas").first.wait_for()
    for name in ("Zoom In", "Zoom Out", "Rotate Left", "Fit to View"):
        page.get_by_role("button", name=name).click()
    page.locator("[data-layout-menu] summary").click()
    page.get_by_role("button", name="Circular").click()
    page.locator("#graph-announce", has_text="Layout: Circular.").wait_for()
    # The legend hides a type and shows it again.
    toggle = page.locator(".legend-toggle").first
    toggle.click()
    assert toggle.get_attribute("aria-pressed") == "false"
    toggle.click()
    assert toggle.get_attribute("aria-pressed") == "true"
    # Find in view counts the matches; Enter selects the first.
    find = page.locator("#graph-find")
    find.fill("Hub")
    assert page.locator("#graph-find-result").inner_text() == "4 found"
    find.press("Enter")
    page.locator("#graph-panel .panel-name", has_text="Hub").wait_for()
    # View settings are kept in this browser.
    page.locator("[data-settings-menu] summary").click()
    page.locator('[data-setting="edgeLabels"]').check()
    page.reload()
    page.locator("#graph-canvas canvas").first.wait_for()
    assert page.locator('[data-setting="edgeLabels"]').is_checked()
    page.locator("[data-settings-menu] summary").click()
    page.get_by_role("button", name="Reset to Default").click()
    assert not page.locator('[data-setting="edgeLabels"]').is_checked()
    assert _axe(page) == [] and watch.problems == []
    page.context.close()


def test_graph_keyboard_focus_and_compare(chromium, site, graph_store):
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{graph_store}/graph?label=*")
    canvas = page.locator("#graph-canvas")
    canvas.locator("canvas").first.wait_for()
    canvas.focus()
    page.keyboard.press("ArrowRight")  # nothing selected: the most connected entity
    page.locator("#graph-panel .panel-name").wait_for()
    first = page.locator("#graph-panel .panel-name").inner_text()
    assert "relation" in page.locator("#graph-announce").inner_text()
    page.keyboard.press("ArrowDown")
    page.locator("#graph-panel .panel-name").filter(has_not_text=first).wait_for()
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.id") == "graph-panel"
    canvas.focus()
    page.keyboard.press("Escape")
    page.locator("#graph-panel .panel-name").wait_for(state="detached")
    # Focus (ego view), then end it.
    page.goto(f"{site}/stores/{graph_store}/graph?label=*&sel=Hub%201")
    page.locator("#graph-canvas canvas").first.wait_for()
    page.locator("#graph-panel").get_by_role("button", name="Focus").click()
    page.get_by_role("button", name="End Focus on Hub 1").click()
    page.locator("#graph-announce", has_text="Focus ended.").wait_for()
    # Compare: start from the panel, pick the second entity by keyboard; the path is listed.
    page.locator("#graph-panel").get_by_role("button", name="Compare").click()
    assert "second entity" in page.locator("#graph-announce").inner_text()
    page.locator("#graph-canvas").focus()
    page.keyboard.press("ArrowRight")
    page.locator("#graph-panel .path-list, #graph-panel [data-paths] p").first.wait_for()
    assert "Shortest path in view" in page.locator("#graph-panel").inner_text()
    assert _axe(page) == [] and watch.problems == []
    page.context.close()


def test_graph_edit_dialog(chromium, site):
    store = seed_graph(site, hubs=2, leaves=2)
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{store}/graph?label=*&sel=Hub%201")
    page.locator("#graph-panel .panel-name", has_text="Hub 1").wait_for()
    page.get_by_role("button", name="Edit Entity").click()
    dialog = page.locator("#graph-dialog")
    dialog.wait_for()
    assert _axe(page) == []
    dialog.locator("#ge-description").fill("Hub one, rewritten.")
    with page.expect_navigation():
        dialog.get_by_role("button", name="Save Entity").click()
    assert "Hub 1 saved." in page.locator("#notices").inner_text()
    page.locator("#graph-panel", has_text="Hub one, rewritten.").wait_for()
    # Delete asks for the name. (After a canvas click the panel's htmx controls still work.)
    page.locator("#graph-canvas").focus()
    page.keyboard.press("Escape")
    page.goto(f"{site}/stores/{store}/graph?label=*")
    page.locator("#graph-canvas canvas").first.wait_for()
    page.locator("#graph-find").fill("Hub 1")
    page.locator("#graph-find").press("Enter")
    page.locator("#graph-panel .panel-name", has_text="Hub 1").wait_for()
    page.locator("#graph-panel [data-fold=source] > summary").click()
    page.locator("#graph-panel [data-chunks]", has_text="graph edit").wait_for()
    page.locator("#graph-panel").get_by_role("button", name="Delete Entity").click()
    dialog.wait_for()
    dialog.locator("#ge-confirm").fill("hub 1")
    dialog.get_by_role("button", name="Delete Entity").click()
    dialog.locator(".form-error", has_text="Type Hub 1 exactly").wait_for()
    dialog.locator("#ge-confirm").fill("Hub 1")
    with page.expect_navigation():
        dialog.get_by_role("button", name="Delete Entity").click()
    assert "Hub 1 deleted." in page.locator("#notices").inner_text()
    assert watch.problems == []
    page.context.close()


def test_query_graph_looked_at_drawn(chromium, site):
    name = f"q-{uuid.uuid4().hex[:8]}"
    httpx.post(f"{site}/api/v1/stores", json={"name": name}, headers=H)
    texts = [{"source_id": "a", "text": "The CHC handles every Chargeback for the Merchant.", "title": "A"}]
    _wait(
        site,
        httpx.post(
            f"{site}/api/v1/stores/{name}/documents/text", json={"texts": texts, "redact": "never"}, headers=H
        ).json()["run_id"],
    )
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{name}/query")
    page.locator("#q-question").fill("How does the CHC handle a Chargeback?")
    page.keyboard.press("Enter")
    turn = page.locator("#thread .turn").last
    turn.locator("[data-actions]:not([hidden])").wait_for(timeout=30_000)
    turn.locator(".evidence-fold > summary").click()
    graph = turn.locator("details[data-graph-embed]")
    graph.locator(":scope > summary").click()
    graph.locator(".embed-canvas canvas").first.wait_for()
    graph.locator("label", has_text="Table").click()
    assert graph.locator("[data-embed-table]").is_visible() and graph.locator("[data-embed-graph]").is_hidden()
    assert "Open in Graph" in graph.inner_text()
    assert _axe(page) == [] and watch.problems == []
    page.context.close()


@pytest.mark.parametrize("width,scheme", [(1440, "light"), (390, "dark")])
def test_overview_settings_loader_runs_repair(chromium, site, graph_store, width, scheme, tmp_path):
    page, watch = _page(chromium, width, scheme)
    # Overview: a store opens on it.
    page.goto(f"{site}/stores/{graph_store}")
    assert page.url.endswith("/overview")
    assert page.get_by_role("heading", name="Documents by status").is_visible()
    assert _axe(page) == [] and _no_sideways_scroll(page)
    # Settings: run the doctor.
    page.goto(f"{site}/settings")
    page.get_by_role("button", name="Run Doctor").click()
    page.locator("#doctor-result .notice").wait_for()
    assert _axe(page) == [] and _no_sideways_scroll(page)
    # Ingest → Loader: the files loader's form, a missing folder said at the field.
    page.goto(f"{site}/stores/{graph_store}/ingest?mode=loader")
    page.locator("#loader-path").fill(str(tmp_path / "nowhere"))
    page.get_by_role("button", name="Check What Will Happen").click()
    page.locator("#loader-form .form-error", has_text="no file or folder").wait_for()
    assert _axe(page) == [] and _no_sideways_scroll(page)
    # Runs: the calendar picks a range by keyboard.
    page.goto(f"{site}/stores/{graph_store}/runs")
    page.get_by_role("button", name="Choose the dates in a calendar").click()
    today = datetime.now(UTC).date()  # the calendar opens on the UTC day (runs are filtered in UTC)
    assert page.evaluate("document.activeElement.dataset.day") == today.isoformat()
    page.keyboard.press("Enter")  # start: today
    page.keyboard.press("Enter")  # end: today
    assert page.locator("#dr-from").input_value() == today.isoformat() == page.locator("#dr-to").input_value()
    assert page.locator("[data-calendar]").is_hidden()
    with page.expect_navigation():
        page.get_by_role("button", name="Show Runs").click()
    assert f"from={today.isoformat()}" in page.url
    assert _axe(page) == [] and _no_sideways_scroll(page)
    # Repair: check, never the platform's confirm box.
    page.goto(f"{site}/stores/{graph_store}/documents/repair")
    page.get_by_role("button", name="Check Sources").click()
    page.locator("#repair-result .notice").wait_for(timeout=30_000)
    assert _axe(page) == [] and _no_sideways_scroll(page)
    assert watch.problems == []
    page.context.close()
