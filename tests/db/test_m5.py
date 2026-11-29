"""M5 from the server's side (C05, m5-plan): resetting a fenced store, aliases and the glossary, the
merge log and undo, resolution jobs, and the legend."""

from __future__ import annotations

import time
import uuid
from html import unescape

import pytest

HX = {"HX-Request": "true"}


@pytest.fixture
def console(lightrag_db, tmp_path):
    from tests.db.conftest import make_server

    client, rag = make_server(lightrag_db, tmp_path / "home")
    with client:
        client.rag = rag
        yield client


def _store(console) -> str:
    name = f"r-{uuid.uuid4().hex[:10]}"
    console.post("/api/v1/stores", json={"name": name}).raise_for_status()
    return name


def _post(console, url, data=None, back=None):
    headers = {**HX, **({"HX-Current-URL": back} if back else {})}
    return console.post(url, data=data or {}, headers=headers)


def _wait(console, run_id):
    while console.get(f"/api/v1/runs/{run_id}").json()["status"] == "running":
        time.sleep(0.05)


# ---- Step 0: a fenced store (LDR-0056) -------------------------------------------------------------


def _set_status(console, store, **fields):
    async def work():
        from lightrag.kg.shared_storage import get_namespace_data

        opened = await console.rag._registry().open(store)
        state = await get_namespace_data("pipeline_status", workspace=opened.rag.workspace)
        state.update(fields)

    console.portal.call(work)


def test_fenced_store_is_shown_and_reset(console):
    store = _store(console)
    console.get(f"/api/v1/stores/{store}/pipeline").raise_for_status()  # opens the store
    _set_status(
        console,
        store,
        busy=True,
        recovery_required={"kind": "delete_interrupted", "message": "a delete was cut short"},
    )
    state = console.get(f"/api/v1/stores/{store}/pipeline").json()
    assert state["recovery_required"] is True and state["recovery_kind"] == "delete_interrupted"
    page = unescape(console.get(f"/stores/{store}/overview").text)
    assert "Writes to this store are stopped" in page and "Reset the Store&#39;s Pipeline" not in page
    assert "Reset the Store's Pipeline" in page and 'id="reset-confirm"' in page
    # The API wants confirm; then the fence and busy are gone.
    assert console.post(f"/api/v1/stores/{store}/pipeline/reset", json={}).status_code == 422
    result = console.post(f"/api/v1/stores/{store}/pipeline/reset", json={"confirm": True}).json()
    assert result["status"] == "reset"
    state = console.get(f"/api/v1/stores/{store}/pipeline").json()
    assert state["recovery_required"] is False and state["busy"] is False
    again = console.post(f"/api/v1/stores/{store}/pipeline/reset", json={"confirm": True}).json()
    assert again["status"] == "no_recovery_required"


def test_busy_without_a_run_offers_stop(console):
    store = _store(console)
    console.get(f"/api/v1/stores/{store}/pipeline").raise_for_status()
    _set_status(console, store, busy=True, latest_message="Processing 3 documents")
    page = unescape(console.get(f"/stores/{store}/overview").text)
    assert "the console didn&#39;t start" in page or "the console didn't start" in page
    assert 'id="stop-confirm"' in page and "Processing 3 documents" in page
    response = _post(console, f"/stores/{store}/pipeline/stop", back=f"/stores/{store}/overview")
    assert response.status_code == 204 and response.headers["HX-Redirect"] == f"/stores/{store}/overview"
    _set_status(console, store, busy=False, cancellation_requested=False)


# ---- Step 1: aliases and the glossary -------------------------------------------------------------


def _ingest(console, store, text, source="help/a"):
    run = console.post(
        f"/api/v1/stores/{store}/documents/text",
        json={"texts": [{"source_id": source, "text": text, "title": source}], "redact": "never"},
    ).json()["run_id"]
    _wait(console, run)


def test_alias_rules_and_ingest_hook(console):
    store = _store(console)
    base = f"/api/v1/stores/{store}/aliases"
    added = console.post(base, json={"alias": "CHC", "canonical": "Customer Help Center"})
    assert added.status_code == 201 and added.json()["source"] == "manual"
    # The rules: no alias of itself, no chain either way, one canonical per name; adding again is a no-op.
    assert console.post(base, json={"alias": "chc", "canonical": "Customer Help Center"}).status_code == 201
    for alias, canonical, why in (
        ("CHC", "Card Dispute", "already an alias of"),
        ("Help Desk", "CHC", "is itself an alias of"),
        ("Customer Help Center", "Merchant", "canonical name of other aliases"),
        ("Merchant", "merchant", "an alias of itself"),
    ):
        refused = console.post(base, json={"alias": alias, "canonical": canonical})
        assert refused.status_code == 422 and why in refused.json()["error"]["message"], (alias, refused.text)
    # Ingest: the extraction hook renames CHC to its canonical entity.
    _ingest(console, store, "The CHC handles every Chargeback for the Merchant.")
    labels = console.get(f"/api/v1/stores/{store}/graph/labels/all").json()
    assert "Customer Help Center" in labels and "CHC" not in labels
    assert console.post(f"{base}/remove", json={"alias": "CHC"}).json() == {"removed": True}
    assert console.get(base).json() == []


