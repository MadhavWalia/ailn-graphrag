"""Graph — Explore (M4 step 1), from the server's side."""

from __future__ import annotations

import json
import re
import uuid
from html import unescape
from itertools import pairwise

import pytest

HX = {"HX-Request": "true"}


@pytest.fixture
def console(lightrag_db, tmp_path):
    from tests.db.conftest import make_server

    client, _ = make_server(lightrag_db, tmp_path / "home")
    with client:
        yield client


@pytest.fixture
def store(console):
    """Eighteen entity types (two past the sixteen colours), hubs and leaves, written by the edit API."""
    from tests.db.graph_seed import TYPES

    name = f"g-{uuid.uuid4().hex[:10]}"
    console.post("/api/v1/stores", json={"name": name})
    base = f"/api/v1/stores/{name}/graph"
    for h in range(3):
        console.post(
            f"{base}/entities",
            json={"name": f"Hub {h}", "data": {"entity_type": TYPES[-1 - h], "description": f"Hub {h}."}},
        ).raise_for_status()
        for i in range(5):
            leaf = f"Leaf {h}.{i}"
            kind = TYPES[(h * 5 + i) % len(TYPES)]
            console.post(
                f"{base}/entities", json={"name": leaf, "data": {"entity_type": kind, "description": f"A {kind}."}}
            ).raise_for_status()
            console.post(
                f"{base}/relations",
                json={
                    "source": f"Hub {h}",
                    "target": leaf,
                    "data": {"keywords": "part of", "description": f"{leaf} is part of Hub {h}.", "weight": 2},
                },
            ).raise_for_status()
        if h:
            console.post(
                f"{base}/relations",
                json={
                    "source": f"Hub {h - 1}",
                    "target": f"Hub {h}",
                    "data": {"keywords": "linked", "description": "Hubs link."},
                },
            ).raise_for_status()
    return name


def _data(html: str) -> dict:
    raw = re.search(r'<script type="application/json" id="graph-data">(.*?)</script>', html, re.DOTALL).group(1)
    return json.loads(raw)


def test_summary_counts_and_ranks_types(console, store):
    summary = console.get(f"/api/v1/stores/{store}/graph/summary").json()
    assert summary["entities"] == 18 and summary["relations"] == 17
    counts = [n for _, n in summary["types"]]
    assert counts == sorted(counts, reverse=True) and len(summary["types"]) == 18


def test_start_page(console, store):
    page = console.get(f"/stores/{store}/graph")
    html = unescape(page.text)
    assert page.status_code == 200
    assert re.search(r'<a class="area" href="/stores/[^"]+/graph" aria-current="page">', page.text)
    assert "Choose where to start" in html and "Show the Whole Graph" in html
    # The most connected entities as a short list of links with their counts (DLS: not tags).
    starts = re.findall(r'<ol class="start-list".*?</ol>', page.text, re.DOTALL)[0]
    assert (
        starts.count("<li>") == 7 and "graph?label=Hub+1&amp;depth=2&amp;max=500" in starts and "7 relations" in starts
    )
    assert 'id="graph-data"' not in page.text  # nothing drawn before a start is chosen
    ids = re.findall(r'\sid="([^"]+)"', page.text)
    assert len(ids) == len(set(ids))
    levels = [int(h) for h in re.findall(r"<h([1-6])[\s>]", page.text.split("<main", 1)[1])]
    assert levels[0] == 1 and all(b - a <= 1 for a, b in pairwise(levels))
    csp = page.headers["content-security-policy"]
    assert "worker-src 'self' blob:" in csp and "script-src 'self' 'sha256-" in csp


def test_whole_graph_data_legend_and_status(console, store):
    page = console.get(f"/stores/{store}/graph?label=*&depth=2&max=500")
    html = unescape(page.text)
    data = _data(page.text)
    assert len(data["nodes"]) == 18 and len(data["edges"]) == 17 and data["truncated"] is False
    slots = {n["type"]: n["slot"] for n in data["nodes"]}
    assert sorted(set(slots.values()) - {0}) == list(range(1, 17)) and 0 in slots.values()  # sixteen colours + Other
    hub = next(n for n in data["nodes"] if n["id"] == "Hub 1")
    assert hub["degree"] == 7  # five leaves and two hubs, within the loaded part
    assert "Entity types" in html and ">Other <" in html.replace("Other <span", "Other <")
    assert "Depth 2 · 18 entities · 17 relations" in html
    assert 'id="graph-canvas" tabindex="0" role="application"' in page.text and "graph.js?v=" in page.text
    assert "vendor/graph/graph-bundle.js?v=" in page.text


def test_truncated_table_and_bad_parameters(console, store):
    page = unescape(console.get(f"/stores/{store}/graph?label=*&max=100&depth=9&view=table").text)
    assert 'id="graph-canvas"' not in page and "Entities <span" in page and "Relations <span" in page
    assert "Depth 2 ·" in page  # depth 9 isn't allowed: the default
    assert 'value="100" checked' in page
    small = _data(console.get(f"/stores/{store}/graph?label=*&max=12345").text)
    assert len(small["nodes"]) == 18  # an unknown max falls back to 500


