"""Documents in a real browser (M3 step 5, LDR-0048)."""

from __future__ import annotations

import time
import uuid

import httpx
import pytest

from tests.db.test_console_browser import ARTIFACTS, _axe, _no_sideways_scroll, _page

pytestmark = pytest.mark.browser
H = {"X-AILN-Client": "tests"}


def _loaded(site, extra=0):
    store = f"b-{uuid.uuid4().hex[:8]}"
    httpx.post(f"{site}/api/v1/stores", json={"name": store}, headers=H).raise_for_status()
    texts = [
        {
            "source_id": "help/disputes",
            "text": "The CHC handles every Chargeback for the Merchant.",
            "title": "Disputes",
            "url": "https://example.test/disputes",
        },
        {"source_id": "help/long", "text": "TOOLONG the Merchant.", "title": "Long one"},
        {"source_id": "help/blocked", "text": "BLOCKME the CHC and a Card Dispute.", "title": "Blocked"},
    ] + [
        {"source_id": f"help/extra-{i}", "text": f"The Merchant pays fee number {i}.", "title": f"Fee {i}"}
        for i in range(extra)
    ]
    run_id = httpx.post(
        f"{site}/api/v1/stores/{store}/documents/text", json={"texts": texts, "redact": "never"}, headers=H
    ).json()["run_id"]
    while (report := httpx.get(f"{site}/api/v1/runs/{run_id}").json())["status"] == "running":
        time.sleep(0.05)
    return store, {d["name"].split("-")[0]: d["doc_id"] for d in report["documents"]}


def _shot(page, name):
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=ARTIFACTS / f"{name}.png", full_page=True)


@pytest.mark.parametrize("width,scheme", [(1440, "light"), (390, "dark")])
def test_list_filter_search_sort(chromium, site, width, scheme):
    store, _ids = _loaded(site)
    page, watch = _page(chromium, width, scheme)
    page.goto(f"{site}/stores/{store}/documents")
    assert page.locator("#doc-results tbody tr").count() == 3
    assert _axe(page) == [] and _no_sideways_scroll(page)
    _shot(page, f"documents-{width}-{scheme}")

    # Status: a DLS Multi Select, applied when its panel closes (keyboard: Enter, Space, Escape).
    page.locator("details[data-ms] > summary").focus()
    page.keyboard.press("Enter")
    page.locator('details[data-ms] input[value="failed"]').check()
    assert page.locator("[data-ms-value]").inner_text() == "Failed"
    page.keyboard.press("Escape")
    page.wait_for_url("**status=failed**")
    page.locator("#doc-results tbody tr").first.wait_for()
    for _ in range(50):
        if page.locator("#doc-results tbody tr").count() == 1:
            break
        page.wait_for_timeout(100)
    assert page.locator("#doc-results tbody tr").count() == 1
    assert page.locator(".chips").get_by_label("Remove the filter Failed").is_visible()
    with page.expect_navigation():
        page.locator(".chips").get_by_label("Remove the filter Failed").click()
    assert page.locator("#doc-results tbody tr").count() == 3

    # Search updates as you type; focus stays in the field.
    page.locator("#doc-search").fill("disput")
    page.wait_for_url("**q=disput**")
    for _ in range(50):
        if page.locator("#doc-results tbody tr").count() == 1:
            break
        page.wait_for_timeout(100)
    assert page.locator("#doc-results tbody tr").count() == 1
    assert page.evaluate("document.activeElement.id") == "doc-search"
    page.go_back()  # Back restores the unfiltered list
    page.locator("#doc-results").wait_for()

    with page.expect_navigation():
        page.goto(f"{site}/stores/{store}/documents")
    if width >= 800:
        with page.expect_navigation():
            page.get_by_role("link", name="Name").click()
        assert page.locator("th[aria-sort]").inner_text().startswith("Name") and "sort=name" in page.url
    assert watch.problems == []
    page.context.close()


