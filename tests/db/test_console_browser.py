"""The console in a real browser (LDR-0048): M3 step 1's shell and shared components.

A live uvicorn server with fake models and a seeded store; Chromium through Playwright; axe-core for
WCAG 2.2 AA. Skipped when no Chromium is installed (``playwright install chromium``). Screenshots go
to ``test-artifacts/console/`` (gitignored).
"""

from __future__ import annotations

import socket
import threading
import time
import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.browser

ARTIFACTS = Path(__file__).resolve().parents[2] / "test-artifacts" / "console"
WIDTHS = {"phone": 390, "desktop": 1440}
AXE_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]
LONG = "a-very-long-store-name-that-must-wrap-rather-than-be-cut-off-anywhere-x"[:63]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def chromium():
    sync_api = pytest.importorskip("playwright.sync_api")
    try:
        manager = sync_api.sync_playwright().start()
        browser = manager.chromium.launch()
    except Exception as exc:  # noqa: BLE001 - no browser installed: skip, as without Postgres
        pytest.skip(f"Chromium unavailable ({type(exc).__name__}); run `playwright install chromium`")
    yield browser
    browser.close()
    manager.stop()


@pytest.fixture(scope="module")
def site(lightrag_db, tmp_path_factory):
    """A live server with the component gallery and two stores; yields its base URL."""
    import uvicorn

    from tests.db.conftest import make_server

    port = _free_port()
    client, _ = make_server(
        lightrag_db, tmp_path_factory.mktemp("console") / "home", env={"AILN_PORT": str(port)}, console_gallery=True
    )
    server = uvicorn.Server(uvicorn.Config(client.app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    base = f"http://127.0.0.1:{port}"
    import httpx

    short = f"b-{uuid.uuid4().hex[:8]}"
    for name in (short, LONG[: 63 - 9] + uuid.uuid4().hex[:8]):
        httpx.post(f"{base}/api/v1/stores", json={"name": name}, headers={"X-AILN-Client": "tests"}).raise_for_status()
    yield base
    server.should_exit = True
    thread.join(timeout=10)


class Watch:
    """Console errors and warnings, and failed requests, on one page."""

    def __init__(self, page) -> None:
        self.problems: list[str] = []
        page.on("console", lambda m: m.type in ("error", "warning") and self.problems.append(f"{m.type}: {m.text}"))
        page.on("pageerror", lambda e: self.problems.append(f"pageerror: {e}"))
        page.on("requestfailed", lambda r: self.problems.append(f"failed: {r.url}"))


def _page(chromium, width: int, scheme: str = "light", motion: str = "no-preference"):
    context = chromium.new_context(viewport={"width": width, "height": 900}, color_scheme=scheme, reduced_motion=motion)
    page = context.new_page()
    return page, Watch(page)


def _axe(page) -> list[str]:
    from axe_playwright_python.sync_playwright import Axe

    results = Axe().run(page, options={"runOnly": {"type": "tag", "values": AXE_TAGS}})
    return [f"{v['id']}: {[n['target'] for n in v['nodes']][:3]}" for v in results.response["violations"]]


def _no_sideways_scroll(page) -> bool:
    return page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", list(WIDTHS))
@pytest.mark.parametrize("path", ["/stores", "/_components", "/no/such/page", "/stores/no-such-store"])
def test_pages_are_accessible_clean_and_fit(chromium, site, path, width, scheme):
    page, watch = _page(chromium, WIDTHS[width], scheme)
    page.goto(site + path)
    page.wait_for_load_state("networkidle")
    assert _axe(page) == []
    assert _no_sideways_scroll(page)
    expected_404 = path != "/stores" and path != "/_components"
    problems = [p for p in watch.problems if not (expected_404 and "404" in p)]
    assert problems == []
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    slug = path.strip("/").replace("/", "_") or "home"
    page.screenshot(path=ARTIFACTS / f"{slug}-{width}-{scheme}.png", full_page=True)
    page.context.close()


@pytest.mark.parametrize("path", ["/stores", "/_components"])
def test_reflow_at_320(chromium, site, path):
    """400 % zoom of a 1280 px window (WCAG 1.4.10)."""
    page, watch = _page(chromium, 320)
    page.goto(site + path)
    assert _no_sideways_scroll(page) and watch.problems == []
    page.context.close()


def test_dls_sizes(chromium, site):
    page, _ = _page(chromium, 1440)
    page.goto(site + "/_components")
    size = lambda sel, prop="height": page.eval_on_selector(sel, f"e => getComputedStyle(e).{prop}")
    assert size("body", "fontSize") == "16px"
    assert size(".btn.primary") == "44px" and size(".btn.sm") == "32px"  # Medium default, Small in dense rows
    assert size("#demo-name") == "48px" and size("#demo-size") == "48px"  # text input and select
    assert size('input[name="re_embed"]') == "24px"  # checkbox box
    assert size(".rail a.area") == "40px"
    assert size('input[name="redact"]') == "24px"  # radio control
    assert size("fieldset.field", "borderTopWidth") == "0px"  # no browser frame on groups
    # The search icon sits inside its field, vertically centred.
    icon = page.locator(".search-input .icon").bounding_box()
    field = page.locator("#demo-search").bounding_box()
    assert field["y"] < icon["y"] and icon["y"] + icon["height"] < field["y"] + field["height"]
    assert abs((icon["y"] + icon["height"] / 2) - (field["y"] + field["height"] / 2)) <= 1
    # The theme control's three options fit the sidebar, none clipped.
    clipped = page.eval_on_selector_all(
        ".theme .segmented label", "es => es.filter(e => e.scrollWidth > e.clientWidth + 1).length"
    )
    box = page.locator(".theme .segmented").bounding_box()
    rail = page.locator(".rail").bounding_box()
    assert clipped == 0 and box["x"] + box["width"] <= rail["x"] + rail["width"]
    assert size("h1", "fontSize") == "32px" and size("h2", "fontSize") == "24px"
    # Segmented control: the tick only on the selected option.
    ticks = page.eval_on_selector_all(
        ".field.mode .segmented label .icon", "es => es.map(e => getComputedStyle(e).display)"
    )
    assert ticks.count("block") == 1
    page.context.close()


def test_keyboard_skip_link_and_switcher(chromium, site):
    page, watch = _page(chromium, 1440)
    page.goto(site + "/stores")
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.className") == "skip"
    assert page.eval_on_selector(".skip", "e => e.getBoundingClientRect().top") >= 0  # visible when focused
    page.keyboard.press("Enter")
    assert page.evaluate("document.activeElement.id") == "main"

    page.goto(site + "/stores")
    summary = page.locator(".switcher > summary")
    summary.focus()
    page.keyboard.press("Enter")
    assert page.locator(".switcher").get_attribute("open") is not None
    links = page.locator(".switcher .popover a")
    assert links.count() >= 3 and links.last.inner_text() == "Manage Stores"
    page.keyboard.press("Tab")
    page.keyboard.press("Escape")
    assert page.locator(".switcher").get_attribute("open") is None
    assert page.evaluate("document.activeElement.tagName") == "SUMMARY"  # focus back on the trigger
    summary.click()
    page.mouse.click(1200, 800)  # outside
    assert page.locator(".switcher").get_attribute("open") is None

    # Choosing a store marks it current, in the switcher and in the title of store pages.
    summary.click()
    first = links.first.inner_text()
    with page.expect_navigation(url="**/stores"):
        links.first.click()
    assert page.locator(".switcher .store").inner_text() == first
    assert page.locator('.switcher .popover a[aria-current="page"]').text_content() == first
    assert watch.problems == []
    page.context.close()


def test_long_store_names_wrap(chromium, site):
    page, _ = _page(chromium, 390)
    page.goto(site + "/stores")
    page.locator("[data-menu]").click()
    page.locator(".switcher > summary").click()
    widths = page.eval_on_selector_all(".switcher .popover a", "es => es.map(e => e.scrollWidth <= e.clientWidth + 1)")
    assert all(widths)  # nothing cut off or overflowing
    assert _no_sideways_scroll(page)
    page.context.close()


def test_phone_menu(chromium, site):
    page, watch = _page(chromium, 390)
    page.goto(site + "/stores")
    nav = page.locator("#rail-nav")
    toggle = page.locator("[data-menu]")
    assert not nav.is_visible() and toggle.bounding_box()["height"] == 48
    toggle.click()
    assert nav.is_visible() and toggle.get_attribute("aria-expanded") == "true"
    toggle.click()
    assert not nav.is_visible() and toggle.get_attribute("aria-expanded") == "false"
    assert watch.problems == []
    page.context.close()


def test_theme_control_persists(chromium, site):
    page, watch = _page(chromium, 1440, scheme="light")
    page.goto(site + "/stores")
    background = lambda: page.evaluate("getComputedStyle(document.body).backgroundColor")
    light = background()
    page.locator(".theme label", has_text="Dark").click()
    assert page.evaluate("document.documentElement.dataset.theme") == "dark" and background() != light
    page.reload()
    assert page.evaluate("document.documentElement.dataset.theme") == "dark"  # applied before paint, kept
    assert page.get_by_role("radio", name="Dark").is_checked()
    page.locator(".theme label", has_text="Auto").click()
    assert page.evaluate("document.documentElement.dataset.theme") is None and background() == light
    assert watch.problems == []
    page.context.close()


def test_dialog_traps_and_returns_focus(chromium, site):
    page, watch = _page(chromium, 1440)
    page.goto(site + "/_components")
    opener = page.locator('[data-open-dialog="demo-dialog"]')
    opener.click()
    dialog = page.locator("#demo-dialog")
    assert dialog.is_visible()
    page.keyboard.press("Escape")
    assert not dialog.is_visible()
    assert page.evaluate("document.activeElement.dataset.openDialog") == "demo-dialog"
    assert watch.problems == []
    page.context.close()


def test_htmx_errors_become_notifications(chromium, site):
    page, _ = _page(chromium, 1440)
    page.goto(site + "/_components")
    page.locator('[data-test="missing"]').click()
    notice = page.locator("#notices .notice.critical")
    notice.wait_for()
    assert "We couldn't find that store." in notice.inner_text() and notice.get_attribute("role") == "alert"
    # A stale token: the write is refused and the page says what to do.
    page.evaluate("document.querySelector('meta[name=csrf-token]').content = 'stale'")
    page.locator('[data-test="write"]').click()
    page.wait_for_function("document.querySelector('#notices').innerText.includes('session expired')")
    assert page.locator('[data-test="write"]').get_attribute("aria-busy") is None  # loading state cleared
    page.context.close()


def test_reduced_motion_stops_animation(chromium, site):
    page, _ = _page(chromium, 1440, motion="reduce")
    page.goto(site + "/_components")
    name = page.eval_on_selector('.btn[aria-busy="true"]', "e => getComputedStyle(e, '::before').animationName")
    assert name == "none"
    page.context.close()


def test_dismissible_notice(chromium, site):
    page, _ = _page(chromium, 1440)
    page.goto(site + "/_components")
    success = page.locator(".notice.success")
    success.get_by_role("button", name="Dismiss").click()
    assert success.count() == 0
    assert page.locator(".notice.critical [data-dismiss]").count() == 0  # critical: not dismissible
    page.context.close()
