"""The M3 loop by keyboard alone (step 7): create a store, ingest a text, follow the run, open the
document, ask a question. Every control is reached with Tab (proving it is in the tab order) and
used with Enter, Space or the arrow keys; the mouse is never used."""

from __future__ import annotations

import uuid

import pytest

from tests.db.test_console_browser import _axe, _page

pytestmark = pytest.mark.browser


def tab_to(page, locator, limit: int = 80) -> None:
    """Press Tab until ``locator`` has focus; fail if it never does."""
    target = locator.element_handle()
    for _ in range(limit):
        page.keyboard.press("Tab")
        if page.evaluate("t => document.activeElement === t", target):
            return
    raise AssertionError(f"Tab never reached {locator}")


def test_ingest_inspect_query_by_keyboard(chromium, site):
    page, watch = _page(chromium, 1440)
    name = f"k-{uuid.uuid4().hex[:8]}"

    # 1. Create a store.
    page.goto(f"{site}/stores/new")
    tab_to(page, page.locator("#new-name"))
    page.keyboard.type(name)
    with page.expect_navigation(url=f"**/stores/{name}/overview"):
        page.keyboard.press("Enter")  # Enter in a field sends its form
    assert f"Store {name} created." in page.locator("#notices").inner_text()

    # 2. From the empty store to Ingest, Text mode, plan, start.
    with page.expect_navigation(url=f"**/stores/{name}/ingest"):
        tab_to(page, page.get_by_role("link", name="Ingest Documents").last)
        page.keyboard.press("Enter")
    tab_to(page, page.get_by_role("radio", name="Files", exact=True))
    page.keyboard.press("ArrowRight")  # Text
    tab_to(page, page.locator("#text-source_id"))
    page.keyboard.type("help/disputes")
    tab_to(page, page.locator("#text-text"))
    page.keyboard.type("The CHC handles every Chargeback for the Merchant.")
    # A radio group is one Tab stop, at its checked option; the arrows move the choice.
    tab_to(page, page.locator('#text-form input[name="redact"]:checked'))
    for _ in range(3):
        if page.locator("#text-redact-never").is_checked():
            break
        page.keyboard.press("ArrowDown")
    assert page.locator("#text-redact-never").is_checked()
    tab_to(page, page.get_by_role("button", name="Check What Will Happen"))
    page.keyboard.press("Enter")
    page.locator("#text-form .plan").wait_for()
    with page.expect_navigation(url=f"**/stores/{name}/runs/*"):
        tab_to(page, page.get_by_role("button", name="Start Ingest"))
        page.keyboard.press("Enter")

    # 3. The run finishes; open its document.
    page.locator("#run-status .notice.success").wait_for(timeout=60_000)
    with page.expect_navigation(url=f"**/stores/{name}/documents/doc-*"):
        tab_to(page, page.locator("#documents tbody a").first)
        page.keyboard.press("Enter")
    tab_to(page, page.locator("details.fold.group summary", has_text="Chunks"))
    page.keyboard.press("Enter")
    tab_to(page, page.locator("details.chunk-fold summary").first)  # each chunk is its own accordion
    page.keyboard.press("Enter")
    page.locator(".chunk-text").first.wait_for()
    assert "every Chargeback" in page.locator(".chunk-text").first.inner_text()

    # 4. Ask about it.
    with page.expect_navigation(url=f"**/stores/{name}/query"):
        tab_to(page, page.get_by_role("link", name="Query"))
        page.keyboard.press("Enter")
    tab_to(page, page.locator("#q-question"))
    page.keyboard.type("How does the CHC handle a Chargeback?")
    page.keyboard.press("Enter")  # Enter asks
    turn = page.locator("#thread .turn").last
    turn.locator("[data-after] .refs").wait_for(timeout=30_000)
    assert turn.locator("[data-after] .refs li").count() >= 1  # the answer cites the ingested document
    assert page.evaluate("document.activeElement.id") == "q-question"  # focus stays in the composer
    # The Mode menu: a Tab stop that opens to radios; the arrows choose and Enter closes it.
    tab_to(page, page.locator('[data-choice="mode"] summary'))
    page.keyboard.press("Enter")
    page.keyboard.press("Tab")
    page.keyboard.press("ArrowDown")  # Hybrid
    page.keyboard.press("Enter")
    assert page.locator('input[name="mode"]:checked').input_value() == "hybrid"
    assert page.locator('[data-choice="mode"] summary').inner_text().strip() == "Mode: Hybrid"
    assert not page.locator('[data-choice="mode"]').evaluate("e => e.open")
    tab_to(page, turn.locator(".evidence-fold > summary"))
    page.keyboard.press("Enter")
    tab_to(page, turn.locator("details.fold.group summary").first)
    page.keyboard.press("Enter")
    assert turn.locator("details.fold.group").first.evaluate("e => e.open")
    assert _axe(page) == []

    # 5. Look at what it learned: the Graph, whole, by keyboard alone.
    with page.expect_navigation(url=f"**/stores/{name}/graph"):
        tab_to(page, page.get_by_role("link", name="Graph", exact=True))
        page.keyboard.press("Enter")
    with page.expect_navigation(url=f"**/stores/{name}/graph?*"):
        tab_to(page, page.get_by_role("link", name="Show the Whole Graph"))
        page.keyboard.press("Enter")
    tab_to(page, page.locator("#graph-canvas"))
    page.locator("#graph-canvas canvas").first.wait_for()
    page.keyboard.press("ArrowRight")
    page.locator("#graph-panel .panel-name").wait_for()
    page.keyboard.press("Enter")  # to the details
    assert page.evaluate("document.activeElement.id") == "graph-panel"
    assert _axe(page) == []
    assert watch.problems == []
    page.context.close()
