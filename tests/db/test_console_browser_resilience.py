"""Resilience in a real browser (M3 step 7): a slow request shows its button busy and can't be sent
twice; a live run page whose stream drops (as on a server restart) says so and recovers by itself."""

from __future__ import annotations

import asyncio
import time
import uuid

import httpx
import pytest

from tests.db.test_console_browser import _page

pytestmark = pytest.mark.browser
H = {"X-AILN-Client": "tests"}


def test_slow_submit_is_busy_and_sent_once(chromium, site, monkeypatch):
    from ailn_graphrag.api import GraphRAG

    calls: list[str] = []
    original = GraphRAG.create_store

    async def slow(self, name, label=""):
        calls.append(name)
        await asyncio.sleep(1.5)
        return await original(self, name, label)

    monkeypatch.setattr(GraphRAG, "create_store", slow)
    page, watch = _page(chromium, 1440)
    page.goto(f"{site}/stores/new")
    name = f"s-{uuid.uuid4().hex[:8]}"
    page.locator("#new-name").fill(name)
    button = page.get_by_role("button", name="Create Store")
    with page.expect_navigation(timeout=15_000):
        button.click()
        page.wait_for_timeout(200)
        assert button.get_attribute("aria-busy") == "true" and button.get_attribute("aria-disabled") == "true"
        button.click(force=True)  # a second, impatient click
        button.click(force=True)
    assert calls == [name]  # sent once
    assert watch.problems == []
    page.context.close()


def test_live_run_page_reconnects(chromium, site, monkeypatch):
    from ailn_graphrag.llm import FakeModelClient

    original = FakeModelClient.complete

    async def slow(self, request):
        await asyncio.sleep(0.5)
        return await original(self, request)

    monkeypatch.setattr(FakeModelClient, "complete", slow)
    store = f"r-{uuid.uuid4().hex[:8]}"
    httpx.post(f"{site}/api/v1/stores", json={"name": store}, headers=H).raise_for_status()
    run_id = httpx.post(
        f"{site}/api/v1/stores/{store}/documents/text",
        json={
            "texts": [{"source_id": f"d{i}", "text": f"The CHC handles case {i}."} for i in range(6)],
            "redact": "never",
        },
        headers=H,
    ).json()["run_id"]
    page, watch = _page(chromium, 1440)
    attempts = {"n": 0}

    def drop_first(route):
        # The first stream ends at once, as a server restart would end it; later ones go through.
        attempts["n"] += 1
        if attempts["n"] == 1:
            route.fulfill(status=200, headers={"Content-Type": "text/event-stream"}, body="")
        else:
            route.continue_()

    page.route("**/live", drop_first)
    page.goto(f"{site}/stores/{store}/runs/{run_id}")
    notice = page.locator("[data-reconnecting]")
    notice.wait_for(timeout=30_000)
    assert "Reconnecting" in notice.inner_text()
    notice.wait_for(state="detached", timeout=60_000)  # the SSE extension reconnected by itself
    assert attempts["n"] >= 2
    page.locator("#run-status .notice").wait_for(timeout=60_000)  # and the run's end arrives
    while httpx.get(f"{site}/api/v1/runs/{run_id}").json()["status"] == "running":
        time.sleep(0.1)
    # htmx's SSE extension logs the dropped stream itself ("error: [object Event]"): expected here.
    assert [p for p in watch.problems if "/live" not in p and p != "error: [object Event]"] == []
    page.context.close()
