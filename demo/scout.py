"""Scout a store for the demo (LDR-0065): run once against the real store, then pick.

For a question it prints the articles the answer would draw on (article A must be one of them),
the terms worth searching in the graph scene, and the strongest pending duplicate groups. With
``write`` it drafts ``demo/chc.local.yml`` from the best picks.

It talks to a running server over HTTP, prints to the terminal only, and changes nothing in the
store: retrieval asks the model for the question's keywords, once (LightRAG caches them).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import yaml

from demo.local import LOCAL
from demo.story import StoryError

HEADERS = {"X-AILN-Client": "demo"}
MODE = "mix"  # the console's Ask default (console/query.py), so the sources match the video's
SHORT = 3  # chunks: an article this short fits the explainer's passages on one screen


@dataclass
class Article:
    doc_id: str
    title: str
    chunks: int
    entities: list[str]
    relations: int
    status: str = "processed"


@dataclass
class Findings:
    documents: int
    entities: int
    relations: int
    articles: list[Article] = field(default_factory=list)
    terms: list[str] = field(default_factory=list)
    groups: list[dict[str, Any]] = field(default_factory=list)
    search_hint: str | None = None

    @property
    def article(self) -> Article | None:
        """Article A: 2 to 3 passages (one screen, and more than one to split), the most entities to show."""
        done = [a for a in self.articles if a.status == "processed"]
        if not done:
            return None
        return min(done, key=lambda a: (not 2 <= a.chunks <= SHORT, -len(a.entities), a.chunks, a.doc_id))

    @property
    def group(self) -> dict[str, Any] | None:
        """The merge: the strongest pending two-name group (a pair is easiest to follow)."""
        pairs = [g for g in self.groups if len(g["names"]) == 2]
        return (pairs or self.groups or [None])[0]


def keep_name(group: dict[str, Any]) -> str:
    """The name to keep: the judge's pick when it made one, else the longest (usually the full name)."""
    verdict = group.get("verdict") or {}
    if verdict.get("canonical") in group["names"]:
        return verdict["canonical"]
    return max(group["names"], key=lambda n: (len(n), n))


def _get(client: httpx.Client, path: str, **params: Any) -> Any:
    r = client.get(path, params=params or None)
    if r.status_code >= 400:
        raise StoryError(f"GET {path}: {r.status_code} {_error(r)}")
    return r.json()


def _error(r: httpx.Response) -> str:
    try:
        e = r.json().get("error") or {}
        return f"{e.get('code')}: {e.get('message')}"
    except ValueError:
        return r.reason_phrase


def scout(server: str, store: str, question: str, *, client: httpx.Client | None = None) -> Findings:
    own = client is None
    client = client or httpx.Client(base_url=server.rstrip("/") + "/api/v1", headers=HEADERS, timeout=300)
    try:
        counts = _get(client, f"/stores/{store}/documents/counts")
        summary = _get(client, f"/stores/{store}/graph/summary")
        found = Findings(
            documents=int(counts.get("processed", 0)),
            entities=int(summary["entities"]),
            relations=int(summary["relations"]),
        )
        r = client.post(f"/stores/{store}/query/retrieve", json={"query": question, "mode": MODE})
        if r.status_code >= 400:
            raise StoryError(f"retrieve: {r.status_code} {_error(r)}")
        evidence = r.json()
        for ref in evidence.get("references") or []:
            doc = ref["document"]
            d = _get(client, f"/stores/{store}/documents/{doc['doc_id']}")
            found.articles.append(
                Article(
                    doc_id=doc["doc_id"],
                    title=doc.get("title") or d["info"].get("title") or doc["name"],
                    chunks=int(d["info"].get("chunks") or 0),
                    entities=list(d.get("entities") or []),
                    relations=len(d.get("relations") or []),
                    status=d["info"]["status"],
                )
            )
        popular = _get(client, f"/stores/{store}/graph/labels/popular", limit=100)
        used = [e["entity_name"] for e in evidence.get("entities") or [] if e.get("entity_name")]
        a = found.article
        in_a = set(a.entities) if a else set()
        # Terms worth searching: the question's entities, those in article A and well connected first.
        found.terms = (
            sorted(
                dict.fromkeys(used), key=lambda n: (n not in in_a, popular.index(n) if n in popular else len(popular))
            )[:8]
            or popular[:8]
        )
        jobs = _get(client, f"/stores/{store}/resolution/jobs", limit=10)
        done = next((j for j in jobs if j["status"] == "succeeded"), None)
        if done is None:
            found.search_hint = (
                "No finished duplicate search yet. Run one on the console's Duplicates page, or"
                f" `ailn-graphrag resolve --store {store}` (no model calls), then scout again."
            )
        else:
            page = _get(
                client, f"/stores/{store}/resolution/jobs/{done['job_id']}/candidates", decision="pending", limit=10
            )
            found.groups = page["candidates"]
        return found
    finally:
        if own:
            client.close()


