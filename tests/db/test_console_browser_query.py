"""Query in a real browser: a conversation of turns with a composer docked at the bottom (M3 step 6,
LDR-0048; revamped after the critique, LDR-0050)."""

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


def _ask(page, question=Q):
    n = page.locator("#thread .turn").count()
    page.locator("#q-question").fill(question)
    page.keyboard.press("Enter")
    turn = page.locator("#thread .turn").nth(n)  # this turn, however many follow
    turn.locator("[data-actions]:not([hidden]), [data-problem] .notice, [data-result] > *").first.wait_for(
        timeout=30_000
    )
    return turn


def _choose(page, menu, option):
    page.locator(f'[data-choice="{menu}"] summary').click()
    page.locator(f'[data-choice="{menu}"] label', has_text=option).click()


@pytest.mark.parametrize("width,scheme", [(1440, "light"), (390, "dark")])
def test_a_conversation(chromium, site, width, scheme):
    store = _store(site)
    page, watch = _page(chromium, width, scheme)
    page.goto(f"{site}/stores/{store}/query")
    # Empty: what to ask and what the modes do; no New Conversation yet, no follow-up switch.
    assert page.locator("[data-empty]").is_visible() and "Bypass" in page.locator(".mode-guide").inner_text()
    assert not page.locator("[data-new-conversation]").is_visible() and not page.locator("#q-follow").is_visible()
    # The composer is at the bottom of the window from the start, and the chat fills the width.
    box = page.locator(".composer").bounding_box()
    assert page.viewport_size["height"] - (box["y"] + box["height"]) < 48
    main = page.locator("main").bounding_box()
    assert box["width"] > main["width"] - 2 * 64
    assert _axe(page) == [] and _no_sideways_scroll(page)

    first = _ask(page)
    assert page.locator("#q-status").inner_text() == "The answer is ready."
    assert first.locator("[data-question]").inner_text() == Q
    assert first.locator("[data-mode]").inner_text() == "Mode: Mix"
    assert first.locator("[data-answer]").inner_text().strip()
    # Two sides: the question on the right, the answer on the left.
    q, a = first.locator(".turn-q").bounding_box(), first.locator(".turn-a").bounding_box()
    assert q["x"] + q["width"] >= a["x"] + a["width"] - 1 and a["x"] < q["x"]
    assert first.locator("[data-after] .refs li").count() <= 5
    assert "Disputes" in first.locator("[data-after] .refs").inner_text()
    assert page.locator("[data-ask]").is_visible() and not page.locator("[data-stop]").is_visible()
    assert page.evaluate("document.activeElement.id") == "q-question"  # focus stays in the composer
    assert not page.locator("[data-empty]").is_visible()
    # The evidence is one closed disclosure under the answer, with its counts.
    fold = first.locator(".evidence-fold")
    assert not fold.evaluate("e => e.open") and "chunks" in fold.locator(":scope > summary").inner_text()
    # The composer stays in the window while the thread scrolls.
    box = page.locator(".composer").bounding_box()
    assert box["y"] + box["height"] <= page.viewport_size["height"] + 1

    # A follow-up, opted into; the turn says so.
    page.locator("#q-follow").check()
    second = _ask(page, "And what fee does the Merchant pay?")
    assert second.locator("[data-follow]").is_visible() and not first.locator("[data-follow]").is_visible()
    fold = second.locator(".evidence-fold")
    fold.locator(":scope > summary").click()
    assert _axe(page) == [] and _no_sideways_scroll(page)
    _shot(page, f"query-conversation-{width}-{scheme}")

    # The tab keeps the conversation over a reload; New Conversation clears it.
    page.reload()
    assert page.locator("#thread .turn").count() == 2
    assert page.locator("#thread .turn").last.locator("[data-question]").inner_text().startswith("And what fee")
    page.get_by_role("button", name="New Conversation").click()
    assert page.locator("#thread .turn").count() == 0 and page.locator("[data-empty]").is_visible()
    assert page.locator("#q-status").inner_text() == "A new conversation started."
    page.reload()
    assert page.locator("#thread .turn").count() == 0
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
    assert page.evaluate("document.activeElement.id") == "q-question"  # not lost with the hidden button
    turn = page.locator("#thread .turn").last
    turn.locator("[data-stage]", has_text="Extracting keywords").wait_for()
    assert page.locator("#q-status").inner_text() == "Answering."
    # One question at a time: Enter while answering doesn't ask again.
    page.locator("#q-question").fill("another")
    page.keyboard.press("Enter")
    assert page.locator("#thread .turn").count() == 1
    stop.click()
    turn.locator("[data-problem] .notice", has_text="You stopped the answer.").wait_for()
    assert page.locator("[data-ask]").is_visible() and not stop.is_visible()
    assert page.locator("#q-status").inner_text() == "Stopped."
    assert turn.locator("[data-stage]").inner_text() == ""
    assert watch.problems == []
    page.context.close()


