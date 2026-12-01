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
def test_the_capture_from_a_live_store(site):
    store, ids = _loaded(site)
    question = "Who handles a Chargeback for the Merchant?"
    cfg = local.Local(site, store, question, ids["disputes"], "Chargeback", "Chargeback", ("A", "B"), "A")
    data = explainer.gather(cfg)
    assert data["title"] == "Disputes" and data["chunks"] and "Chargeback" in data["chunks"][0]
    assert {e["name"] for e in data["entities"]} >= {"Chargeback"}
    assert data["counts"]["documents"] >= 1 and data["map"]["nodes"]
    assert [s["article"] for s in data["asked"]["sources"]].count(True) == 1
    assert set(data["keywords"]) == {"specific", "broad"} and "lightrag" in data and "used_links" in data
    wrong = local.Local(site, store, question, ids["long"], "x", "x", ("A", "B"), "A")
    with pytest.raises(story.StoryError, match="not processed"):
        explainer.gather(wrong)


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


def _have_ffmpeg():
    from demo import film

    try:
        film.ffmpeg()
    except story.StoryError:
        return False
    return True


@pytest.mark.browser
def test_the_caption_bars(chromium, tmp_path):
    from demo import film

    s = story.load()
    vals = film.values(s, None, explainer.sample())
    assert vals["documents"] == "412" and vals["entities"] == "5,873"
    files = film.captions(chromium, s, vals, tmp_path)
    captioned = [f"{x.id}/{t.id}" for x in s.scenes if x.captions for t in x.steps]
    assert sorted(files) == sorted(captioned) and "title/title" not in files  # the title draws itself
    wordy = dataclasses.replace(s, scenes=(story.Scene("ask", "console", (story.Step("x", "word " * 80, 3),)),))
    with pytest.raises(story.StoryError, match="keep it to 2"):
        film.captions(chromium, wordy, vals, tmp_path / "long")


@pytest.mark.browser
@pytest.mark.skipif(not _have_ffmpeg(), reason="no ffmpeg (brew install ffmpeg, or uv pip install imageio-ffmpeg)")
def test_the_film_builds_from_motion_scenes(renderer, chromium, tmp_path):
    """Two short motion scenes rendered, captioned and joined: the film is exactly as long as their beats."""
    from demo import film

    full = story.load()
    short = (
        dataclasses.replace(full.scene("title"), steps=(story.Step("title", "{title}", 2),)),
        story.Scene(
            "problem", "motion", tuple(story.Step(x.id, x.caption, x.hold) for x in full.scene("problem").steps)
        ),
    )
    s = dataclasses.replace(full, scenes=short)
    data = explainer.sample()
    vals = film.values(s, None, data)
    clips = tmp_path / "clips"
    with pytest.raises(story.StoryError, match="the animation has 360 frames, the storyboard's beats 60"):
        film.render_motion(renderer, s, vals, data, ["title"], clips=clips, font="")  # the title is 12 s long
    s = dataclasses.replace(s, scenes=(full.scene("title"), short[1]))
    film.render_motion(renderer, s, vals, data, clips=clips, font="")
    files = film.captions(chromium, s, vals, tmp_path / "captions")
    out = film.build(s, files, clips=clips, out=tmp_path / "demo.mp4")
    assert abs(film.duration(out) - (12 + 20)) < 0.2
    assert (tmp_path / "segments" / "01-problem.mp4").exists()


@pytest.fixture(scope="module")
def renderer(chromium):
    """Chromium as the film renders with (frames.LAUNCH_ARGS)."""
    from demo import frames

    browser = frames.launch(chromium.browser_type)
    yield browser
    browser.close()


