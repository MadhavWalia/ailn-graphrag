"""`python -m demo scout` against a live server (LDR-0065)."""

from __future__ import annotations

import time

import httpx

from demo import local, scout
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
