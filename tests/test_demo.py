"""The demo video's storyboard and local file (LDR-0065)."""

from __future__ import annotations

import re

import pytest
import yaml

from demo import explainer, local, scout, story


def test_the_storyboard_loads_and_times():
    s = story.load()
    assert s.page == (1920, 940) and s.theme == "light"
    assert [x.id for x in s.scenes][:3] == ["title", "problem", "explainer"]
    assert 180 <= s.seconds <= 260  # about 3.5 minutes (V11)
    assert "Total" in story.plan_text(s)


def test_a_long_caption_holds_for_its_reading_time():
    step = story.Step("x", " ".join(["word"] * 25), hold=4)
    assert step.reading == 10 and step.seconds == 10
    assert story.Step("y", "Short.", hold=1).seconds == story.MIN_HOLD


@pytest.mark.parametrize(
    "scenes,message",
    [
        ([{"id": "a", "kind": "card", "steps": [{"id": "s", "caption": "x", "hold": 1}]}] * 2, "its own id"),
        ([{"id": "a", "kind": "movie", "steps": [{"id": "s", "caption": "x", "hold": 1}]}], "kind must be"),
        ([{"id": "a", "kind": "card", "steps": [{"id": "s", "caption": "{secret}", "hold": 1}]}], "placeholder"),
        ([{"id": "a", "kind": "card", "steps": [{"id": "s", "caption": "x", "hold": 0}]}], "hold must be"),
        ([{"id": "a", "kind": "card", "steps": [{"id": "s", "caption": " ", "hold": 1}]}], "caption is required"),
        ([{"id": "a", "kind": "card", "steps": []}], "at least one step"),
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


def test_the_explainer_page_is_self_contained():
    data = explainer.sample() | {"title": "A </script><script>alert(1)</script> title"}
    html = explainer.page_html(data)
    assert "/*CSS*/" not in html and "/*DATA*/" not in html and "/*JS*/" not in html
    assert "--surface-base" in html  # the console's tokens
    assert "</script><script>alert" not in html  # the data can't close its script tag
    assert not re.search(r"""(src|href)=["']?https?:|url\(["']?https?:|@import""", html)  # nothing from the network


def test_the_sample_has_the_real_shape():
    data = explainer.sample()
    names = {e["name"] for e in data["entities"]}
    assert all(r["a"] in names and r["b"] in names for r in data["relations"])
    assert len(data["entities"]) <= explainer.MAX_ENTITIES and len(data["chunks"]) <= explainer.MAX_PASSAGES
    assert [s["article"] for s in data["asked"]["sources"]].count(True) == 1