@pytest.mark.browser
def test_the_timeline_is_a_pure_function_of_the_frame(chromium):
    from demo import frames

    page, n = frames.open_scene(chromium, "test-pattern", {}, (1920, 1080), font=None)
    got = page.evaluate(
        """() => {
          const m = window.motion, e = m.ease;
          return {
            ends: [e.enter(0), e.enter(1), e.move(0), e.move(1), e.exit(0), e.exit(1)],
            mono: [0, .1, .2, .3, .4, .5, .6, .7, .8, .9, 1].map(e.move).every((v, i, a) => !i || v >= a[i - 1]),
            css: Math.abs(m.bezier(.25, .1, .25, 1)(.5) - 0.8024033877399112) < 1e-4,  // CSS "ease" at 0.5
            before: m.tween(5, 10, 20, 0, 100), after: m.tween(99, 10, 20, 0, 100),
            arr: m.tween(20, 10, 20, [0, 10], [100, 20], "linear"),
            keys: [m.keys(0, [[10, 1], [20, 3, "linear"]]), m.keys(15, [[10, 1], [20, 3, "linear"]]), m.keys(30, [[10, 1], [20, 3]])],
            s: m.s(1.5),
          };
        }"""
    )
    assert got["ends"] == [0, 1, 0, 1, 0, 1] and got["mono"] and got["css"]
    assert (got["before"], got["after"], got["arr"]) == (0, 100, [50, 15])
    assert got["keys"] == [1, 2, 3] and got["s"] == 45 and n == 90
    page.close()


@pytest.mark.browser
def test_the_same_frame_gives_the_same_pixels(renderer, tmp_path):
    from demo import frames

    chromium = renderer
    one = frames.stills(chromium, "test-pattern", {}, [10, 37, 70], tmp_path / "a", font=None)
    two = frames.stills(chromium, "test-pattern", {}, [70, 37, 10], tmp_path / "b", font=None)
    bytes_a = {p.name: p.read_bytes() for p in one}
    bytes_b = {p.name: p.read_bytes() for p in two}
    assert bytes_a == bytes_b  # a fresh page, frames asked in another order: identical pictures
    assert len(set(bytes_a.values())) == 3  # and the frames do differ from each other
    with pytest.raises(story.StoryError, match="isn't installed"):
        frames.open_scene(chromium, "test-pattern", {}, (1920, 1080), font="NoSuchTypeface-AILN")
    with pytest.raises(story.StoryError, match="no motion scene"):
        frames.page_html("nope")


@pytest.mark.browser
@pytest.mark.skipif(not _have_ffmpeg(), reason="no ffmpeg (brew install ffmpeg, or uv pip install imageio-ffmpeg)")
def test_a_motion_scene_renders_every_frame(chromium, tmp_path):
    from demo import film, frames

    out, n = frames.render(chromium, "test-pattern", {}, tmp_path / "t.mp4", font=None)
    assert n == 90 and abs(film.duration(out) - 3.0) < 0.05


@pytest.mark.browser
def test_the_kit_draws_every_icon_to_the_dls_grid(chromium):
    from demo import frames

    page, _ = frames.open_scene(chromium, "visual-system", {}, (1920, 1080), font=None)
    page.evaluate("n => window.demo.render(n)", 179)
    icons = page.evaluate(
        """() => Object.keys(kit.ICONS).map((name) => {
             const e = kit.icon(name, 48);
             document.body.append(e);
             const box = e.getBBox();
             const out = { name, w: box.width, h: box.height, x: box.x, y: box.y,
                           stroke: e.getAttribute("stroke-width"), cap: e.getAttribute("stroke-linecap"),
                           view: e.getAttribute("viewBox") };
             e.remove();
             return out;
           })"""
    )
    assert len(icons) == 10
    for i in icons:  # on the 48 grid, inside it, 3 px outline with round caps
        assert i["view"] == "0 0 48 48" and i["stroke"] == "3" and i["cap"] == "round", i
        assert i["x"] >= 3 and i["y"] >= 3 and i["x"] + i["w"] <= 45 and i["y"] + i["h"] <= 45, i
    assert page.errors == []
    page.close()


THIN = {  # a capture with almost nothing in it: the scenes must still draw
    "question": "Who decides?",
    "counts": {},
    "asked": {"sources": [{"title": "Only one", "article": True}], "entities": []},
    "lightrag": {"nodes": [{"name": "Alone", "sources": [0], "hit": False}], "links": []},
    "chunks": ["One short passage."],
    "entities": [{"name": "Alone", "type": ""}],
    "relations": [],
}


