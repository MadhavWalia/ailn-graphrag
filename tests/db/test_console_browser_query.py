"""Query in a real browser (M3 step 6, LDR-0048)."""

from __future__ import annotations

import time
import uuid

import httpx
import pytest

from tests.db.test_console_browser import ARTIFACTS, _axe, _no_sideways_scroll, _page

pytestmark = pytest.mark.browser
H = {"X-AILN-Client": "tests"}
Q = "How does the CHC handle a Chargeback for the Merchant?"


def _store(site):
    name = f"b-{uuid.uuid4().hex[:8]}"
    httpx.post(f"{site}/api/v1/stores", json={"name": name}, headers=H).raise_for_status()
    texts = [
        {
            "source_id": "help/disputes",
            "text": "The CHC handles every Chargeback for the Merchant.",
            "title": "Disputes",
            "url": "https://example.test/disputes",
        },
        {"source_id": "help/fees", "text": "A Card Fee is paid by the Merchant.", "title": "Fees"},
    ]
    run_id = httpx.post(
        f"{site}/api/v1/stores/{name}/documents/text", json={"texts": texts, "redact": "never"}, headers=H
    ).json()["run_id"]
    while httpx.get(f"{site}/api/v1/runs/{run_id}").json()["status"] == "running":
        time.sleep(0.05)
    return name


def _shot(page, name):
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=ARTIFACTS / f"{name}.png", full_page=True)


@pytest.mark.parametrize("width,scheme", [(1440, "light"), (390, "dark")])
def test_ask_by_keyboard_and_read_the_answer(chromium, site, width, scheme):
    store = _store(site)
    page, watch = _page(chromium, width, scheme)
    page.goto(f"{site}/stores/{store}/query")
    assert _axe(page) == [] and _no_sideways_scroll(page)
    page.locator("#q-question").fill(Q)
    page.keyboard.press("Control+Enter")
    page.locator("#q-after .refs").wait_for(timeout=30_000)
    assert page.locator("#q-stage").inner_text() == "The answer is ready."
    assert page.locator("#q-answer").inner_text().strip()
    assert "Disputes" in page.locator("#q-after").inner_text()
    assert page.locator("#q-answer").get_attribute("aria-busy") == "false"
    assert page.locator("[data-ask]").is_visible() and not page.locator("[data-stop]").is_visible()
    folds = page.locator("#q-evidence details.fold.group")
    assert folds.count() == 7 and all(not folds.nth(i).evaluate("e => e.open") for i in range(folds.count()))
    folds.first.locator("summary").click()
    assert _axe(page) == [] and _no_sideways_scroll(page)
    _shot(page, f"query-answer-{width}-{scheme}")
    # The tab remembers the question.
    assert page.locator("[data-recent-list] button").first.inner_text() == Q
    if width < 1280:  # phones: the answer comes before earlier questions
        assert page.locator("#q-answer-box").bounding_box()["y"] < page.locator("[data-recent]").bounding_box()["y"]
    assert watch.problems == []
    page.context.close()


def test_stop_while_lightrag_works(chromium, site, monkeypatch):
    import asyncio

    from ailn_graphrag.llm import FakeModelClient

    original = FakeModelClient.complete

    async def slow(self, request):
        await asyncio.sleep(3)
        return await original(self, request)

    store = _store(site)
    monkeypatch.setattr(FakeModelClient, "complete", slow)
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{store}/query")
    page.locator("#q-question").fill(Q)
    page.get_by_role("button", name="Get Answer").click()
    stop = page.locator("[data-stop]")
    stop.wait_for()
    assert page.evaluate("document.activeElement.dataset.stop") is not None  # focus on Stop
    page.locator("#q-stage", has_text="Extracting keywords").wait_for()
    stop.click()
    page.locator("#q-problem .notice", has_text="You stopped the answer.").wait_for()
    assert page.locator("[data-ask]").is_visible() and not stop.is_visible()
    assert watch.problems == []
    page.context.close()


def test_outputs_errors_and_parameters(chromium, site):
    store = _store(site)
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{store}/query")
    # Nothing asked: the error is shown at the question and the summary takes focus.
    page.get_by_role("button", name="Get Answer").click()
    page.locator("#query-errors .notice").wait_for()
    assert page.locator("#q-question").get_attribute("aria-invalid") == "true"
    assert page.locator("#q-question-error").inner_text() == "Enter a question."
    assert _axe(page) == []

    # Each output names the primary for itself.
    page.locator(".segmented label", has_text="Retrieval").click()
    assert page.locator("[data-ask]").inner_text() == "Retrieve Evidence"
    page.locator("#q-question").fill(Q)
    page.locator("[data-ask]").click()
    page.locator("#q-result .evidence").wait_for()
    assert page.locator("#q-result details.fold.group[open]").count() == 2
    page.locator(".segmented label", has_text="Context").click()
    page.locator("[data-ask]").click()
    page.locator("#q-result pre.prompt-text").wait_for()

    # A wrong parameter opens the parameters and says what's wrong; values are kept per browser.
    page.locator("#q-params summary").click()
    page.locator("#q-top_k").fill("0")
    page.locator("[data-ask]").click()
    page.locator("#q-top_k-error").wait_for()
    assert "from 1 to 200" in page.locator("#q-top_k-error").inner_text()
    page.locator("#q-top_k").fill("12")
    page.reload()
    assert page.locator("#q-top_k").input_value() == "12" and page.locator("#q-params").evaluate("e => e.open")
    page.get_by_role("button", name="Reset Parameters").click()
    assert page.locator("#q-top_k").input_value() == ""
    page.reload()
    assert page.locator("#q-top_k").input_value() == ""
    assert watch.problems == []
    page.context.close()


def test_keywords_again_and_copy(chromium, site):
    store = _store(site)
    page, watch = _page(chromium, 1440)
    page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=site)
    page.goto(f"{site}/stores/{store}/query")
    page.locator("#q-question").fill(Q)
    page.get_by_role("button", name="Get Answer").click()
    page.locator("#q-after .refs").wait_for(timeout=30_000)
    page.get_by_role("button", name="Copy Answer").click()
    page.locator("#q-copied", has_text="Answer copied.").wait_for()
    assert page.evaluate("navigator.clipboard.readText()").strip() == page.locator("#q-answer").inner_text().strip()
    page.locator("summary", has_text="Copy as API Call").click()
    page.get_by_role("button", name="curl").click()
    curl = page.evaluate("navigator.clipboard.readText()")
    assert (
        curl.startswith("curl -s -X POST http://127.0.0.1:")
        and f"/stores/{store}/query/answer" in curl
        and "X-AILN-Client" in curl
    )

    page.locator("#q-evidence details.fold.group").first.locator("summary").click()
    page.get_by_role("button", name="Ask Again With These Keywords").click()
    page.locator("#q-after .refs").wait_for(timeout=30_000)
    assert page.locator("#q-hl_keywords").input_value() and page.locator("#q-params").evaluate("e => e.open")
    assert watch.problems == []
    page.context.close()
