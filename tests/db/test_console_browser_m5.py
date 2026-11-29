"""M5 in a real browser: Resolve (search, live progress, review, merge), Merges (undo through the
DLS dialog; a merge by hand: search, pick, review), Aliases (add, glossary plan and import), Legend
(rows added, moved, removed; colours picked from a DLS menu by keyboard; save; map). Every page is
checked with axe and for sideways scroll, at 390 and 1440, light and dark."""

from __future__ import annotations

import uuid

import httpx
import pytest

from tests.db.test_console_browser import _axe, _no_sideways_scroll, _page

pytestmark = pytest.mark.browser
H = {"X-AILN-Client": "tests"}


@pytest.fixture(scope="module")
def dup_store(site):
    s = f"d-{uuid.uuid4().hex[:8]}"
    httpx.post(f"{site}/api/v1/stores", json={"name": s}, headers=H).raise_for_status()
    for name, kind, text in (
        ("Customer Help Center", "organization", "The team that answers card members."),
        ("CHC", "organization", "Answers questions."),
        ("Merchant", "role", "A business that accepts the card."),
        ("Card Member", "role", "A person who holds the card."),
        ("Cardmember", "role", "The card's holder."),
    ):
        httpx.post(
            f"{site}/api/v1/stores/{s}/graph/entities",
            json={"name": name, "data": {"entity_type": kind, "description": text}},
            headers=H,
        ).raise_for_status()
    for a in ("Customer Help Center", "CHC"):
        httpx.post(
            f"{site}/api/v1/stores/{s}/graph/relations",
            json={"source": a, "target": "Merchant", "data": {"keywords": "serves", "description": "d"}},
            headers=H,
        ).raise_for_status()
    return s


@pytest.mark.parametrize("width,scheme", [(1440, "light"), (390, "dark")])
def test_resolve_review_merge_and_undo(chromium, site, dup_store, width, scheme):
    page, watch = _page(chromium, width, scheme)
    page.goto(f"{site}/stores/{dup_store}/graph/resolve")
    assert _axe(page) == [] and _no_sideways_scroll(page)
    if width == 1440:
        page.get_by_label("Meaning").uncheck()
        page.get_by_role("checkbox", name="Ask the model about each group").check()
        page.get_by_role("button", name="Find Duplicates").click()
        page.get_by_role("dialog", name="Ask the model about each group?").get_by_role(
            "button", name="Find Duplicates and Ask the Model"
        ).click()
        page.get_by_role("heading", name="Groups found").wait_for(timeout=30_000)
        assert _axe(page) == [] and _no_sideways_scroll(page)
        page.get_by_role("link", name="Review CHC, Customer Help Center").click()
        page.get_by_role("heading", name="Why they were found").wait_for()
        assert page.get_by_role("radio", name="Customer Help Center").is_checked()
        assert _axe(page) == [] and _no_sideways_scroll(page)
        with page.expect_navigation():
            page.get_by_role("button", name="Merge Into the Chosen Name").click()
        assert "CHC merged into Customer Help Center." in page.locator("#notices").inner_text()
        page.goto(f"{site}/stores/{dup_store}/graph/merges")
        page.get_by_role("button", name="Undo the merge into Customer Help Center").click()
        dialog = page.get_by_role("dialog", name="Undo the merge into Customer Help Center?")
        dialog.wait_for()
        assert _axe(page) == []
        with page.expect_navigation():
            dialog.get_by_role("button", name="Undo the Merge").click()
        assert (
            "Undone: CHC are back." in page.locator("#notices").inner_text()
            or "Undone: CHC" in page.locator("#notices").inner_text()
        )
    page.goto(f"{site}/stores/{dup_store}/graph/merges")
    assert _axe(page) == [] and _no_sideways_scroll(page)
    assert watch.problems == []
    page.context.close()


@pytest.mark.parametrize("width,scheme", [(1440, "dark"), (390, "light")])
def test_aliases_add_and_glossary(chromium, site, width, scheme, tmp_path):
    s = f"al-{uuid.uuid4().hex[:8]}"
    httpx.post(f"{site}/api/v1/stores", json={"name": s}, headers=H).raise_for_status()
    page, watch = _page(chromium, width, scheme)
    page.goto(f"{site}/stores/{s}/graph/aliases")
    assert _axe(page) == [] and _no_sideways_scroll(page)
    page.get_by_label("Alias", exact=True).fill("CHC")
    page.get_by_label("Means").fill("chc")
    page.get_by_role("button", name="Add Alias").click()
    page.locator("#alias-form .form-error", has_text="an alias of itself").wait_for()
    assert _axe(page) == []
    page.get_by_label("Means").fill("Customer Help Center")
    with page.expect_navigation():
        page.get_by_role("button", name="Add Alias").click()
    assert "CHC now means Customer Help Center." in page.locator("#notices").inner_text()
    glossary = tmp_path / "g.csv"
    glossary.write_text("Customer Help Center,Help Centre\nCHC,Help Desk\n")
    page.locator("[data-glossary-file]").set_input_files(str(glossary))
    assert page.locator("[data-glossary-name]").inner_text() == "Chosen: g.csv"
    page.get_by_role("button", name="Check the Glossary").click()
    page.locator("#glossary-plan", has_text="1 alias would be added.").wait_for()
    assert _axe(page) == [] and _no_sideways_scroll(page)
    with page.expect_navigation():
        page.get_by_role("button", name="Import 1 Alias").click()
    assert "Imported 1 alias." in page.locator("#notices").inner_text()
    assert page.locator("td[data-label=Alias]", has_text="Help Centre").is_visible()
    assert watch.problems == []
    page.context.close()