def test_outputs_errors_and_parameters(chromium, site):
    store = _store(site)
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/{store}/query")
    # Nothing asked: the error is at the question, and nothing is sent.
    page.get_by_role("button", name="Get Answer").click()
    assert page.locator("#q-question").get_attribute("aria-invalid") == "true"
    assert page.locator("#q-question-error").inner_text() == "Enter a question."
    assert page.locator("#thread .turn").count() == 0
    assert _axe(page) == []

    # Each output names the primary for itself; the menu shows the choice and closes.
    _choose(page, "output", "Retrieval")
    assert page.locator("[data-ask]").inner_text() == "Retrieve Evidence"
    assert page.locator('[data-choice="output"] summary').inner_text().strip() == "Show: Retrieval"
    assert not page.locator('[data-choice="output"]').evaluate("e => e.open")
    turn = _ask(page)
    assert turn.locator("[data-result] details.fold.group[open]").count() == 3
    assert turn.locator("[data-output]").inner_text() == "Retrieval"
    assert turn.locator("[data-actions]").is_hidden()  # nothing to copy or re-ask: no answer
    _choose(page, "output", "Context")
    _ask(page).locator("[data-result] pre.prompt-text").wait_for()

    # A wrong parameter: no turn is added, the parameters open and say what's wrong.
    page.get_by_role("button", name="Parameters").click()
    page.locator("#q-top_k").fill("0")
    page.get_by_role("button", name="Done").click()
    assert page.get_by_role("button", name="Parameters, 1 set").is_visible()
    page.locator("#q-question").fill(Q)
    page.keyboard.press("Enter")
    page.locator("#q-top_k-error").wait_for()
    assert "from 1 to 200" in page.locator("#q-top_k-error").inner_text()
    assert page.locator("#q-params").evaluate("e => e.open") and page.locator("#thread .turn").count() == 2
    assert page.locator("#q-question").input_value() == Q  # the question is given back
    assert _axe(page) == []
    page.locator("#q-top_k").fill("12")
    page.get_by_role("button", name="Done").click()
    # Focus goes back to the opener when the dialog's close event fires (a task later).
    page.locator("[data-open-params]:focus").wait_for(timeout=2_000)
    page.reload()
    assert page.locator("#q-top_k").input_value() == "12" and page.locator("[data-params-count]").inner_text() == "1"
    assert page.locator('input[name="output"]:checked').input_value() == "context"  # the choices are kept too
    page.get_by_role("button", name="Parameters, 1 set").click()
    page.get_by_role("button", name="Reset Parameters").click()
    page.keyboard.press("Escape")
    assert page.locator("[data-params-count]").is_hidden()
    page.reload()
    assert page.locator("#q-top_k").input_value() == ""
    assert watch.problems == []
    page.context.close()


def test_turn_actions(chromium, site):
    store = _store(site)
    page, watch = _page(chromium, 1440)
    page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=site)
    page.goto(f"{site}/stores/{store}/query")
    first = _ask(page)
    first.get_by_role("button", name="Copy Answer").click()
    page.locator("#q-status", has_text="Answer copied.").wait_for()
    clip = page.evaluate("navigator.clipboard.readText()").strip()
    assert clip == first.locator("[data-answer]").inner_text().strip()

    # Copy as API Call is this turn's own request, not the composer as it is now.
    _choose(page, "mode", "Local")
    first.locator("summary", has_text="Copy as API Call").click()
    first.get_by_role("button", name="curl").click()
    page.locator("#q-status", has_text="The curl command was copied.").wait_for()
    curl = page.evaluate("navigator.clipboard.readText()")
    assert curl.startswith("curl -s -X POST http://127.0.0.1:") and f"/stores/{store}/query/answer" in curl
    assert '"mode":"mix"' in curl and "X-AILN-Client" in curl

    # Ask in Another Mode: the same question, a new turn.
    first.locator("summary", has_text="Ask in Another Mode").click()
    first.get_by_role("button", name="Global").click()
    second = page.locator("#thread .turn").nth(1)
    second.locator("[data-actions]:not([hidden])").wait_for(timeout=30_000)
    assert second.locator("[data-mode]").inner_text() == "Mode: Global"
    assert second.locator("[data-question]").inner_text() == Q

    # Ask Again With These Keywords (from the Mix turn, which found some): sets them and asks again.
    first.locator(".evidence-fold > summary").click()
    first.locator("details.fold.group").first.locator("summary").click()
    first.get_by_role("button", name="Ask Again With These Keywords").click()
    page.locator("#thread .turn").nth(2).locator("[data-actions]:not([hidden])").wait_for(timeout=30_000)
    assert page.locator("#q-hl_keywords").input_value() and page.locator("[data-params-count]").inner_text() == "2"
    assert watch.problems == []
    page.context.close()