def test_select_and_delete(chromium, site):
    store, ids = _loaded(site)
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{store}/documents")
    delete = page.get_by_role("button", name="Delete Selected")
    assert delete.get_attribute("aria-disabled") == "true"  # until something is selected
    page.locator('label[for="select-page"]').click()
    assert (
        page.locator("[data-selected-count]").inner_text() == "3 selected"
        and delete.get_attribute("aria-disabled") == "false"
    )
    # Each checkbox cell is a table cell as tall as its row, so a selected row's tint fills it
    # (a pager rule once made td.pick an inline block, which stopped short of a two-line row).
    cells = page.eval_on_selector_all(
        "#doc-results tbody tr",
        """rows => rows.map(r => { const c = r.querySelector('td.pick');
             return [getComputedStyle(c).display, Math.round(c.getBoundingClientRect().height), Math.round(r.getBoundingClientRect().height)]; })""",
    )
    assert all(d == "table-cell" and abs(h - rh) <= 1 for d, h, rh in cells), cells
    page.locator(f'input[name="ids"][value="{ids["disputes"]}"]').uncheck()
    page.locator(f'input[name="ids"][value="{ids["long"]}"]').uncheck()
    assert page.locator("#select-page").evaluate("e => e.indeterminate")
    delete.click()
    dialog = page.locator("#dialog-delete-docs")
    dialog.wait_for()
    assert (
        "Delete 1 document?" in dialog.inner_text()
        and page.evaluate("document.activeElement.textContent.trim()") == "Cancel"
    )
    assert _axe(page) == []
    _shot(page, "documents-delete-1440-light")
    with page.expect_navigation():
        dialog.get_by_role("button", name="Delete Document").click()
    assert "1 document deleted." in page.locator("#notices").inner_text()
    assert page.locator("#doc-results tbody tr").count() == 2
    assert watch.problems == []
    page.context.close()


@pytest.mark.parametrize("width,scheme", [(1440, "light"), (390, "dark")])
def test_document_page(chromium, site, width, scheme):
    store, ids = _loaded(site)
    page, watch = _page(chromium, width, scheme)
    page.goto(f"{site}/stores/{store}/documents/{ids['disputes']}")
    chunks = page.locator("details.fold.group", has_text="Chunks")
    chunks.locator("summary").first.click()
    first = chunks.locator("details.chunk-fold").first
    first.wait_for()
    assert first.get_attribute("open") is None  # each chunk starts closed, its preview showing
    assert "every Chargeback" in first.locator(".chunk-preview").inner_text()
    first.locator("summary").click()
    first.locator(".chunk-text").wait_for()
    assert "every Chargeback" in first.locator(".chunk-text").inner_text()
    # Status across the top, About below it, both the full width; the steps on one row from 568 px.
    boxes = page.eval_on_selector_all(".doc-layout > .panel", "els => els.map(e => e.getBoundingClientRect().toJSON())")
    assert abs(boxes[0]["width"] - boxes[1]["width"]) < 1 and boxes[0]["bottom"] <= boxes[1]["top"]
    tops = page.eval_on_selector_all(
        ".tracker.horizontal li", "els => els.map(e => Math.round(e.getBoundingClientRect().top))"
    )
    assert len(set(tops)) == (1 if width >= 568 else len(tops))
    text = page.locator("details.fold.group", has_text="Full text")
    text.locator("summary").click()
    text.locator(".full-text").wait_for()
    assert _axe(page) == [] and _no_sideways_scroll(page)
    _shot(page, f"document-{width}-{scheme}")

    page.goto(f"{site}/stores/{store}/documents/{ids['long']}")
    assert "Why it failed" in page.locator(".failure").inner_text()
    status, about = (
        page.locator(sel).bounding_box() for sel in (".doc-layout > .timeline", ".doc-layout > .panel:not(.timeline)")
    )
    assert status["y"] + status["height"] <= about["y"] and abs(status["width"] - about["width"]) < 1  # stacked
    assert page.locator(".tracker li.failed").count() == 1
    assert _axe(page) == [] and _no_sideways_scroll(page)
    _shot(page, f"document-failed-{width}-{scheme}")
    with page.expect_navigation(url=f"**/stores/{store}/runs/*"):
        page.locator(".failure").get_by_role("button", name="Retry Redacted").click()
    assert watch.problems == []
    page.context.close()


def test_run_page_links_its_documents(chromium, site):
    store, _ids = _loaded(site)
    runs = httpx.get(f"{site}/api/v1/stores/{store}/runs").json()
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{store}/runs/{runs[0]['run_id']}")
    with page.expect_navigation(url="**/documents/doc-*"):
        page.locator("#documents tbody a").first.click()
    assert page.locator("h1").inner_text()
    assert watch.problems == []
    page.context.close()
