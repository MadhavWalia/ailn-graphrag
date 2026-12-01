"""The demo video's storyboard and local file (LDR-0065)."""

from __future__ import annotations

import re

import pytest
import yaml

from demo import explainer, local, scout, story


def test_the_storyboard_loads_and_times():
    s = story.load()
    assert s.page == (1920, 940) and s.theme == "light"
    assert [x.id for x in s.scenes][:3] == ["title", "problem", "plain-search"]
    assert 210 <= s.seconds <= 270  # about 4 to 4.5 minutes with the console's clicks (W2)
    assert "Total" in story.plan_text(s)


def test_a_long_caption_holds_for_its_reading_time():
    step = story.Step("x", " ".join(["word"] * 25), hold=4)
    assert step.reading == 10 and step.seconds == 10
    assert story.Step("y", "Short.", hold=1).seconds == story.MIN_HOLD


@pytest.mark.parametrize(
    "scenes,message",
    [
        ([{"id": "a", "kind": "console", "steps": [{"id": "s", "caption": "x", "hold": 1}]}] * 2, "its own id"),
        ([{"id": "a", "kind": "movie", "steps": [{"id": "s", "caption": "x", "hold": 1}]}], "kind must be"),
        ([{"id": "a", "kind": "console", "steps": [{"id": "s", "caption": "{secret}", "hold": 1}]}], "placeholder"),
        ([{"id": "a", "kind": "console", "steps": [{"id": "s", "caption": "x", "hold": 0}]}], "hold must be"),
        ([{"id": "a", "kind": "console", "steps": [{"id": "s", "caption": " ", "hold": 1}]}], "caption is required"),
        ([{"id": "a", "kind": "console", "steps": []}], "at least one step"),
        ([], "no scenes"),
    ],
)
def test_a_wrong_storyboard_says_where(tmp_path, scenes, message):
    path = tmp_path / "s.yml"
    path.write_text(yaml.safe_dump({"scenes": scenes}))
    with pytest.raises(story.StoryError, match=message):
        story.load(path)


def test_the_example_is_a_valid_local_file():
    got = local.load(story.HERE / "example.yml")
    assert got.store == "chc" and got.merge_keep in got.merge_names
    assert got.api == "http://127.0.0.1:8621/api/v1"


@pytest.mark.parametrize(
    "change,message",
    [
        ({"question": ""}, "question is required"),
        ({"merge": {"names": ["CHC"], "keep": "CHC"}}, "two or more"),
        ({"merge": {"names": ["CHC", "chc2"], "keep": "Other"}}, "one of merge.names"),
        ({"graph": {"search": "x"}}, "graph.open is required"),
    ],
)
def test_a_wrong_local_file_says_what(tmp_path, change, message):
    raw = yaml.safe_load((story.HERE / "example.yml").read_text()) | change
    path = tmp_path / "x.local.yml"
    path.write_text(yaml.safe_dump(raw))
    with pytest.raises(story.StoryError, match=message):
        local.load(path)
    with pytest.raises(story.StoryError, match="doesn't exist"):
        local.load(tmp_path / "missing.yml")


def test_scout_picks_a_short_article_and_a_pair(tmp_path):
    found = scout.Findings(
        documents=3,
        entities=10,
        relations=5,
        articles=[
            scout.Article("doc-long", "Long", 9, ["A", "B", "C", "D"], 4),
            scout.Article("doc-short", "Short", 2, ["A", "B"], 1),
            scout.Article("doc-tiny", "Tiny", 1, ["A"], 0),
        ],
        terms=["A", "B"],
        groups=[
            {"names": ["X", "Y", "Z"], "score": 1.0, "verdict": None},
            {"names": ["CHC", "Customer Help Center"], "score": 0.9, "verdict": None},
        ],
    )
    assert found.article.doc_id == "doc-short"  # short wins; then the most entities
    assert found.group["names"] == ["CHC", "Customer Help Center"]  # a pair before a bigger group
    assert scout.keep_name(found.group) == "Customer Help Center"
    assert scout.keep_name({"names": ["CHC", "Customer Help Center"], "verdict": {"canonical": "CHC"}}) == "CHC"
    text = scout.draft(found, "http://127.0.0.1:8621", "chc", "Who handles disputes?")
    path = scout.write(text, tmp_path / "chc.local.yml")
    got = local.load(path)
    assert (got.article, got.graph_search, got.merge_keep) == ("doc-short", "A", "Customer Help Center")
    assert "doc-long" in text.split("Other articles")[1]  # the alternatives, as comments
    with pytest.raises(story.StoryError, match="exists"):
        scout.write(text, path)
    assert "*" in scout.report(found, "Who handles disputes?")