@pytest.mark.browser
@pytest.mark.parametrize("scene", ["title", "problem", "plain-search", "lightrag", "building", "answering", "recap"])
@pytest.mark.parametrize("data", ["sample", "thin"])
def test_the_explanation_scenes_draw_every_beat(chromium, tmp_path, scene, data):
    from demo import frames

    payload = explainer.sample() if data == "sample" else THIN
    page, n = frames.open_scene(chromium, scene, payload, (1920, 1080), font=None)
    for f in (0, n // 3, (2 * n) // 3, n - 1):
        page.evaluate("f => window.demo.render(f)", f)
    assert page.errors == []
    # Nothing drawn below the caption band's top (940 px) except what the build covers anyway.
    lowest = page.evaluate(
        """() => Math.max(...[...document.querySelectorAll('.m-stage > *')]
             .filter((e) => getComputedStyle(e).visibility !== 'hidden' && parseFloat(getComputedStyle(e).opacity) > 0.01 && e.tagName !== 'svg')
             .map((e) => e.getBoundingClientRect().bottom))"""
    )
    assert lowest <= 940, f"{scene}: something reaches {lowest} px, into the caption band"
    page.close()


@pytest.mark.browser
@pytest.mark.parametrize("scene", ["title", "problem", "plain-search", "lightrag", "building", "answering", "recap"])
def test_a_frame_never_depends_on_the_frames_before_it(renderer, scene):
    """Frame n drawn fresh, and frame n drawn after jumping to the end and back, are the same pixels."""
    from demo import frames

    chromium = renderer
    data = explainer.sample()
    fresh, n = frames.open_scene(chromium, scene, data, (1920, 1080), font=None)
    marks = [n // 4, n // 2, (3 * n) // 4]
    clean = [frames.frame_png(fresh, m) for m in marks]
    fresh.close()
    jumpy, _ = frames.open_scene(chromium, scene, data, (1920, 1080), font=None)
    frames.frame_png(jumpy, n - 1)
    for m, want in zip(reversed(marks), reversed(clean), strict=True):
        frames.frame_png(jumpy, min(n - 1, m + 37))
        assert frames.frame_png(jumpy, m) == want, f"{scene}: frame {m} differs after other frames"
    jumpy.close()


@pytest.mark.browser
def test_plain_search_starts_on_the_problem_scene_s_last_frame(renderer):
    """The two scenes are joined without a fade, so the second's first frame is the first's last."""
    from demo import film, frames

    s = story.load()
    data = explainer.sample() | {"question": "How long does a Merchant have to answer a dispute?"}
    vals = film.values(s, None, data) | {"highlights": ["a Merchant", "answer a dispute"]}
    problem, n = frames.open_scene(
        renderer, "problem", film.scene_data(s.scene("problem"), vals, data), s.size, font=None
    )
    assert problem.evaluate("document.querySelectorAll('.m-bubble-question mark.m-hl').length") == 2
    last = frames.frame_png(problem, n - 1)
    problem.close()
    plain, _ = frames.open_scene(
        renderer, "plain-search", film.scene_data(s.scene("plain-search"), vals, data), s.size, font=None
    )
    assert frames.frame_png(plain, 0) == last
    plain.close()


@pytest.mark.browser
def test_every_motion_scene_lasts_exactly_its_beats(renderer):
    """The storyboard's beats and each scene's animation agree, frame for frame."""
    from demo import film, frames

    s = story.load()
    vals = film.values(s, None, explainer.sample())
    for scene in (x for x in s.scenes if x.kind == "motion"):
        page, n = frames.open_scene(
            renderer, scene.id, film.scene_data(scene, vals, explainer.sample()), s.size, font=None
        )
        page.close()
        assert n == round(scene.seconds * s.fps), f"{scene.id}: {n} frames, beats {scene.seconds} s"


@pytest.mark.browser
def test_every_motion_scene_passes_the_layout_check(renderer, tmp_path):
    """No text off the frame, in the caption band, over other text or a dot, or cut off, for long."""
    from demo import check, film

    s = story.load()
    data = explainer.sample()
    vals = film.values(s, None, data)
    issues = check.check(renderer, s, lambda scene: film.scene_data(scene, vals, data), every=0.5, out=tmp_path)
    assert check.problems(issues) == [], check.report(issues)
