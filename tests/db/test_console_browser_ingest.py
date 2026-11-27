"""Ingest in a real browser (M3 step 3, LDR-0048): files, folders, drops, plans, Text."""

from __future__ import annotations

import uuid

import httpx
import pytest

from tests.db.test_console_browser import ARTIFACTS, _axe, _no_sideways_scroll, _page

pytestmark = pytest.mark.browser


def _store(site: str) -> str:
    name = f"b-{uuid.uuid4().hex[:8]}"
    httpx.post(f"{site}/api/v1/stores", json={"name": name}, headers={"X-AILN-Client": "tests"}).raise_for_status()
    return name


def _files(tmp_path):
    folder = tmp_path / "articles"
    (folder / "sub").mkdir(parents=True)
    (folder / "disputes.md").write_text("# Disputes\n\nThe CHC handles every Chargeback for the Merchant.\n")
    (folder / "sub" / "fees.md").write_text("# Fees\n\nA Card Fee is paid by the Merchant.\n")
    (folder / "tool.exe").write_bytes(b"MZ")
    return folder


def _shot(page, name):
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=ARTIFACTS / f"{name}.png", full_page=True)


@pytest.mark.parametrize("width,scheme", [(1440, "light"), (390, "dark")])
def test_files_choose_remove_plan_start(chromium, site, tmp_path, width, scheme):
    store = _store(site)
    folder = _files(tmp_path)
    page, watch = _page(chromium, width, scheme)
    page.goto(f"{site}/stores/{store}/ingest")
    assert _axe(page) == []
    page.locator("[data-pick-files]").set_input_files(
        [folder / "disputes.md", folder / "tool.exe", folder / "sub" / "fees.md"]
    )
    rows = page.locator("[data-file-rows] tr")
    assert rows.count() == 3
    assert "1 LightRAG can't read will be skipped" in page.locator("[data-files-summary]").inner_text()
    assert "can't read it" in rows.nth(1).inner_text()
    # Remove one by keyboard; focus stays in the list.
    page.get_by_label("Remove fees.md").focus()
    page.keyboard.press("Enter")
    assert rows.count() == 2 and page.evaluate("document.activeElement.dataset.remove") is not None
    assert _axe(page) == [] and _no_sideways_scroll(page)
    assert not page.locator("[data-upload-progress]").is_visible()  # only while uploading
    # A radio's hint sits under its label, not beside it.
    label = page.locator('label[for="files-redact-always"]')
    hint = page.locator("#files-redact-always-hint")
    assert hint.bounding_box()["y"] > label.locator("span").first.bounding_box()["y"] + 10
    assert page.get_by_label("Remove disputes.md").evaluate("e => getComputedStyle(e).borderTopWidth") == "0px"
    _shot(page, f"ingest-files-{width}-{scheme}")

    page.locator('label[for="files-redact-never"]').click()
    page.get_by_role("button", name="Check What Will Happen").click()
    plan = page.locator("#files-plan .plan")
    plan.wait_for()
    page.wait_for_function("document.activeElement.classList.contains('plan')")
    assert "2 documents into" in plan.inner_text() and "1 to extract" in plan.inner_text()
    assert "LightRAG can't read" in plan.inner_text()  # names keep their case
    assert not page.locator("[data-upload-progress]").is_visible()
    assert _axe(page) == [] and _no_sideways_scroll(page)
    _shot(page, f"ingest-plan-{width}-{scheme}")

    with page.expect_navigation(url=f"**/stores/{store}/runs/*"):
        plan.get_by_role("button", name="Start Ingest").click()
    page.locator("#run-status .notice").wait_for(timeout=60_000)
    assert "done." in page.locator("#run-status .notice").inner_text()
    assert _axe(page) == []
    _shot(page, f"ingest-run-{width}-{scheme}")
    assert watch.problems == []
    page.context.close()


