"""Stores in a real browser (M3 step 2, LDR-0048): create, menus and dialogs, delete, import."""

from __future__ import annotations

import uuid

import httpx
import pytest

from tests.db.test_console_browser import ARTIFACTS, _axe, _no_sideways_scroll, _page
from tests.db.test_lightrag_import import build_store

pytestmark = pytest.mark.browser


def _new_store(site: str, **body) -> str:
    name = f"b-{uuid.uuid4().hex[:8]}"
    httpx.post(
        f"{site}/api/v1/stores", json={"name": name, **body}, headers={"X-AILN-Client": "tests"}
    ).raise_for_status()
    return name


def _shot(page, name: str) -> None:
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=ARTIFACTS / f"{name}.png", full_page=True)


def test_create_store_by_keyboard_with_errors_then_success(chromium, site):
    page, watch = _page(chromium, 1440)
    page.goto(site + "/stores/new")
    page.locator("#new-name").fill("Help Center")
    page.keyboard.press("Enter")  # submits the form
    summary = page.locator("#store-form .notice.critical")
    summary.wait_for()
    page.wait_for_function("document.activeElement.classList.contains('notice')")  # focus on the summary
    assert page.locator("#new-name").get_attribute("aria-invalid") == "true"
    assert page.locator("#new-name").input_value() == "Help Center"  # kept
    assert _axe(page) == []
    _shot(page, "store-new-errors-1440-light")
    page.locator("#store-form .notice a").click()  # the summary links to the field
    assert page.evaluate("document.activeElement.id") == "new-name"

    name = f"b-{uuid.uuid4().hex[:8]}"
    page.locator("#new-name").fill(name)
    page.locator("#new-label").fill("Help center")
    with page.expect_navigation():
        page.get_by_role("button", name="Create Store").click()
    notice = page.locator("#notices .notice.success")
    assert f"Store {name} created." in notice.inner_text()
    assert page.locator(".switcher .store").inner_text() == name  # the new store is current
    assert watch.problems == []
    page.context.close()


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_row_menu_and_rename_dialog(chromium, site, scheme):
    name = _new_store(site, label="Old")
    page, watch = _page(chromium, 1440, scheme)
    page.goto(site + "/stores")
    trigger = page.get_by_label(f"Actions for {name}")
    trigger.focus()
    page.keyboard.press("Enter")
    menu = page.locator(f'details.menu-pop:has([aria-label="Actions for {name}"]) .menu')
    assert menu.is_visible() and menu.bounding_box()["width"] == 224  # DLS menu width
    page.keyboard.press("Escape")
    assert (
        not menu.is_visible()
        and page.evaluate("document.activeElement.getAttribute('aria-label')") == f"Actions for {name}"
    )

    trigger.click()
    menu.get_by_role("button", name="Rename Label").click()
    dialog = page.locator(f"#dialog-label-{name}")
    dialog.wait_for()
    assert page.evaluate("document.activeElement.name") == "label"  # focus in the field
    assert _axe(page) == []
    _shot(page, f"dialog-label-1440-{scheme}")
    page.keyboard.press("Escape")
    dialog.wait_for(state="detached")  # closed and removed
    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == f"Actions for {name}"  # focus back

    trigger.click()
    menu.get_by_role("button", name="Rename Label").click()
    dialog.wait_for()
    page.locator(f"#label-{name}").fill("New label")
    with page.expect_navigation():
        dialog.get_by_role("button", name="Save Label").click()
    assert f"Label of {name} changed." in page.locator("#notices").inner_text()
    assert page.locator("tr", has_text=name).locator("td").nth(1).inner_text() == "New label"
    assert watch.problems == []
    page.context.close()


def test_delete_dialog_needs_the_typed_name(chromium, site):
    name = _new_store(site)
    page, watch = _page(chromium, 1440)
    page.goto(site + "/stores")
    page.get_by_label(f"Actions for {name}").click()
    page.get_by_role("button", name="Delete Store").first.click()
    dialog = page.locator(f"#dialog-delete-{name}")
    dialog.wait_for()
    assert "can't be undone" in dialog.inner_text() and dialog.get_attribute("aria-describedby")
    _shot(page, "dialog-delete-1440-light")
    page.locator(f"#delete-{name}").fill("wrong")
    dialog.get_by_role("button", name="Delete Store").click()
    page.locator(f"#delete-{name}-error").wait_for()
    assert dialog.is_visible() and f"Type {name} exactly to confirm." in dialog.inner_text()  # still open
    assert page.locator(f"#delete-{name}").get_attribute("aria-invalid") == "true"
    assert _axe(page) == []
    page.locator(f"#delete-{name}").fill(name)
    with page.expect_navigation():
        page.locator(f"#dialog-delete-{name}").get_by_role("button", name="Delete Store").click()
    assert f"Store {name} deleted." in page.locator("#notices").inner_text()
    assert page.locator("tr", has_text=name).count() == 0
    assert watch.problems == []
    page.context.close()


