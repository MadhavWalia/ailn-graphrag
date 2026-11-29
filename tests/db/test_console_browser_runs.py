"""Runs in a real browser (M3 step 4, LDR-0048): the list, a run's page live, cancel, retries."""

from __future__ import annotations

import time
import uuid

import httpx
import pytest

from tests.db.test_console_browser import ARTIFACTS, _axe, _no_sideways_scroll, _page

pytestmark = pytest.mark.browser
H = {"X-AILN-Client": "tests"}


def _store(site):
    name = f"b-{uuid.uuid4().hex[:8]}"
    httpx.post(f"{site}/api/v1/stores", json={"name": name}, headers=H).raise_for_status()
    return name


def _ingest(site, store, texts, wait=True):
    run_id = httpx.post(
        f"{site}/api/v1/stores/{store}/documents/text",
        json={"texts": [{"source_id": s, "text": t} for s, t in texts], "redact": "never"},
        headers=H,
    ).json()["run_id"]
    while wait and httpx.get(f"{site}/api/v1/runs/{run_id}").json()["status"] == "running":
        time.sleep(0.05)
    return run_id


def _shot(page, name):
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=ARTIFACTS / f"{name}.png", full_page=True)


@pytest.mark.parametrize("width,scheme", [(1440, "light"), (390, "dark")])
def test_runs_list_views_and_pages(chromium, site, width, scheme):
    store = _store(site)
    for i in range(12):
        _ingest(site, store, [(f"d{i}", f"The CHC handles case {i}." if i != 3 else "TOOLONG the CHC.")])
    page, watch = _page(chromium, width, scheme)
    page.goto(f"{site}/stores/{store}/runs?per=10")
    assert page.locator("tbody tr").count() == 10 and "Runs 1–10 of 12" in page.locator(".pager").inner_text()
    assert _axe(page) == [] and _no_sideways_scroll(page)
    # The pager's buttons sit on one line.
    tops = page.eval_on_selector_all(
        ".pager-controls > a, .pager-controls > span[aria-disabled]",
        "es => es.filter(e => getComputedStyle(e).display !== 'none').map(e => Math.round(e.getBoundingClientRect().top))",
    )
    assert len(set(tops)) == 1, tops
    if width < 800:  # labelled blocks: a cell's parts stay right of its label
        label_right = (
            page.eval_on_selector("td[data-label='Outcome']", "e => e.getBoundingClientRect().left") + 8 * 16 * 0.875
        )
        bad = page.locator("td[data-label='Outcome'] .text-critical")
        if bad.count():
            assert bad.first.bounding_box()["x"] >= label_right - 1
        badge = page.locator("td[data-label='Kind'] .badge").first.bounding_box()
        assert badge["width"] < 120  # the badge hugs its word
    _shot(page, f"runs-{width}-{scheme}")
    with page.expect_navigation():
        page.get_by_role("link", name="Next page").click()
    assert "Runs 11–12 of 12" in page.locator(".pager").inner_text()
    # The per-page choice is a DLS Menu (no platform list): it opens fully on screen, the current
    # option is ticked, and an option loads its page.
    page.locator(".per-page summary").click()
    menu = page.locator(".per-page .pick-menu")
    box = menu.bounding_box()
    assert box["y"] >= 0 and box["y"] + box["height"] <= page.viewport_size["height"]
    assert menu.locator("a[aria-current]").inner_text().strip() == "10"
    with page.expect_navigation():
        menu.get_by_role("link", name="25").click()
    assert page.locator("tbody tr").count() == 12 and "per=25" in page.url
    # By keyboard: Down on the page choice opens it at the current page; Down, Enter go to the next.
    page.goto(f"{site}/stores/{store}/runs?per=10")
    page.locator(".page-select summary").focus()
    page.keyboard.press("ArrowDown")
    assert page.evaluate("document.activeElement.getAttribute('aria-current')") == "true"
    page.keyboard.press("ArrowDown")
    with page.expect_navigation():
        page.keyboard.press("Enter")
    assert "page=2" in page.url and _axe(page) == []
    with page.expect_navigation():
        page.get_by_role("link", name="Failed").click()
    assert page.locator("tbody tr").count() == 1 and "view=failed" in page.url
    page.go_back()
    assert page.locator("tbody tr").count() >= 2  # Back restores the view
    assert watch.problems == []
    page.context.close()


def test_run_page_filter_and_retry(chromium, site):
    store = _store(site)
    run_id = _ingest(
        site, store, [("a", "The CHC handles a Chargeback."), ("long", "TOOLONG the CHC."), ("blk", "BLOCKME the CHC.")]
    )
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{store}/runs/{run_id}")
    assert page.locator("#documents tbody tr").count() == 3
    assert _axe(page) == []
    _shot(page, "run-detail-1440-light")
    with page.expect_navigation():
        page.locator("#documents label", has_text="Failed").click()  # applies on change
    assert "status=failed" in page.url and page.locator("#documents tbody tr").count() == 1
    assert page.locator('#documents input[value="failed"]').is_checked()
    with page.expect_navigation(url=f"**/stores/{store}/runs/*"):
        page.get_by_role("button", name="Retry Failed Documents").click()
    assert run_id not in page.url
    assert watch.problems == []
    page.context.close()