def test_choose_folder_keeps_paths(chromium, site, tmp_path):
    store = _store(site)
    folder = _files(tmp_path)
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{store}/ingest")
    page.locator("[data-pick-folder]").set_input_files(folder)
    names = page.locator("[data-file-rows] td[data-label='Name']").all_inner_texts()
    assert sorted(names) == ["disputes.md", "sub/fees.md", "tool.exe"]  # paths inside the folder
    page.locator('label[for="files-redact-never"]').click()
    page.get_by_role("button", name="Check What Will Happen").click()
    page.locator("#files-plan .plan").wait_for()
    assert "sub/fees.md" in page.locator("#files-plan").inner_text()
    # Changing the redaction policy makes the plan stale: it goes.
    page.locator('label[for="files-redact-on-block"]').click()
    assert page.locator("#files-plan .plan").count() == 0
    assert watch.problems == []
    page.context.close()


def test_drop_files(chromium, site):
    store = _store(site)
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{store}/ingest")
    page.evaluate(
        """() => {
          const dt = new DataTransfer();
          dt.items.add(new File(['The CHC handles a Chargeback.'], 'dropped.md', {type: 'text/markdown'}));
          const zone = document.querySelector('[data-drop]');
          zone.dispatchEvent(new DragEvent('dragover', {dataTransfer: dt, bubbles: true, cancelable: true}));
          zone.dispatchEvent(new DragEvent('drop', {dataTransfer: dt, bubbles: true, cancelable: true}));
        }"""
    )
    page.wait_for_function("document.querySelectorAll('[data-file-rows] tr').length === 1")
    assert page.locator("[data-file-rows]").inner_text().startswith("dropped.md")
    assert watch.problems == []
    page.context.close()


def test_no_files_and_split_button_menu(chromium, site):
    store = _store(site)
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{store}/ingest")
    page.get_by_role("button", name="Check What Will Happen").click()
    page.locator("#files-plan .notice.critical").wait_for()
    assert "Choose at least one file" in page.locator("#files-plan").inner_text()
    more = page.get_by_label("More ways to choose files")
    more.click()
    menu = page.locator(".split-more .menu")
    assert menu.is_visible() and menu.get_by_role("button", name="Choose Folder").is_visible()
    page.keyboard.press("Escape")
    assert not menu.is_visible()
    assert watch.problems == []
    page.context.close()


def test_mode_switch_is_kept_in_the_url(chromium, site):
    store = _store(site)
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{store}/ingest")
    page.get_by_role("radio", name="Files", exact=True).focus()
    page.keyboard.press("ArrowRight")  # radiogroup: arrows move the choice
    assert page.locator("#text-form").is_visible() and not page.locator("#files-form").is_visible()
    assert page.url.endswith("?mode=text")
    page.reload()
    assert page.locator("#text-form").is_visible()
    assert watch.problems == []
    page.context.close()


def test_text_plan_errors_then_start(chromium, site):
    store = _store(site)
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{store}/ingest?mode=text")
    page.get_by_role("button", name="Check What Will Happen").click()
    page.locator("#text-form .notice.critical").wait_for()
    page.wait_for_function("document.activeElement.classList.contains('notice')")
    assert page.locator("#text-source_id").get_attribute("aria-invalid") == "true"
    assert _axe(page) == []
    page.locator("#text-source_id").fill("help/disputes")
    page.locator("#text-title").fill("Disputes")
    page.locator("#text-text").fill("The CHC handles every Chargeback.")
    page.locator('label[for="text-redact-never"]').click()
    page.get_by_role("button", name="Check What Will Happen").click()
    page.locator("#text-form .plan").wait_for()
    assert "help/disputes: new." in page.locator("#text-form .plan").inner_text()
    _shot(page, "ingest-text-plan-1440-light")
    with page.expect_navigation(url=f"**/stores/{store}/runs/*"):
        page.get_by_role("button", name="Start Ingest").click()
    page.locator("#run-status .notice.success").wait_for(timeout=60_000)
    # The finished run's tab title no longer says it is running; names keep their case.
    for _ in range(100):  # polled from here: the page's CSP rightly refuses Playwright's eval
        if not page.title().startswith("("):
            break
        page.wait_for_timeout(100)
    assert page.title().startswith("Help/disputes")
    assert watch.problems == []
    page.context.close()