def test_glossary_plan_then_import(console):
    store = _store(console)
    _ingest(console, store, "The Merchant files a Chargeback.")  # Merchant exists: its type is set
    csv_text = "canonical,alias,type\nCustomer Help Center,CHC,organization\nCustomer Help Center,Help Centre,\nMerchant,Seller,role\nCHC,Help Desk,\n"
    base = f"/api/v1/stores/{store}/aliases/import"
    plan = console.post(base, json={"text": csv_text, "format": "csv"}).json()
    assert plan["applied"] is False and len(plan["added"]) == 3
    assert plan["refused"][0]["alias"] == "Help Desk" and "is itself an alias" in plan["refused"][0]["reason"]
    assert plan["types"] == {"Merchant": "role"}  # Customer Help Center doesn't exist yet
    assert console.get(f"/api/v1/stores/{store}/aliases").json() == []  # a plan changes nothing
    done = console.post(base, json={"text": csv_text, "format": "csv", "apply": True}).json()
    assert done["applied"] is True
    rows = console.get(f"/api/v1/stores/{store}/aliases").json()
    assert {r["alias"] for r in rows} == {"CHC", "Help Centre", "Seller"} and {r["source"] for r in rows} == {
        "glossary"
    }
    merchant = console.get(f"/api/v1/stores/{store}/graph/entities/Merchant").json()
    assert merchant["entity_type"] == "role"
    again = console.post(base, json={"text": csv_text, "format": "csv"}).json()
    assert again["added"] == [] and len(again["unchanged"]) == 3
    yaml_text = "- canonical: Card Dispute\n  aliases: [Dispute, Chargeback Dispute]\n"
    assert len(console.post(base, json={"text": yaml_text, "format": "yaml"}).json()["added"]) == 2
    bad = console.post(base, json={"text": "only-one-cell\n", "format": "csv"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "glossary_invalid"


def test_aliases_cli(cli, tmp_path):
    store = f"c-{uuid.uuid4().hex[:8]}"
    assert cli("stores", "create", store)[0] == 0
    glossary = tmp_path / "g.yaml"
    glossary.write_text("- canonical: Customer Help Center\n  aliases: [CHC]\n")
    code, out, _ = cli("aliases", "import", str(glossary), "--store", store)
    assert code == 0 and "would add 1" in out and "add --apply" in out
    assert cli("aliases", "import", str(glossary), "--store", store, "--apply")[0] == 0
    code, out, _ = cli("aliases", "list", "--store", store)
    assert "CHC  →  Customer Help Center  (glossary)" in out
    code, _, err = cli("aliases", "add", "Help Desk", "CHC", "--store", store)
    assert code == 2 and "is itself an alias of" in err
    assert cli("aliases", "remove", "CHC", "--store", store)[0] == 0


# ---- Step 2: the merge log and undo ----------------------------------------------------------------


def _entity(console, store, name, kind="concept"):
    console.post(
        f"/api/v1/stores/{store}/graph/entities",
        json={"name": name, "data": {"entity_type": kind, "description": f"{name} described."}},
    ).raise_for_status()


def _relate(console, store, a, b, keywords="near"):
    console.post(
        f"/api/v1/stores/{store}/graph/relations",
        json={"source": a, "target": b, "data": {"keywords": keywords, "description": f"{a} and {b}.", "weight": 2}},
    ).raise_for_status()


def _neighbours(console, store, name):
    return set(console.get(f"/api/v1/stores/{store}/graph/entities/{name}").json()["neighbours"])


def test_merge_is_logged_aliased_and_undone(console):
    store = _store(console)
    for n in ("Card Member", "Cardmember", "Merchant", "Dispute", "Fee"):
        _entity(console, store, n)
    _relate(console, store, "Card Member", "Merchant")
    _relate(console, store, "Cardmember", "Dispute", "files")
    _relate(console, store, "Cardmember", "Card Member", "same")
    _relate(console, store, "Card Member", "Fee")
    merged = console.post(
        f"/api/v1/stores/{store}/graph/entities/merge", json={"sources": ["Cardmember"], "target": "Card Member"}
    ).json()
    assert merged["merge_id"]
    assert _neighbours(console, store, "Card Member") == {"Merchant", "Dispute", "Fee"}
    aliases = console.get(f"/api/v1/stores/{store}/aliases").json()
    assert [(a["alias"], a["canonical"], a["source"]) for a in aliases] == [("Cardmember", "Card Member", "merge")]
    log = console.get(f"/api/v1/stores/{store}/merges").json()
    assert log[0]["sources"] == ["Cardmember"] and log[0]["merged_by"] == "api" and log[0]["blocked_by"] is None
    undone = console.post(f"/api/v1/stores/{store}/merges/{merged['merge_id']}/undo").json()
    assert undone["undone_at"]
    assert _neighbours(console, store, "Cardmember") == {"Dispute", "Card Member"}
    assert _neighbours(console, store, "Card Member") == {"Merchant", "Fee", "Cardmember"}
    restored = console.get(f"/api/v1/stores/{store}/graph/entities/Cardmember").json()
    assert restored["description"] == "Cardmember described." and restored["entity_type"] == "concept"
    assert console.get(f"/api/v1/stores/{store}/aliases").json() == []
    again = console.post(f"/api/v1/stores/{store}/merges/{merged['merge_id']}/undo")
    assert again.status_code == 422 and "already undone" in again.json()["error"]["message"]


def test_undo_refused_after_a_later_merge_and_new_target_removed(console):
    store = _store(console)
    for n in ("A1", "A2", "A3"):
        _entity(console, store, n)
    _relate(console, store, "A1", "A2")
    first = console.post(
        f"/api/v1/stores/{store}/graph/entities/merge", json={"sources": ["A2"], "target": "A1"}
    ).json()
    second = console.post(
        f"/api/v1/stores/{store}/graph/entities/merge", json={"sources": ["A1"], "target": "A3"}
    ).json()
    log = {m["merge_id"]: m for m in console.get(f"/api/v1/stores/{store}/merges").json()}
    assert (
        "undo that one first" in log[first["merge_id"]]["blocked_by"] and log[second["merge_id"]]["blocked_by"] is None
    )
    refused = console.post(f"/api/v1/stores/{store}/merges/{first['merge_id']}/undo")
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "undo_refused"
    # The alias A2 → A1 now means A3 (no chain); undoing the second merge puts it back.
    aliases = {a["alias"]: a["canonical"] for a in console.get(f"/api/v1/stores/{store}/aliases").json()}
    assert aliases == {"A2": "A3", "A1": "A3"}
    console.post(f"/api/v1/stores/{store}/merges/{second['merge_id']}/undo").raise_for_status()
    aliases = {a["alias"]: a["canonical"] for a in console.get(f"/api/v1/stores/{store}/aliases").json()}
    assert aliases == {"A2": "A1"}
    console.post(f"/api/v1/stores/{store}/merges/{first['merge_id']}/undo").raise_for_status()
    # A merge into a new name: undo removes the entity it created.
    created = console.post(
        f"/api/v1/stores/{store}/graph/entities/merge",
        json={"sources": ["A1", "A2"], "target": "A-merged", "target_data": {"description": "Both."}},
    ).json()
    console.post(f"/api/v1/stores/{store}/merges/{created['merge_id']}/undo").raise_for_status()
    labels = console.get(f"/api/v1/stores/{store}/graph/labels/all").json()
    assert {"A1", "A2", "A3"} <= set(labels) and "A-merged" not in labels


# ---- Step 3: resolution ---------------------------------------------------------------------------

CARD = "A charge card a company gives its employees for business travel and expenses."


def _seed_duplicates(console, store):
    for name, kind, text in (
        ("Customer Help Center", "organization", "The team that answers card members."),
        ("CHC", "organization", "Answers questions."),
        ("Merchant", "role", "A business that accepts the card."),
        ("Chargeback", "process", "Money returned after a dispute."),
        ("Chargebacks", "process", "Disputed charges reversed."),
        ("Card Member", "role", "A person who holds the card."),
        ("Cardmember", "role", "The card's holder."),
        ("Corporate Card", "product", CARD),
        ("Company Card", "product", CARD),
        ("Bank Account Number", "data", "Digits that identify an account."),
        ("BAN", "data", "A ban on a merchant."),
    ):
        console.post(
            f"/api/v1/stores/{store}/graph/entities",
            json={"name": name, "data": {"entity_type": kind, "description": text}},
        ).raise_for_status()
    _relate(console, store, "Customer Help Center", "Merchant")
    _relate(console, store, "CHC", "Merchant")


def _resolve(console, store, **body):
    job_id = console.post(f"/api/v1/stores/{store}/resolution/jobs", json=body).json()["job_id"]
    for _ in range(400):
        job = console.get(f"/api/v1/stores/{store}/resolution/jobs/{job_id}").json()
        if job["status"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("the search didn't finish")


def _groups(console, store, job_id):
    return console.get(f"/api/v1/stores/{store}/resolution/jobs/{job_id}/candidates").json()["candidates"]


def test_resolution_finds_each_kind_and_decides(console):
    store = _store(console)
    _seed_duplicates(console, store)
    scope = console.get(f"/api/v1/stores/{store}/resolution/scope").json()
    assert scope["entities"] == 11 and scope["running"] is None
    job = _resolve(console, store)
    assert job["status"] == "succeeded", job
    groups = {tuple(g["names"]): g for g in _groups(console, store, job["job_id"])}
    sources = {names: {e["source"] for e in g["evidence"]} for names, g in groups.items()}
    assert sources[("CHC", "Customer Help Center")] >= {"acronym"}
    assert "shares neighbours" in groups[("CHC", "Customer Help Center")]["evidence"][0]["detail"]
    assert "name" in sources[("Chargeback", "Chargebacks")] and "name" in sources[("Card Member", "Cardmember")]
    assert "meaning" in sources[("Company Card", "Corporate Card")]
    weak = groups[("BAN", "Bank Account Number")]
    assert weak["score"] == 0.6 and "share nothing" in weak["evidence"][0]["detail"]
    assert job["counts"]["groups"] == len(groups) and job["counts"]["judged"] == 0

    # Accept merges (logged, with the job); reject is remembered; remove takes one name out.
    def gid(names):
        return groups[names]["group_id"]

    base = f"/api/v1/stores/{store}/resolution/jobs/{job['job_id']}/candidates"
    accepted = console.post(
        f"{base}/{gid(('CHC', 'Customer Help Center'))}/decision",
        json={"action": "accept", "canonical": "Customer Help Center"},
    ).json()
    assert accepted["decision"] == "accepted" and accepted["canonical"] == "Customer Help Center"
    merges = console.get(f"/api/v1/stores/{store}/merges").json()
    assert merges[0]["job_id"] == job["job_id"] and merges[0]["sources"] == ["CHC"]
    assert (
        console.post(f"{base}/{gid(('BAN', 'Bank Account Number'))}/decision", json={"action": "reject"}).json()[
            "decision"
        ]
        == "rejected"
    )
    again = console.post(
        f"{base}/{gid(('BAN', 'Bank Account Number'))}/decision", json={"action": "accept", "canonical": "BAN"}
    )
    assert again.status_code == 422 and again.json()["error"]["code"] == "decision_refused"
    removed = console.post(
        f"{base}/{gid(('Chargeback', 'Chargebacks'))}/decision", json={"action": "remove", "name": "Chargebacks"}
    ).json()
    assert removed["decision"] == "rejected"
    # A second search: rejected pairs aren't proposed, merged names are gone, the first's open groups go stale.
    second = _resolve(console, store)
    names = {tuple(g["names"]) for g in _groups(console, store, second["job_id"])}
    assert ("BAN", "Bank Account Number") not in names and ("Chargeback", "Chargebacks") not in names
    assert not any("CHC" in n for n in names) and ("Card Member", "Cardmember") in names
    first = console.get(f"{base}?decision=stale").json()
    assert first["total"] >= 1


def test_resolution_judge(console):
    store = _store(console)
    _seed_duplicates(console, store)
    job = _resolve(console, store, sources=["name"], judge=True, judge_max=1)
    assert job["counts"]["judged"] == 1 and job["options"] == {"sources": ["name"], "judge": True, "judge_max": 1}
    top = _groups(console, store, job["job_id"])[0]
    assert top["verdict"]["same"] is True and top["verdict"]["canonical"] in top["names"]
    page = unescape(console.get(f"/stores/{store}/graph/resolve?job={job['job_id']}").text)
    assert "Merge the 1 the Model Called the Same" in page and 'id="judged-confirm"' in page
    merged = _post(console, f"/stores/{store}/graph/resolve/{job['job_id']}/accept-judged")
    assert merged.status_code == 204
    assert console.get(f"/api/v1/stores/{store}/merges").json()[0]["sources"] == [
        n for n in top["names"] if n != top["verdict"]["canonical"]
    ]
    assert console.post(f"/api/v1/stores/{store}/resolution/jobs", json={"sources": []}).status_code == 422


def test_resolve_and_reset_cli(cli):
    store = f"c-{uuid.uuid4().hex[:8]}"
    assert cli("stores", "create", store)[0] == 0
    code, out, _ = cli("resolve", "--store", store, "--source", "name")
    assert code == 0 and "0 groups to review" in out
    code, out, _ = cli("stores", "reset", "--store", store)
    assert code == 0 and "isn't fenced" in out


# ---- Step 4: the legend ---------------------------------------------------------------------------


def _guidance(console, store):
    async def work():
        opened = await console.rag._registry().open(store)
        return opened.rag.addon_params.get("entity_types_guidance")

    return console.portal.call(work)


def test_legend_guides_extraction_colours_and_maps(console):
    store = _store(console)
    for name, kind in (("Alpha", "organisation"), ("Beta", "organisation"), ("Gamma", "place"), ("Delta", "person")):
        _entity(console, store, name, kind)
    legend = [
        {"name": "Organization", "description": "Companies and teams.", "slot": 3},
        {"name": "Natural Object", "description": "Things in nature.", "slot": 1},
        {"name": "Person", "description": "People.", "slot": None},
    ]
    assert console.put(f"/api/v1/stores/{store}/legend", json=legend).status_code == 200
    text = _guidance(console, store)
    assert text.startswith("Classify each entity using one of the following types. If no type fits, use `Other`.")
    assert "- Organization: Companies and teams." in text and "- Natural Object: Things in nature." in text
    got = console.get(f"/api/v1/stores/{store}/legend").json()
    assert [t["name"] for t in got["types"]] == ["Organization", "Natural Object", "Person"]
    in_graph = {r["type"]: r for r in got["in_graph"]}
    assert in_graph["organisation"]["in_legend"] is False and in_graph["person"]["in_legend"] is True
    # Map the British spelling onto the legend's type: counted, then applied.
    body = {"mapping": {"organisation": "Organization"}}
    assert console.post(f"/api/v1/stores/{store}/legend/map-types", json=body).json() == {
        "counts": {"organisation": 2},
        "applied": False,
    }
    console.post(f"/api/v1/stores/{store}/legend/map-types", json={**body, "apply": True}).raise_for_status()
    assert console.get(f"/api/v1/stores/{store}/graph/entities/Alpha").json()["entity_type"] == "organization"
    # Colours follow the legend: Organization is slot 3, Person has no colour ("Other").
    frag = console.get(f"/stores/{store}/graph/fragment", params={"label": "*", "depth": 1}).json()
    slots = {n["id"]: n["slot"] for n in frag["nodes"]}
    assert slots["Alpha"] == 3 and slots["Delta"] == 0 and slots["Gamma"] == 0
    # The rules.
    for bad, why in (
        ([{"name": "Person", "slot": 1}, {"name": "person", "slot": 2}], "the same type to LightRAG"),
        ([{"name": "A", "slot": 1}, {"name": "B", "slot": 1}], "the same colour"),
        ([{"name": "Other"}], "always there"),
    ):
        refused = console.put(f"/api/v1/stores/{store}/legend", json=bad)
        assert refused.status_code == 422 and why in refused.json()["error"]["message"], refused.text
    bad_map = console.post(f"/api/v1/stores/{store}/legend/map-types", json={"mapping": {"place": "Planet"}})
    assert bad_map.status_code == 422 and "isn't a legend type" in bad_map.json()["error"]["message"]
    # The second palette: slots 9–16 are colours too (stored through migration 0007); 17 isn't.
    ring = [{"name": "Organization", "slot": 16}, {"name": "Person", "slot": 9}]
    assert console.put(f"/api/v1/stores/{store}/legend", json=ring).status_code == 200
    frag = console.get(f"/stores/{store}/graph/fragment", params={"label": "*", "depth": 1}).json()
    assert {n["id"]: n["slot"] for n in frag["nodes"]}["Alpha"] == 16
    page = console.get(f"/stores/{store}/graph/legend").text
    assert "Raspberry ring" in page and "Jade ring" in page and 'class="swatch cat-16"' in page
    assert console.put(f"/api/v1/stores/{store}/legend", json=[{"name": "A", "slot": 17}]).status_code == 422
    # Removing the legend gives LightRAG its own types back.
    console.put(f"/api/v1/stores/{store}/legend", json=[]).raise_for_status()
    assert _guidance(console, store) is None


def test_legend_cli(cli, tmp_path):
    store = f"c-{uuid.uuid4().hex[:8]}"
    assert cli("stores", "create", store)[0] == 0
    code, out, _ = cli("legend", "set", "lightrag", "--store", store)
    assert code == 0 and "the legend has 11 types" in out
    code, out, _ = cli("legend", "show", "--store", store)
    assert "1  Person: Human individuals" in out
    legend = tmp_path / "legend.yaml"
    legend.write_text("- {name: Program, description: A card program., slot: 2}\n")
    assert "the legend has 1 types" in cli("legend", "set", str(legend), "--store", store)[1]
    code, out, _ = cli("legend", "map", "concept", "Program", "--store", store)
    assert code == 0 and "would retype 0 entities" in out


# ---- The console pages ----------------------------------------------------------------------------


def test_console_resolve_review_merge_and_undo(console):
    store = _store(console)
    _seed_duplicates(console, store)
    page = unescape(console.get(f"/stores/{store}/graph/resolve").text)
    assert "Find duplicates" in page and "11 entities" in page and 'aria-current="page">Duplicates' in page
    form = {"source-name": "on", "source-acronym": "on"}
    started = _post(console, f"/stores/{store}/graph/resolve/start", form)
    assert started.status_code == 204 and "?job=" in started.headers["HX-Redirect"]
    job_id = started.headers["HX-Redirect"].split("job=")[1]
    for _ in range(200):
        if console.get(f"/api/v1/stores/{store}/resolution/jobs/{job_id}").json()["status"] != "running":
            break
        time.sleep(0.05)
    page = unescape(console.get(f"/stores/{store}/graph/resolve?job={job_id}").text)
    assert "Groups found" in page and "CHC · Customer Help Center" in page and "Search again" in page
    groups = _groups(console, store, job_id)
    chc = next(g for g in groups if g["names"] == ["CHC", "Customer Help Center"])
    review = unescape(console.get(f"/stores/{store}/graph/resolve/{job_id}/{chc['group_id']}").text)
    assert "Why they were found" in review and "Merge Into the Chosen Name" in review
    assert 'value="Customer Help Center" aria-describedby="canonical-hint" checked' in review
    done = _post(
        console,
        f"/stores/{store}/graph/resolve/{job_id}/{chc['group_id']}/decide",
        {
            "action": "accept",
            "canonical": "Customer Help Center",
            "back": f"/stores/{store}/graph/resolve?job={job_id}",
        },
    )
    assert done.status_code == 204 and f"/graph/resolve/{job_id}/" in done.headers["HX-Redirect"]  # the next group
    # Not the Same, then Review Again: the pair can be proposed again.
    other = next(g for g in groups if g["names"] != ["CHC", "Customer Help Center"])
    _post(console, f"/stores/{store}/graph/resolve/{job_id}/{other['group_id']}/decide", {"action": "reject"})
    listed = unescape(console.get(f"/stores/{store}/graph/resolve?job={job_id}&decision=rejected").text)
    assert "Review Again" in listed and '<th scope="col">Change</th>' in listed
    back = _post(console, f"/stores/{store}/graph/resolve/{job_id}/{other['group_id']}/decide", {"action": "reopen"})
    assert back.status_code == 204
    reopened = console.get(f"/api/v1/stores/{store}/resolution/jobs/{job_id}/candidates?decision=pending").json()
    assert other["group_id"] in [g["group_id"] for g in reopened["candidates"]]
    merges = unescape(console.get(f"/stores/{store}/graph/merges").text)
    assert "A duplicate search" in merges and 'id="undo-' in merges
    merge_id = console.get(f"/api/v1/stores/{store}/merges").json()[0]["merge_id"]
    undone = _post(console, f"/stores/{store}/graph/merges/{merge_id}/undo", back=f"/stores/{store}/graph/merges")
    assert undone.status_code == 204
    assert "CHC" in console.get(f"/api/v1/stores/{store}/graph/labels/all").json()
    assert "Undone" in unescape(console.get(f"/stores/{store}/graph/merges").text)


def test_console_merge_by_hand(console):
    store = _store(console)
    for n in ("Card Member", "Cardmember", "card members", "Merchant", "Dispute"):
        _entity(console, store, n)
    _relate(console, store, "Card Member", "Merchant")
    _relate(console, store, "Card Member", "Dispute")
    _relate(console, store, "Cardmember", "Dispute", "files")
    base = f"/stores/{store}/graph/merges"
    page = unescape(console.get(base).text)
    assert "Merge entities yourself" in page and "Add at least two entities" in page and "Past merges" in page
    # Suggestions carry the type and relation count.
    found = console.get(f"{base}/suggest", params={"q": "Card"}).json()
    assert {"name": "Card Member", "type": "concept", "degree": 2} in found
    assert console.get(f"{base}/suggest", params={"q": " "}).json() == []
    # Adding: an unknown name is refused in place with look-alikes; a known one is added (303).
    nope = unescape(console.get(base, params={"add": "Card Membr"}).text)
    assert "No entity is named Card Membr." in nope and 'aria-invalid="true"' in nope and "Did you mean" in nope
    assert "None picked yet." in nope
    added = console.get(base, params={"add": "Card Member"}, follow_redirects=False)
    assert added.status_code == 303 and added.headers["location"] == f"{base}?pick=Card+Member"
    picked = [("pick", "Card Member"), ("pick", "Cardmember")]
    again = unescape(console.get(base, params=[*picked, ("add", "Cardmember")]).text)
    assert "Cardmember is already picked." in again
    listed = unescape(console.get(base, params=[*picked, ("pick", "Gone"), ("pick", "Card Member")]).text)
    assert "Gone isn't in" in listed and "Review and Merge 2" in listed
    assert "2 of 10 picked." in listed and "Card Member: concept, 2 relations" in listed
    many = unescape(console.get(base, params=[("pick", f"E{i}") for i in range(12)]).text)
    assert many.count('type="hidden" name="pick"') == 0  # none exist; at most ten are ever read
    # Review: fewer than two goes back; three side by side, the most related one chosen to start.
    alone = console.get(f"{base}/review", params={"pick": "Card Member"}, follow_redirects=False)
    assert alone.status_code == 303 and alone.headers["location"] == f"{base}?pick=Card+Member"
    three = [*picked, ("pick", "card members")]
    review = unescape(console.get(f"{base}/review", params=three).text)
    assert "The name that stays" in review and "Leave Out" in review and "Merge Into the Chosen Name" in review
    assert 'value="Card Member" aria-describedby="canonical-hint" checked' in review
    assert "· concept · 2 relations · most relations" in review
    kept = unescape(console.get(f"{base}/review", params=[*three, ("keep", "Cardmember")]).text)
    assert 'value="Cardmember" aria-describedby="canonical-hint" checked' in kept
    # Merging: the name that stays must be one of them; then it is merged, logged and undoable.
    form = {"pick": [v for _, v in three]}
    refused = _post(console, f"{base}/merge", {**form, "canonical": "Merchant"})
    assert refused.status_code == 204 and "/merges/review?" in refused.headers["HX-Redirect"]
    done = _post(console, f"{base}/merge", {**form, "canonical": "Card Member"})
    assert done.status_code == 204 and done.headers["HX-Redirect"] == base
    assert _neighbours(console, store, "Card Member") == {"Merchant", "Dispute"}
    labels = console.get(f"/api/v1/stores/{store}/graph/labels/all").json()
    assert "Cardmember" not in labels and "card members" not in labels
    log = console.get(f"/api/v1/stores/{store}/merges").json()[0]
    assert log["target"] == "Card Member" and sorted(log["sources"]) == ["Cardmember", "card members"]
    assert log["merged_by"] == "console"
    gone = _post(console, f"{base}/merge", {**form, "canonical": "Card Member"})
    assert "/merges/review?" in gone.headers["HX-Redirect"]  # they've been merged since


def test_console_aliases_and_glossary(console):
    store = _store(console)
    page = unescape(console.get(f"/stores/{store}/graph/aliases").text)
    assert "Add an alias" in page and "Import a glossary" in page and "None yet." in page
    bad = _post(console, f"/stores/{store}/graph/aliases/add", {"alias": "CHC", "canonical": "chc"})
    assert bad.status_code == 200 and bad.headers["HX-Retarget"] == "#alias-form" and "an alias of itself" in bad.text
    ok = _post(console, f"/stores/{store}/graph/aliases/add", {"alias": "CHC", "canonical": "Customer Help Center"})
    assert ok.status_code == 204
    plan = console.post(
        f"/stores/{store}/graph/aliases/import",
        files={"glossary": ("g.csv", b"Customer Help Center,Help Centre\nCHC,Help Desk\n", "text/csv")},
        headers=HX,
    )
    assert "1 alias would be added." in unescape(plan.text) and "is itself an alias of" in unescape(plan.text)
    applied = _post(
        console,
        f"/stores/{store}/graph/aliases/import",
        {"text": "Customer Help Center,Help Centre\n", "fmt": "csv", "apply": "yes"},
    )
    assert applied.status_code == 204
    listed = unescape(console.get(f"/stores/{store}/graph/aliases?q=centre").text)
    assert "Help Centre" in listed and "CHC" not in listed.split("Aliases <span")[1].split("</table>")[0]
    removed = _post(console, f"/stores/{store}/graph/aliases/remove", {"alias": "CHC"})
    assert removed.status_code == 204
    assert [a["alias"] for a in console.get(f"/api/v1/stores/{store}/aliases").json()] == ["Help Centre"]


def test_console_legend_save_and_map(console):
    store = _store(console)
    for name, kind in (("Alpha", "organisation"), ("Beta", "person")):
        _entity(console, store, name, kind)
    page = unescape(console.get(f"/stores/{store}/graph/legend").text)
    assert "has no legend: LightRAG's own types are used" in page and 'value="NaturalObject"' in page
    form = {
        "row": ["0", "5"],
        "name-0": "Organization",
        "description-0": "Teams.",
        "slot-0": "2",
        "name-5": "Person",
        "description-5": "People.",
        "slot-5": "2",
    }
    clash = console.post(f"/stores/{store}/graph/legend/save", data=form, headers=HX)
    assert clash.headers["HX-Retarget"] == "#legend-form" and "have the same colour" in unescape(clash.text)
    form["slot-5"] = ""
    assert console.post(f"/stores/{store}/graph/legend/save", data=form, headers=HX).status_code == 204
    page = unescape(console.get(f"/stores/{store}/graph/legend").text)
    assert "Types in the graph" in page and "organisation" in page and 'name="map:organisation"' in page
    mapped = _post(console, f"/stores/{store}/graph/legend/map", {"map:organisation": "Organization"})
    assert mapped.status_code == 204
    assert console.get(f"/api/v1/stores/{store}/graph/entities/Alpha").json()["entity_type"] == "organization"
    assert "Every type on" in unescape(console.get(f"/stores/{store}/graph/legend").text)


# ---- Critique B's findings, as regressions -----------------------------------------------------------


def test_merge_repoints_aliases_by_key_and_undo_restores_them(console):
    from ailn_graphrag.bridge import compile_aliases

    store = _store(console)
    for n in ("CHC", "Customer Help Center", "Merchant"):
        _entity(console, store, n)
    base = f"/api/v1/stores/{store}/aliases"
    # An alias whose canonical differs from the entity only by case, and one for the target's name.
    console.post(base, json={"alias": "Help Desk", "canonical": "chc"}).raise_for_status()
    console.post(base, json={"alias": "Customer Help Center", "canonical": "Merchant"}).raise_for_status()
    merged = console.post(
        f"/api/v1/stores/{store}/graph/entities/merge", json={"sources": ["CHC"], "target": "Customer Help Center"}
    ).json()
    rows = {a["alias"]: (a["canonical"], a["source"]) for a in console.get(base).json()}
    assert rows == {"Help Desk": ("Customer Help Center", "manual"), "CHC": ("Customer Help Center", "merge")}
    compile_aliases({a: c for a, (c, _) in rows.items()})  # no chain: ingest keeps working
    console.post(f"/api/v1/stores/{store}/merges/{merged['merge_id']}/undo").raise_for_status()
    rows = {a["alias"]: (a["canonical"], a["source"]) for a in console.get(base).json()}
    assert rows == {"Help Desk": ("chc", "manual"), "Customer Help Center": ("Merchant", "manual")}


def test_undo_checks_everything_before_writing(console):
    store = _store(console)
    for n in ("B1", "B2", "B3"):
        _entity(console, store, n)
    merged = console.post(
        f"/api/v1/stores/{store}/graph/entities/merge", json={"sources": ["B1", "B2"], "target": "B3"}
    ).json()
    _entity(console, store, "B2")  # one source exists again
    refused = console.post(f"/api/v1/stores/{store}/merges/{merged['merge_id']}/undo")
    assert refused.status_code == 422 and "B2 exists again" in refused.json()["error"]["message"]
    assert "B1" not in console.get(f"/api/v1/stores/{store}/graph/labels/all").json()  # nothing half-done


def test_rejection_keys_in_byte_order(console):
    store = _store(console)

    async def work():
        await console.rag.resolution._reject(store, ["co-op"], ["coal"], "python")
        return await console.rag.resolution.pool.fetch(
            "SELECT a_key, b_key FROM ailn.resolution_rejection WHERE store = $1", store
        )

    assert [tuple(r) for r in console.portal.call(work)] == [("co-op", "coal")]