def report(found: Findings, question: str) -> str:
    out = [
        f"Store: {found.documents:,} processed documents, {found.entities:,} entities, {found.relations:,} relations.",
        "",
        f"Question: {question}",
    ]
    if not found.articles:
        out.append("  The answer would draw on no article: try another question.")
    else:
        n = len(found.articles)
        out.append(f"  Sources ({n}):" + ("" if n >= 2 else "  only one: pick a question that needs several."))
        pick = found.article
        for a in found.articles:
            mark = "*" if a is pick else " "
            out.append(
                f"  {mark} {a.doc_id}  {a.chunks} chunk{'s' * (a.chunks != 1)}, {len(a.entities)} entities,"
                f" {a.relations} relations  {a.title}" + ("" if a.status == "processed" else f"  ({a.status})")
            )
        out.append("  (* the suggested article A: 2–3 passages, the most entities to show)")
    out += ["", "Terms to search in the graph scene:"]
    out += [f"  {t}" for t in found.terms] or ["  (none)"]
    out += ["", "Pending duplicate groups, strongest first:"]
    if found.search_hint:
        out.append(f"  {found.search_hint}")
    elif not found.groups:
        out.append("  None pending in the latest search.")
    for g in found.groups:
        mark = "*" if g is found.group else " "
        out.append(f"  {mark} {g['score']:.2f}  {' | '.join(g['names'])}  (keep: {keep_name(g)})")
    return "\n".join(out)


def draft(found: Findings, server: str, store: str, question: str) -> str:
    """A chc.local.yml from the best picks, the alternatives as comments."""
    a, g = found.article, found.group
    data: dict[str, Any] = {
        "server": server,
        "store": store,
        "question": question,
        "article": a.doc_id if a else "doc-…",
        "graph": {"search": found.terms[0] if found.terms else "…", "open": found.terms[0] if found.terms else "…"},
        "merge": {"names": g["names"] if g else ["…", "…"], "keep": keep_name(g) if g else "…"},
    }
    head = "# Drafted by `python -m demo scout`. Check every pick; this file stays out of git.\n"
    alts = ["", "# Other articles among the sources:"]
    alts += [f"#   {x.doc_id}  {x.title}" for x in found.articles if x is not a]
    alts += ["# Other terms:"] + [f"#   {t}" for t in found.terms[1:]]
    alts += ["# Other duplicate groups:"] + [f"#   {' | '.join(x['names'])}" for x in found.groups if x is not g]
    return head + yaml.safe_dump(data, sort_keys=False, allow_unicode=True) + "\n".join(alts) + "\n"


def write(text: str, path: Path = LOCAL, *, force: bool = False) -> Path:
    if path.exists() and not force:
        raise StoryError(f"{path} exists: pass --force to replace it")
    path.write_text(text, encoding="utf-8")
    return path
