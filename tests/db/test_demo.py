"""The demo tooling against a live server: scout, and the explainer's data and page (LDR-0065)."""

from __future__ import annotations

import dataclasses
import time

import httpx
import pytest

from demo import explainer, local, scout, story
from tests.db.test_console_browser_documents import H, _loaded


def _search(site, store):
    job = httpx.post(f"{site}/api/v1/stores/{store}/resolution/jobs", json={"judge": False}, headers=H).json()
    while httpx.get(f"{site}/api/v1/stores/{store}/resolution/jobs/{job['job_id']}").json()["status"] == "running":
        time.sleep(0.05)


def test_scout_finds_sources_terms_and_a_pair(site, tmp_path):
    store, ids = _loaded(site)
    found = scout.scout(site, store, "Who handles a Chargeback for the Merchant?")
    assert found.documents >= 1 and found.entities >= 1
    assert ids["disputes"] in [a.doc_id for a in found.articles]
    assert found.article.doc_id == ids["disputes"]  # the processed one, never a failed source
    assert "Chargeback" in found.terms
    assert found.search_hint and "resolve --store" in found.search_hint  # no search run yet

    httpx.post(
        f"{site}/api/v1/stores/{store}/graph/entities",
        json={"name": "Chargebacks", "data": {"entity_type": "concept", "description": "Disputed charges."}},
        headers=H,
    ).raise_for_status()
    _search(site, store)
    found = scout.scout(site, store, "Who handles a Chargeback for the Merchant?")
    assert found.search_hint is None and sorted(found.group["names"]) == ["Chargeback", "Chargebacks"]
    assert "(failed)" in scout.report(found, "q")

    path = scout.write(scout.draft(found, site, store, "Who handles a Chargeback?"), tmp_path / "chc.local.yml")
    got = local.load(path)
    assert got.store == store and got.article == ids["disputes"] and len(got.merge_names) == 2


@pytest.mark.browser
def test_the_explainer_from_a_live_store(site, chromium, tmp_path):
    store, ids = _loaded(site)
    question = "Who handles a Chargeback for the Merchant?"
    cfg = local.Local(site, store, question, ids["disputes"], "Chargeback", "Chargeback", ("A", "B"), "A")
    data = explainer.gather(cfg)
    assert data["title"] == "Disputes" and data["chunks"] and "Chargeback" in data["chunks"][0]
    assert {e["name"] for e in data["entities"]} >= {"Chargeback"}
    assert data["counts"]["documents"] >= 1 and data["map"]["nodes"]
    assert [s["article"] for s in data["asked"]["sources"]].count(True) == 1

    steps = [s.id for s in story.load().scene("explainer").steps]
    paths = explainer.shots(data, steps, tmp_path, (1920, 940), chromium)
    assert [p.name for p in paths] == [f"explainer-{s}.png" for s in steps]

    wrong = local.Local(site, store, question, ids["long"], "x", "x", ("A", "B"), "A")
    with pytest.raises(story.StoryError, match="not processed"):
        explainer.gather(wrong)


@pytest.mark.browser
def test_the_explainer_builds_up_step_by_step(chromium):
    data = explainer.sample()
    page = chromium.new_page(viewport={"width": 1920, "height": 940})
    errors = []
    page.on("pageerror", lambda e: errors.append(e))
    page.set_content(explainer.page_html(data))
    assert page.evaluate("window.demo.steps") == [s.id for s in story.load().scene("explainer").steps]
    page.evaluate("window.demo.go('things')")
    assert page.evaluate("[...document.body.classList]") == ["at-article", "at-passages", "at-things"]
    assert page.locator("mark.x-mark").count() >= len(data["entities"])  # every name found in the text
    assert page.locator(".x-node").count() == len(data["entities"])
    page.evaluate("window.demo.go('asking')")
    page.wait_for_timeout(page.evaluate("window.demo.settle('asking')"))
    assert page.locator(".x-question").inner_text() == data["question"]
    assert page.locator(".x-sources li.x-a").inner_text().startswith(data["title"])
    page.evaluate("window.demo.go('passages')")  # back again: the later steps undone
    assert "at-asking" not in page.evaluate("[...document.body.classList]")
    assert errors == []
    page.close()


@pytest.mark.browser
def test_the_console_scenes_dry_run(site, chromium, tmp_path):
    """Every console scene at top speed, no video: a console change that breaks one fails here."""
    from demo import console

    store, ids = _loaded(site)
    httpx.post(
        f"{site}/api/v1/stores/{store}/graph/entities",
        json={"name": "Chargebacks", "data": {"entity_type": "concept", "description": "Disputed charges."}},
        headers=H,
    ).raise_for_status()
    cfg = local.Local(
        site,
        store,
        "Who handles a Chargeback?",
        ids["disputes"],
        "Chargeback",
        "Chargeback",
        ("Chargeback", "Chargebacks"),
        "Chargeback",
    )
    s = story.load()
    console.check(s)
    answer = tmp_path / "answer.json"
    for scene in (x for x in s.scenes if x.kind == "console"):
        mode = "capture" if scene.id == "ask" else "live"
        timeline, captured = console.run_scene(chromium, s, scene, cfg, speed=0, answer=mode, answer_file=answer)
        assert [t["id"] for t in timeline.steps] == [x.id for x in scene.steps]
        assert all(t["end"] >= t["start"] for t in timeline.steps)
        if scene.id == "duplicates":  # merged on screen, then undone, the counts back as they were
            merges = httpx.get(f"{site}/api/v1/stores/{store}/merges").json()
            assert merges[0]["target"] == "Chargeback" and merges[0]["undone_at"]
    console.save_answer(captured, cfg, require_article=False, path=answer)

    # Replay: the same answer, revealed at a fixed pace, with no model call.
    timeline, _ = console.run_scene(chromium, s, s.scene("ask"), cfg, speed=0, answer="replay", answer_file=answer)
    assert [t["id"] for t in timeline.steps] == ["question", "answer", "sources"]
    console.save_answer(captured, cfg, path=tmp_path / "a.json")  # A is among the sources shown
    elsewhere = dataclasses.replace(cfg, article="doc-not-a-source")
    with pytest.raises(story.StoryError, match="isn't among the answer's sources"):
        console.save_answer(captured, elsewhere, path=tmp_path / "other.json")