@pytest.mark.parametrize("width,scheme", [(1440, "light"), (390, "dark")])
def test_import_plan_start_and_follow(chromium, site, tmp_path, width, scheme):
    folder = build_store(tmp_path / "rag", docs=40)
    name = f"b-{uuid.uuid4().hex[:8]}"
    page, watch = _page(chromium, width, scheme)
    page.goto(site + "/stores/import")
    assert _axe(page) == []
    page.get_by_label("Folder").fill(str(folder))
    page.get_by_label("Store name").fill(name)
    page.get_by_role("button", name="Check the Folder").click()
    page.locator(".plan").wait_for()
    start, again = (
        page.get_by_role("button", name="Start Import"),
        page.get_by_role("button", name="Check the Folder Again"),
    )
    if width >= 568:  # wide: the secondary shows before (left of) the primary
        assert again.bounding_box()["x"] < start.bounding_box()["x"]
    else:  # x-small: stacked, the primary on top
        assert start.bounding_box()["y"] < again.bounding_box()["y"]
    page.goto(site + "/stores/import")
    page.get_by_label("Folder").fill(str(folder))
    page.get_by_label("Store name").fill(name)
    page.get_by_role("button", name="Check the Folder").click()
    plan = page.locator(".plan")
    plan.wait_for()
    assert "40 documents into a new store" in plan.inner_text()
    page.wait_for_function("document.activeElement.classList.contains('plan')")  # focus moves to the plan
    assert _axe(page) == [] and _no_sideways_scroll(page)
    _shot(page, f"import-plan-{width}-{scheme}")

    with page.expect_navigation(url=f"**/stores/{name}/runs/import_*"):
        page.get_by_role("button", name="Start Import").click()
    page.locator(".notice.success", has_text="The import finished.").wait_for(timeout=60_000)
    assert page.locator("#run-announce").inner_text() == "The run finished."
    assert page.locator(".segments.complete").count() == 1
    assert page.locator(".tracker-seg").get_attribute("aria-valuetext") == "succeeded"
    assert _axe(page) == [] and _no_sideways_scroll(page)
    _shot(page, f"import-run-{width}-{scheme}")
    assert watch.problems == []
    page.context.close()


def test_import_errors_are_shown_at_the_fields(chromium, site, tmp_path):
    (tmp_path / "empty").mkdir()
    page, watch = _page(chromium, 1440)
    page.goto(site + "/stores/import")
    page.get_by_label("Folder").fill(str(tmp_path / "empty"))
    page.get_by_label("Store name").fill("Bad Name")
    page.get_by_role("button", name="Check the Folder").click()
    page.locator("#import-form .notice.critical").wait_for()
    text = page.locator("#import-form").inner_text()
    assert "Fix 1 problem" in text or "Fix 2 problems" in text
    assert page.locator("#import-store").get_attribute("aria-invalid") == "true"
    assert page.get_by_role("button", name="Start Import").count() == 0  # no start without a plan
    assert _axe(page) == []
    assert watch.problems == []
    page.context.close()


def test_stores_page_on_a_phone(chromium, site):
    _new_store(site, label="A store with a label long enough to wrap on a phone screen without trouble")
    page, watch = _page(chromium, 390)
    page.goto(site + "/stores")
    assert _no_sideways_scroll(page) and _axe(page) == []
    # DLS: at x-small the buttons stack, the primary on top, full width.
    create, imp = page.locator(".page-head .btn.primary"), page.locator(".page-head .btn.secondary")
    assert create.bounding_box()["y"] < imp.bounding_box()["y"]
    assert create.bounding_box()["width"] == imp.bounding_box()["width"]
    first = page.locator("details.menu-pop").first
    first.locator("summary").click()
    box = first.locator(".menu").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= 390  # the menu stays on screen
    _shot(page, "stores-menu-390-light")
    assert watch.problems == []
    page.context.close()


def test_run_page_follows_a_running_import_live(chromium, site, tmp_path, monkeypatch):
    """Each phase made slow so the page is open while it runs: the status block and the
    screen-reader sentence update over SSE, then the final block arrives and the stream closes."""
    import asyncio

    from ailn_graphrag.lightrag_import import runner

    original = runner._Tracker.phase

    async def slow_phase(self, name, total):
        await original(self, name, total)
        await asyncio.sleep(0.6)

    monkeypatch.setattr(runner._Tracker, "phase", slow_phase)
    monkeypatch.setattr(runner, "PROGRESS_EVERY_SEC", 0.0, raising=False)
    folder = build_store(tmp_path / "rag", docs=5)
    name = _new_store(site)
    run_id = httpx.post(
        f"{site}/api/v1/stores/{name}/import", json={"folder": str(folder)}, headers={"X-AILN-Client": "tests"}
    ).json()["run_id"]
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{name}/runs/{run_id}")
    assert page.locator("[sse-connect]").count() == 1
    page.wait_for_function("document.querySelector('#run-announce').textContent.startsWith('Phase')")
    page.wait_for_function("document.querySelector('.phase-names li.current') !== null")
    assert page.locator(".tracker-seg").get_attribute("aria-valuetext").startswith("Phase")
    assert "so far" in page.locator(".run-state").inner_text()
    assert _axe(page) == []
    _shot(page, "import-running-1440-light")
    page.locator(".notice.success", has_text="The import finished.").wait_for(timeout=30_000)
    assert page.locator("#run-announce").inner_text() == "The run finished."
    assert page.locator(".segments.complete").count() == 1
    assert watch.problems == []
    page.context.close()


@pytest.mark.parametrize("width", [1440, 390])
def test_last_rows_menu_is_not_clipped(chromium, site, width):
    _new_store(site)
    page, watch = _page(chromium, width)
    page.goto(site + "/stores")
    page.locator("tbody tr").last.locator("details.menu-pop summary").click()
    menu = page.locator("tbody tr").last.locator("details.menu-pop .menu")
    # Every item is drawn and can be hit: the table's card doesn't clip the menu.
    for item in menu.locator("button, a").all():
        box = item.bounding_box()
        assert box["y"] >= 0 and box["y"] + box["height"] <= page.viewport_size["height"]
        hit = page.evaluate(
            "([x, y, e]) => e.contains(document.elementFromPoint(x, y))",
            [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2, item.element_handle()],
        )
        assert hit, item.inner_text()
    assert watch.problems == []
    page.context.close()
