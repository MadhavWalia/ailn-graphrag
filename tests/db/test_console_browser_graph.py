"""Graph — Explore in a real browser (M4 step 1)."""

from __future__ import annotations

import pytest

from tests.db.graph_seed import seed_graph
from tests.db.test_console_browser import ARTIFACTS, _axe, _no_sideways_scroll, _page

pytestmark = pytest.mark.browser


@pytest.fixture(scope="module")
def graph_store(site):
    return seed_graph(site)


def _shot(page, name):
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=ARTIFACTS / f"{name}.png", full_page=True)


@pytest.mark.parametrize("width,scheme", [(1440, "light"), (390, "dark")])
def test_start_draw_and_select(chromium, site, graph_store, width, scheme):
    page, watch = _page(chromium, width, scheme)
    page.goto(f"{site}/stores/{graph_store}/graph")
    assert page.get_by_role("heading", name="Choose where to start").is_visible()
    assert _axe(page) == [] and _no_sideways_scroll(page)
    with page.expect_navigation():
        page.get_by_role("link", name="Show the Whole Graph").click()
    canvas = page.locator("#graph-canvas")
    canvas.locator("canvas").first.wait_for()  # sigma drew
    assert page.locator("[data-graph-loading]").count() == 0
    assert "31 entities" in page.locator("#graph-status").inner_text()
    assert "Other" in page.locator(".legend").inner_text()
    assert _axe(page) == [] and _no_sideways_scroll(page)
    # Selecting a neighbour from the panel selects it in the canvas, updates the panel and the URL.
    page.goto(f"{site}/stores/{graph_store}/graph?label=*&sel=Hub%201")
    page.locator("#graph-panel .panel-name", has_text="Hub 1").wait_for()
    assert page.locator("[data-ring]").is_visible()  # a ring marks the selected entity on the canvas
    # A relation in the panel's list selects that relation; focus stays, the change is announced.
    page.locator("#graph-panel [data-fold=relations] > summary").click()
    page.locator("#graph-panel").get_by_role("link", name="Hub 2", exact=True).click()
    page.locator("#graph-panel .panel-name", has_text="–").wait_for()
    assert "rsrc=Hub" in page.url
    assert page.locator("#graph-announce").inner_text() == "Showing the relation between Hub 1 and Hub 2."
    assert "Table view" in page.locator(".graph-keys").inner_text()  # the keyboard route is said
    _shot(page, f"graph-{width}-{scheme}")
    assert watch.problems == []
    page.context.close()


def test_table_view_and_relation_panel(chromium, site, graph_store):
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{graph_store}/graph?label=Hub%200&depth=1")
    with page.expect_navigation():
        page.locator(".graph-view label", has_text="Table").click()  # the switch applies at once
    assert "view=table" in page.url and page.locator("#graph-canvas").count() == 0
    rows = page.locator(".graph-tables table").first.locator("tbody tr")
    assert rows.count() == 8  # Hub 0, its six leaves, Hub 1
    assert rows.first.locator("td").first.inner_text() == "Hub 0"  # most connected first
    page.locator(".graph-tables").get_by_role("link", name="Leaf 0.3").first.click()
    page.locator("#graph-panel .panel-name", has_text="Leaf 0.3").wait_for()
    assert page.locator(".graph-tables tr.selected").count() == 1 and "sel=Leaf" in page.url
    # A relation: its own View link; From and To select their entities.
    view = page.locator(".graph-tables a[data-select-edge]").first
    view.click()
    page.locator("#graph-panel .panel-name", has_text="–").wait_for()
    assert "Weight" in page.locator("#graph-panel").inner_text() and "rsrc=" in page.url
    assert page.locator("#graph-announce").inner_text().startswith("Showing the relation between")
    assert _axe(page) == []
    assert watch.problems == []
    page.context.close()


def test_controls_by_keyboard(chromium, site, graph_store):
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{graph_store}/graph")
    # Suggestions: type, arrow down, Enter loads that start.
    field = page.locator("#graph-label")
    field.fill("Hub")
    page.locator("#graph-suggest li[role=option]").first.wait_for()
    assert field.get_attribute("aria-expanded") == "true"
    page.keyboard.press("ArrowDown")
    first = page.locator("#graph-suggest li[aria-selected=true]")
    assert first.count() == 1 and field.get_attribute("aria-activedescendant") == first.get_attribute("id")
    chosen = first.inner_text()
    # The Depth stepper: + to the top, then disabled; typing out of range is brought back.
    plus = page.get_by_role("button", name="Increase depth")
    for _ in range(3):  # 2 → 5
        plus.click()
    assert page.locator("#graph-depth").input_value() == "5" and plus.is_disabled()  # not focusable at the limit
    assert page.locator("#graph-depth").get_attribute("aria-valuenow") == "5"
    # A value out of range: the DLS error under the field, and Show Graph waits for a fix.
    page.locator("#graph-depth").fill("9")
    page.locator("#graph-depth").blur()
    assert page.locator("#graph-depth-error").inner_text() == "Enter 1 to 5."
    assert page.locator("#graph-depth").get_attribute("aria-invalid") == "true"
    page.get_by_role("button", name="Decrease depth").click()  # from 9: clamped to 5 first
    assert page.locator("#graph-depth").input_value() == "5"
    page.locator("#graph-depth").fill("9")
    page.locator("#graph-depth").blur()
    url = page.url
    page.get_by_role("button", name="Show Graph").click()
    assert page.url == url and page.evaluate("document.activeElement.id") == "graph-depth"
    page.locator("#graph-depth").fill("5")
    assert page.locator("#graph-depth-error").is_hidden()
    # The clear button empties the start and keeps focus in it.
    keep = field.input_value()
    page.get_by_role("button", name="Clear the start").click()
    assert field.input_value() == "" and page.evaluate("document.activeElement.id") == "graph-label"
    assert page.get_by_role("button", name="Clear the start").is_hidden()
    field.fill(keep)
    # Max entities: a DLS menu, never the platform list.
    page.locator(".choose summary").click()
    page.locator(".choose label", has_text="100").click()
    assert page.locator(".choose summary").inner_text().strip() == "100"
    field.fill(chosen)
    with page.expect_navigation():
        field.press("Enter")
    assert "max=100" in page.url and "depth=5" in page.url
    assert page.locator("#graph-canvas").count() == 1
    assert watch.problems == []
    page.context.close()


def test_no_webgl_opens_the_tables(chromium, site, graph_store):
    page, watch = _page(chromium, 1440)
    page.add_init_script(
        "const g = HTMLCanvasElement.prototype.getContext;"
        "HTMLCanvasElement.prototype.getContext = function (t, ...a) { return /webgl/.test(t) ? null : g.call(this, t, ...a); };"
    )
    page.goto(f"{site}/stores/{graph_store}/graph?label=*")
    page.wait_for_url("**view=table**")
    assert "can't draw the graph" in page.locator(".notice.information").inner_text()
    assert page.locator(".graph-view").count() == 0  # no disabled segment (DLS); the notice says why
    assert watch.problems == []
    page.context.close()


def test_reduced_motion_draws_at_once(chromium, site, graph_store):
    page, watch = _page(chromium, 1440, motion="reduce")
    page.goto(f"{site}/stores/{graph_store}/graph?label=*")
    page.locator("#graph-canvas canvas").first.wait_for()
    assert watch.problems == []
    page.context.close()
