"""A store with a varied graph for the Graph page's tests: eighteen entity types (the sixteen
colours, 9–16 drawn as rings, and two beyond them, so "Other" shows), hubs and leaves, relations with keywords and weights. Written through
the graph edit API, so no model is needed."""

from __future__ import annotations

import time
import uuid

import httpx

H = {"X-AILN-Client": "tests"}
TYPES = [
    *("organization", "person", "product", "event", "concept", "location", "process", "document", "rule", "fee"),
    *("account", "card", "merchant", "dispute", "policy", "channel", "region", "team"),
]


def seed_graph(site: str, *, hubs: int = 4, leaves: int = 6, prefix: str = "g") -> str:
    name = f"{prefix}-{uuid.uuid4().hex[:8]}"
    httpx.post(f"{site}/api/v1/stores", json={"name": name}, headers=H).raise_for_status()
    # One real document so the store isn't empty of documents.
    run_id = httpx.post(
        f"{site}/api/v1/stores/{name}/documents/text",
        json={
            "texts": [
                {
                    "source_id": "help/seed",
                    "text": "The CHC handles every Chargeback for the Merchant.",
                    "title": "Seed",
                }
            ],
            "redact": "never",
        },
        headers=H,
    ).json()["run_id"]
    while httpx.get(f"{site}/api/v1/runs/{run_id}").json()["status"] == "running":
        time.sleep(0.05)
    base = f"{site}/api/v1/stores/{name}/graph"
    k = 0
    for h in range(hubs):
        hub = f"Hub {h}"
        httpx.post(
            f"{base}/entities",
            json={
                "name": hub,
                "data": {
                    "entity_type": TYPES[-1 - h % len(TYPES)],
                    "description": f"Hub number {h}, connected to many.",
                },
            },
            headers=H,
        ).raise_for_status()
        for i in range(leaves):
            leaf = f"Leaf {h}.{i}"
            kind = TYPES[(h * leaves + i) % len(TYPES)]
            httpx.post(
                f"{base}/entities",
                json={"name": leaf, "data": {"entity_type": kind, "description": f"A {kind} attached to {hub}."}},
                headers=H,
            ).raise_for_status()
            httpx.post(
                f"{base}/relations",
                json={
                    "source": hub,
                    "target": leaf,
                    "data": {
                        "keywords": f"part of, {kind}",
                        "description": f"{leaf} belongs to {hub}.",
                        "weight": 1 + (k % 5),
                    },
                },
                headers=H,
            ).raise_for_status()
            k += 1
        if h:
            httpx.post(
                f"{base}/relations",
                json={
                    "source": f"Hub {h - 1}",
                    "target": hub,
                    "data": {"keywords": "linked", "description": "Hubs link in a chain.", "weight": 3},
                },
                headers=H,
            ).raise_for_status()
    return name