@pytest.mark.parametrize("width,scheme", [(1440, "light"), (390, "dark")])
def test_legend_editor_by_keyboard(chromium, site, width, scheme):
    s = f"lg-{uuid.uuid4().hex[:8]}"
    httpx.post(f"{site}/api/v1/stores", json={"name": s}, headers=H).raise_for_status()
    httpx.post(
        f"{site}/api/v1/stores/{s}/graph/entities",
        json={"name": "Alpha", "data": {"entity_type": "organisation", "description": "A."}},
        headers=H,
    ).raise_for_status()
    page, watch = _page(chromium, width, scheme)
    page.goto(f"{site}/stores/{s}/graph/legend")
    assert _axe(page) == [] and _no_sideways_scroll(page)
    rows = page.locator("[data-legend-row]")
    assert rows.count() == 11
    # Remove a row, move one, add one; pick its colour by keyboard from the DLS menu.
    rows.nth(1).get_by_role("button", name="Remove").click()
    assert "Creature was removed." in page.locator("#legend-live").inner_text()
    rows.nth(1).get_by_role("button", name="Move Organization up").click()
    assert page.locator("input[name^='name-']").first.input_value() == "Organization"
    page.get_by_role("button", name="Add a Type").click()
    new = rows.last
    new.locator("input[name^='name-']").fill("Program")
    new.locator("summary").focus()
    page.keyboard.press("Enter")
    blue = new.locator("input[type=radio]").first
    assert blue.is_disabled() and "(used by Person)" in new.locator(".menu-choices label").first.inner_text()
    new.locator("input[type=radio][value='']").focus()
    page.keyboard.press("Enter")
    assert new.locator("[data-choice-label]").inner_text() == "Other (grey)"
    assert page.locator("[data-legend-row]").first.get_by_role("button", name="Move Organization up").is_disabled()
    with page.expect_navigation():
        page.get_by_role("button", name="Save Legend").click()
    assert "Legend saved." in page.locator("#notices").inner_text()
    page.get_by_role("heading", name="Types in the graph").wait_for()
    assert _axe(page) == [] and _no_sideways_scroll(page)
    assert watch.problems == []
    page.context.close()


@pytest.mark.parametrize("width,scheme", [(1440, "light"), (390, "dark")])
def test_merge_by_hand(chromium, site, width, scheme):
    s = f"h-{uuid.uuid4().hex[:8]}"
    httpx.post(f"{site}/api/v1/stores", json={"name": s}, headers=H).raise_for_status()
    for name in ("Card Member", "Cardmember", "Merchant"):
        httpx.post(
            f"{site}/api/v1/stores/{s}/graph/entities",
            json={"name": name, "data": {"entity_type": "role", "description": f"{name}."}},
            headers=H,
        ).raise_for_status()
    httpx.post(
        f"{site}/api/v1/stores/{s}/graph/relations",
        json={"source": "Card Member", "target": "Merchant", "data": {"keywords": "pays", "description": "d"}},
        headers=H,
    ).raise_for_status()
    page, watch = _page(chromium, width, scheme)
    page.goto(f"{site}/stores/{s}/graph/merges")
    assert _axe(page) == [] and _no_sideways_scroll(page)
    field = page.get_by_role("combobox", name="Entity")
    # A suggestion picked with the mouse, with its type and relation count shown.
    field.fill("Card")
    option = page.get_by_role("option", name="Card Member role · 1 relation")
    option.wait_for()
    assert _axe(page) == []
    with page.expect_navigation():
        option.click()
    # The next one by keyboard; the one already picked isn't offered again.
    page.get_by_role("combobox", name="Entity").fill("Card")
    page.get_by_role("option", name="Cardmember role · 0 relations").wait_for()
    assert page.get_by_role("option", name="Card Member role · 1 relation").count() == 0
    page.keyboard.press("ArrowDown")
    with page.expect_navigation():
        page.keyboard.press("Enter")
    chips = page.get_by_role("list", name="Entities to merge")
    assert "Card Member" in chips.inner_text() and "Cardmember" in chips.inner_text()
    assert _axe(page) == [] and _no_sideways_scroll(page)
    page.get_by_role("link", name="Review and Merge 2").click()
    page.get_by_role("group", name="The name that stays").wait_for()
    assert page.get_by_role("radio", name="Card Member · role · 1 relation · most relations").is_checked()
    assert _axe(page) == [] and _no_sideways_scroll(page)
    with page.expect_navigation():
        page.get_by_role("button", name="Merge Into the Chosen Name").click()
    assert "Cardmember merged into Card Member." in page.locator("#notices").inner_text()
    assert page.get_by_role("button", name="Undo the merge into Card Member").count() == 1
    assert watch.problems == []
    page.context.close()