def test_a_motion_page_is_self_contained():
    from demo import frames

    data = explainer.sample() | {"title": "A </script><script>alert(1)</script> title"}
    html = frames.page_html("building", data)
    assert "/*CSS*/" not in html and "/*DATA*/" not in html and "/*JS*/" not in html
    assert "--surface-base" in html  # the console's tokens
    assert "</script><script>alert" not in html  # the data can't close its script tag
    assert not re.search(r"""(src|href)=["']?https?:|url\(["']?https?:|@import""", html)  # nothing from the network


def test_motion_beats_must_fit_their_captions(tmp_path):
    path = tmp_path / "s.yml"
    path.write_text(
        yaml.safe_dump(
            {
                "scenes": [
                    {"id": "m", "kind": "motion", "steps": [{"id": "a", "caption": " ".join(["word"] * 20), "hold": 3}]}
                ]
            }
        )
    )
    with pytest.raises(story.StoryError, match="needs 8.0 s to read but its beat lasts 3"):
        story.load(path)
    path.write_text(
        yaml.safe_dump(
            {
                "scenes": [
                    {
                        "id": "m",
                        "kind": "motion",
                        "captions": False,
                        "steps": [{"id": "a", "caption": " ".join(["word"] * 20), "hold": 3}],
                    }
                ]
            }
        )
    )
    assert story.load(path).scene("m").seconds == 3  # a scene that draws its words isn't held to it


def test_the_capture_shapes_the_evidence_for_the_scenes():
    evidence = {
        "keywords": {"high_level": ["card disputes"], "low_level": ["Merchant", "dispute deadline"]},
        "entities": [
            {"entity_name": "Merchant", "file_path": "a.txt<SEP>b.txt"},
            {"entity_name": "Deadline", "file_path": "b.txt"},
            {"entity_name": "Fee", "file_path": "c.txt"},
            {"entity_name": "Elsewhere", "file_path": "z.txt"},
        ],
        "relations": [{"src_id": "Merchant", "tgt_id": "Deadline"}, {"src_id": "Deadline", "tgt_id": "Merchant"}],
    }
    refs = [  # article A is the second reference
        {"document": {"name": "c.txt", "doc_id": "doc-c", "title": "C"}},
        {"document": {"name": "a.txt", "doc_id": "doc-a", "title": "A"}},
        {"document": {"name": "b.txt", "doc_id": "doc-b", "title": "B"}},
    ]
    slim = explainer.slim_evidence(evidence, refs, "doc-a")
    assert slim["refs"][1] == {"title": "A", "article": True}
    got = explainer.film_data(slim, {"name": "Merchant", "documents": 2})
    assert got["keywords"] == {"specific": ["Merchant", "dispute deadline"], "broad": ["card disputes"]}
    # A first, then the source sharing most with A and the question (B), then C.
    assert [s["title"] for s in got["asked"]["sources"]] == ["A", "B", "C"]
    nodes = {n["name"]: n for n in got["lightrag"]["nodes"]}
    assert nodes["Merchant"] == {"name": "Merchant", "sources": [0, 1], "hit": True}
    assert nodes["Deadline"]["hit"] is True and nodes["Fee"]["sources"] == [2] and "Elsewhere" not in nodes
    assert got["lightrag"]["links"] == [["Merchant", "Deadline"]]  # one link, either direction
    # The choices are made again at render time from the kept evidence.
    again = explainer.prepare({"evidence": slim, "shared": got["shared"], "keywords": {}})
    assert again["lightrag"] == got["lightrag"] and again["asked"]["sources"] == got["asked"]["sources"]


def test_the_building_scene_picks_connected_things():
    article = {
        "things": [
            {"name": n, "type": "", "degree": 1, "documents": d}
            for n, d in [("Top", 1), ("Lonely", 1), ("Second", 1), ("Linked", 3), ("Far", 1)]
        ],
        "links": [["Top", "Linked"], ["Linked", "Second"], ["Far", "Lonely"]],
    }
    got = explainer.pick_things(article, n=3)
    assert [e["name"] for e in got["entities"]] == ["Top", "Linked", "Second"]  # linked beats better ranked
    assert {(r["a"], r["b"]) for r in got["relations"]} == {("Top", "Linked"), ("Linked", "Second")}
    assert got["shared"] == {"name": "Linked", "documents": 2}
    assert explainer.prepare({"article": article})["entities"][0]["name"] == "Top"


def test_the_article_s_things_are_its_own():
    details = {"Email": {"degree": 5000}, "Credit Limit Reallocation": {"degree": 12}, "Never": {"degree": 3}}
    text = "email email credit limit reallocation credit limit reallocation".casefold()
    assert explainer.rank_things(details, text)[0] == "Credit Limit Reallocation"  # telling beats common
    shared = explainer.details_shared({"A": {"documents": [1, 2, 3]}, "B": {"documents": [1]}}, ["A", "B"])
    assert shared == {"name": "A", "documents": 2}


def test_the_answer_opening_is_plain_text():
    captured = {
        "events": [
            {"name": "answer", "data": "<p>Draft</p>"},
            {
                "name": "answer",
                "data": "<p>A Merchant has <strong>20 days</strong><sup>[1]</sup>. The team decides.</p>",
            },
        ]
    }
    assert explainer.answer_opening(captured) == "A Merchant has 20 days. The team decides."