def _slow_model(monkeypatch, seconds=0.4):
    import asyncio

    from ailn_graphrag.llm import FakeModelClient

    original = FakeModelClient.complete

    async def slow(self, request):
        await asyncio.sleep(seconds)
        return await original(self, request)

    monkeypatch.setattr(FakeModelClient, "complete", slow)


def test_cancel_a_waiting_run_from_its_page(chromium, site, monkeypatch):
    _slow_model(monkeypatch)
    store = _store(site)
    blocker = _ingest(site, store, [(f"x{i}", f"The CHC handles case {i}.") for i in range(3)], wait=False)
    waiting = _ingest(site, store, [("w", "The CHC.")], wait=False)  # waits for the store
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{store}/runs/{waiting}")
    page.locator("[data-cancel-run]").click()
    dialog = page.locator("#dialog-cancel")
    dialog.wait_for()
    assert page.evaluate("document.activeElement.textContent.trim()") == "Keep Running"  # the safe choice
    assert _axe(page) == []
    _shot(page, "run-cancel-dialog-1440-light")
    page.keyboard.press("Escape")
    dialog.wait_for(state="detached")
    page.locator("[data-cancel-run]").click()
    dialog.wait_for()
    with page.expect_navigation():
        dialog.get_by_role("button", name="Cancel Run").click()
    assert "Cancel requested." in page.locator("#notices").inner_text()
    page.locator("#run-status .pill", has_text="cancelled").wait_for(timeout=30_000)  # live, if not at once
    assert page.locator("[data-cancel-run]").count() == 0
    while httpx.get(f"{site}/api/v1/runs/{blocker}").json()["status"] == "running":
        time.sleep(0.1)
    assert watch.problems == []
    page.context.close()


def test_live_log_and_list_refresh(chromium, site, monkeypatch):
    """A slow model so the run lasts: the run page's log grows over SSE and the Runs list
    refreshes itself until the run ends."""
    _slow_model(monkeypatch)
    store = _store(site)
    run_id = _ingest(
        site, store, [(f"s{i}", f"The CHC handles case {i} for the Merchant.") for i in range(4)], wait=False
    )
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{store}/runs/{run_id}")
    log = page.locator("#run-log")
    for _ in range(100):
        if log.inner_text().count("\n") >= 2:
            break
        page.wait_for_timeout(200)
    assert log.inner_text().count("\n") >= 2  # lines arrived live
    assert _axe(page) == []
    _shot(page, "run-live-1440-light")
    page.locator("#run-status .notice").wait_for(timeout=90_000)
    assert log.get_attribute("data-finished") == "true"
    assert page.locator("[data-cancel-run]").count() == 0

    second = _ingest(site, store, [(f"t{i}", f"The Merchant pays fee {i}.") for i in range(3)], wait=False)
    page.goto(f"{site}/stores/{store}/runs")
    assert page.locator("tr", has=page.locator(f'a[href$="{second}"]')).locator(".pill").inner_text() == "running"
    for _ in range(60):  # refreshed every 5 s while runs are going
        if page.locator("tr", has=page.locator(f'a[href$="{second}"]')).locator(".pill").inner_text() != "running":
            break
        page.wait_for_timeout(500)
    assert page.locator("tr", has=page.locator(f'a[href$="{second}"]')).locator(".pill").inner_text() == "succeeded"
    assert watch.problems == []
    page.context.close()


@pytest.mark.parametrize("width,scheme", [(1440, "light"), (390, "dark")])
def test_delete_failed_runs(chromium, site, width, scheme):
    store = _store(site)
    _ingest(site, store, [("ok", "The CHC handles a Chargeback.")])
    one = _ingest(site, store, [("long1", "TOOLONG the CHC.")])
    _ingest(site, store, [("long2", "TOOLONG the Merchant.")])
    page, watch = _page(chromium, width, scheme)
    # One run, from its own page.
    page.goto(f"{site}/stores/{store}/runs/{one}")
    page.get_by_role("button", name="Delete This Run").click()
    dialog = page.get_by_role("dialog", name="Delete this run?")
    dialog.wait_for()
    assert dialog.get_by_role("button", name="Cancel").evaluate("b => b === document.activeElement")
    assert _axe(page) == []
    _shot(page, f"run-delete-{width}-{scheme}")
    with page.expect_navigation():
        dialog.get_by_role("button", name="Delete Run").click()
    assert "Run deleted." in page.locator("#notices").inner_text()
    # The rest, from the Failed tab.
    page.get_by_role("button", name="Delete 1 Failed Run").click()
    dialog = page.get_by_role("dialog", name="Delete 1 failed run?")
    dialog.wait_for()
    assert _axe(page) == [] and _no_sideways_scroll(page)
    _shot(page, f"runs-delete-failed-{width}-{scheme}")
    with page.expect_navigation():
        dialog.get_by_role("button", name="Delete 1 Run").click()
    assert "Deleted 1 failed run." in page.locator("#notices").inner_text()
    page.get_by_role("heading", name="No failed runs").wait_for()
    assert _axe(page) == [] and _no_sideways_scroll(page)
    assert watch.problems == []
    page.context.close()