def test_label_not_found_suggests(console, store):
    html = unescape(console.get(f"/stores/{store}/graph?label=Hub").text)
    assert "No entity named “Hub”." in html and "Did you mean" in html and "Hub 0" in html
    assert "Or start from" in html and "Show the Whole Graph" in html  # never a dead end
    nothing = unescape(console.get(f"/stores/{store}/graph?label=Zzzzz").text)
    assert "Nothing in " in nothing and "Or start from" in nothing


def test_suggestions_fall_back_to_shorter_prefixes(console, store):
    names = console.get(f"/stores/{store}/graph/suggest", params={"q": "Hubbbb"}).json()
    assert any(n.startswith("Hub") for n in names)


def test_table_sorting_paging_and_relation_selection(console, store):
    base = f"/stores/{store}/graph?label=*&view=table"
    first_name = r'data-label="Name" class="wrap"><a [^>]*>([^<]+)</a>'
    page = unescape(console.get(base).text)
    assert re.search(first_name, page).group(1) == "Hub 1"  # most relations in view first, by default
    assert 'aria-sort="descending"' in page
    by_name = unescape(console.get(base + "&esort=name&edir=asc").text)
    assert re.search(first_name, by_name).group(1) == "Hub 0"
    paged = unescape(console.get(base + "&eper=10&ep=2").text)
    assert paged.count('data-label="Name"') == 8 and 'aria-label="Pages of entities"' in paged
    weights = unescape(console.get(base + "&rsort=weight").text)  # heaviest first
    first_weight = re.search(r'data-label="Weight" class="num">([^<]+)<', weights).group(1)
    assert float(first_weight) == 2.0 and 'aria-sort="descending"' in weights.split('id="rel-title"')[1]
    to = unescape(console.get(base + "&rsort=to&rdir=desc").text)
    assert re.search(r'data-label="Related Entity" class="wrap"><a [^>]*>([^<]+)</a>', to).group(1) == "Leaf 2.4"
    chosen = unescape(console.get(base + "&rsrc=Hub 0&rtgt=Leaf 0.1").text)
    assert 'class="panel-name">Hub 0' in chosen and 'class="selected" aria-current="true"' in chosen


def test_empty_store(console):
    name = f"g-{uuid.uuid4().hex[:10]}"
    console.post("/api/v1/stores", json={"name": name})
    html = unescape(console.get(f"/stores/{name}/graph").text)
    assert "No entities yet" in html and "Ingest Documents" in html and "graph-bar" not in html


def test_panels(console, store):
    entity = unescape(console.get(f"/stores/{store}/graph/entity", params={"name": "Hub 1"}).text)
    assert '<h2 id="panel-title" class="panel-name">Hub 1</h2>' in entity
    assert 'Relations <span class="count">7' in entity and "Added by a graph edit" in entity and "Leaf 1.0" in entity
    gone = unescape(console.get(f"/stores/{store}/graph/entity", params={"name": "Nobody"}).text)
    assert "“Nobody” isn't in" in gone
    relation = unescape(console.get(f"/stores/{store}/graph/relation", params={"src": "Hub 0", "tgt": "Leaf 0.1"}).text)
    assert (
        "Hub 0" in relation
        and "Leaf 0.1" in relation
        and '<span class="badge">part of</span>' in relation
        and "Weight" in relation
    )
    missing = unescape(console.get(f"/stores/{store}/graph/relation", params={"src": "Hub 0", "tgt": "Hub 2"}).text)
    assert "isn't in" in missing


def test_selection_in_the_url_renders_the_panel(console, store):
    html = unescape(console.get(f"/stores/{store}/graph?label=*&sel=Leaf 2.3").text)
    assert '<h2 id="panel-title" class="panel-name">Leaf 2.3</h2>' in html


def test_suggest(console, store):
    names = console.get(f"/stores/{store}/graph/suggest", params={"q": "hub"}).json()
    assert {"Hub 0", "Hub 1", "Hub 2"} <= set(names)
    assert console.get(f"/stores/{store}/graph/suggest", params={"q": " "}).json() == []


def test_names_cant_break_out_of_the_page(console):
    name = f"g-{uuid.uuid4().hex[:10]}"
    console.post("/api/v1/stores", json={"name": name})
    evil = "</script><script>alert(1)</script>"
    console.post(
        f"/api/v1/stores/{name}/graph/entities",
        json={"name": evil, "data": {"entity_type": "x", "description": "Evil."}},
    ).raise_for_status()
    console.post(
        f"/api/v1/stores/{name}/graph/entities",
        json={"name": "Safe", "data": {"entity_type": "x", "description": "Safe."}},
    ).raise_for_status()
    console.post(
        f"/api/v1/stores/{name}/graph/relations",
        json={"source": evil, "target": "Safe", "data": {"description": "Linked."}},
    ).raise_for_status()
    page = console.get(f"/stores/{name}/graph?label=*").text
    assert "<script>alert(1)</script>" not in page
    assert any(n["id"] == evil for n in _data(page)["nodes"])  # the name survives, escaped in the JSON