def test_the_sample_has_the_real_shape():
    data = explainer.sample()
    names = {e["name"] for e in data["entities"]}
    assert all(r["a"] in names and r["b"] in names for r in data["relations"])
    assert len(data["entities"]) <= explainer.MAX_ENTITIES and len(data["chunks"]) <= explainer.MAX_PASSAGES
    assert [s["article"] for s in data["asked"]["sources"]].count(True) == 1


def test_a_browser_placed_by_hand_is_found(tmp_path, monkeypatch):
    from demo import chrome

    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
    assert chrome.placed() is None
    for rev in ("1200", "1208"):
        exe = (
            tmp_path
            / f"chromium-{rev}/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing"
        )
        exe.parent.mkdir(parents=True)
        exe.write_text("")
    assert "chromium-1208" in str(chrome.placed())  # the newest

    class Fake:  # a browser type whose own Chromium isn't installed
        def __init__(self):
            self.calls = []

        def launch(self, **kw):
            self.calls.append(kw)
            if "executable_path" not in kw:
                raise RuntimeError("BrowserType.launch: Executable doesn't exist at /nope")
            return "browser"

    fake = Fake()
    monkeypatch.delenv("AILN_CHROMIUM", raising=False)
    monkeypatch.setenv("AILN_CHROMIUM_HEADED", "1")
    assert chrome.launch(fake, args=["--x"]) == "browser"
    assert "chromium-1208" in fake.calls[-1]["executable_path"] and fake.calls[-1]["headless"] is False
    assert fake.calls[-1]["args"] == ["--x"]

    monkeypatch.setenv("AILN_CHROMIUM", str(tmp_path / "missing"))
    with pytest.raises(story.StoryError, match="isn't a file"):
        chrome.launch(Fake())
    monkeypatch.delenv("AILN_CHROMIUM")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "empty"))
    with pytest.raises(story.StoryError, match="no Chromium"):
        chrome.launch(Fake())


def test_a_scene_continues_only_a_motion_scene(tmp_path):
    step = {"id": "s", "caption": "x", "hold": 4}
    path = tmp_path / "s.yml"
    path.write_text(yaml.safe_dump({"scenes": [{"id": "a", "kind": "motion", "continues": True, "steps": [step]}]}))
    with pytest.raises(story.StoryError, match="can continue it"):
        story.load(path)
    path.write_text(
        yaml.safe_dump(
            {
                "scenes": [
                    {"id": "a", "kind": "motion", "steps": [step]},
                    {"id": "b", "kind": "motion", "continues": True, "steps": [step]},
                ]
            }
        )
    )
    assert story.load(path).scene("b").continues
    assert story.load().scene("plain-search").continues  # it starts on the problem scene's last frame


def test_the_local_file_words_the_question_and_its_highlights(tmp_path):
    from demo import film

    raw = yaml.safe_load((story.HERE / "example.yml").read_text()) | {
        "question": "Is a reworded question shown as worded?",
        "highlights": ["reworded question"],
    }
    path = tmp_path / "x.local.yml"
    path.write_text(yaml.safe_dump(raw))
    cfg = local.load(path)
    s = story.load()
    vals = film.values(s, cfg, explainer.sample())
    assert vals["highlights"] == ["reworded question"]
    data = film.scene_data(s.scene("problem"), vals, explainer.sample())
    assert data["question"] == "Is a reworded question shown as worded?"  # not the capture's wording
    assert data["film"]["highlights"] == ["reworded question"]
    path.write_text(yaml.safe_dump(raw | {"highlights": "reworded question"}))
    with pytest.raises(story.StoryError, match="highlights must be a list"):
        local.load(path)


def test_no_fade_where_a_scene_continues_the_one_before(tmp_path, monkeypatch):
    import json

    from demo import film

    s = story.load()
    clips = tmp_path / "clips"
    clips.mkdir()
    for sid in ("problem", "plain-search"):
        steps = [{"id": x.id, "start": a, "end": b} for x, a, b in s.scene(sid).starts()]
        (clips / f"{sid}.json").write_text(json.dumps({"video": "v.mp4", "steps": steps}))
    caps = {f"{sid}/{x.id}": tmp_path / "c.png" for sid in ("problem", "plain-search") for x in s.scene(sid).steps}
    runs = []
    monkeypatch.setattr(film, "_run", lambda args: runs.append(" ".join(args)) or "")
    film.segment(s, s.scene("problem"), caps, clips, tmp_path, 1, fade_out=False)
    film.segment(s, s.scene("plain-search"), caps, clips, tmp_path, 2)
    assert "fade=t=in" in runs[0] and "fade=t=out" not in runs[0]
    assert "fade=t=in" not in runs[1] and "fade=t=out" in runs[1]
