"""The film's data (LDR-0065, LDR-0066): one real article, the store's map, and the question's
evidence, read from the store once.

``gather`` reads what the motion scenes show from a running server, once, into
``demo/out/explainer.json`` (gitignored: it is the store's content); ``film_data`` shapes the
evidence for scenes 3 to 5, ``answer_opening`` takes the captured answer's first sentences.
``sample`` is invented data in the same shape, for drafting and tests, never in the real film.
``_tokens`` lends the console's design tokens to every page the film renders.
"""

from __future__ import annotations

import json
import random
import re
from pathlib import Path
from typing import Any

import httpx

from demo.local import Local
from demo.scout import HEADERS, MODE, _error, _get
from demo.story import HERE, StoryError

OUT = HERE / "out"
DATA = OUT / "explainer.json"
CONSOLE_CSS = HERE.parent / "src" / "ailn_graphrag" / "console" / "static" / "console.css"
MAX_ENTITIES = 10  # on the article's small map: few enough to read every name
MAX_PASSAGES = 4
MAP_NODES = 300  # the whole store's map: its best-connected entities


def gather(cfg: Local, *, client: httpx.Client | None = None) -> dict[str, Any]:
    """Article A's passages, entities and relations, the store's counts and map, and what the
    question finds. It changes nothing; retrieval asks the model for the question's keywords once."""
    own = client is None
    client = client or httpx.Client(base_url=cfg.api, headers=HEADERS, timeout=300)
    s = cfg.store
    try:
        doc = _get(client, f"/stores/{s}/documents/{cfg.article}")
        if doc["info"]["status"] != "processed":
            raise StoryError(f"article {cfg.article} is {doc['info']['status']}, not processed")
        chunks = _get(client, f"/stores/{s}/documents/{cfg.article}/chunks", limit=MAX_PASSAGES)
        texts = [c["content"] for c in sorted(chunks, key=lambda c: c.get("order") or 0)]
        details = {}
        for name in doc.get("entities") or []:
            r = client.get(f"/stores/{s}/graph/entities/{name}")
            if r.status_code == 200:
                details[name] = r.json()
        joined = "\n".join(texts).casefold()
        # The names a viewer can find in the text first, then the best connected.
        names = sorted(details, key=lambda n: (n.casefold() not in joined, -int(details[n].get("degree") or 0), n))
        names = names[:MAX_ENTITIES]
        chosen = set(names)
        relations = []
        for a, b in doc.get("relations") or []:
            if a in chosen and b in chosen:
                r = client.get(f"/stores/{s}/graph/relations", params={"src": a, "tgt": b})
                label = (r.json().get("keywords") or "") if r.status_code == 200 else ""
                relations.append({"a": a, "b": b, "label": label.split(",")[0].strip()})
        counts = _get(client, f"/stores/{s}/documents/counts")
        summary = _get(client, f"/stores/{s}/graph/summary")
        sub = _get(client, f"/stores/{s}/graph", label="*", depth=1, max_nodes=MAP_NODES)
        degree: dict[str, int] = {}
        for e in sub["edges"]:
            for end in (e["source"], e["target"]):
                degree[end] = degree.get(end, 0) + 1
        nodes = sorted((n["id"] for n in sub["nodes"]), key=lambda n: (-degree.get(n, 0), n))
        r = client.post(f"/stores/{s}/query/retrieve", json={"query": cfg.question, "mode": MODE})
        if r.status_code >= 400:
            raise StoryError(f"retrieve: {r.status_code} {_error(r)}")
        evidence = r.json()
        sources = [
            {
                "title": ref["document"].get("title") or ref["document"]["name"],
                "article": ref["document"]["doc_id"] == cfg.article,
            }
            for ref in evidence.get("references") or []
        ]
        if not any(x["article"] for x in sources):
            raise StoryError("article A is not among the question's sources: pick another article or question")
        refs = evidence.get("references") or []
        return {
            **film_data(evidence, refs, cfg.article, details, names),
            "title": doc["info"].get("title") or doc["info"]["name"],
            "source": doc["info"].get("source_id") or "",
            "chunks": texts,
            "more_chunks": max(0, int(doc["info"].get("chunks") or 0) - len(texts)),
            "entities": [{"name": n, "type": details[n].get("entity_type") or ""} for n in names],
            "relations": relations,
            "counts": {
                "documents": int(counts.get("processed", 0)),
                "entities": int(summary["entities"]),
                "relations": int(summary["relations"]),
            },
            "map": {"nodes": nodes, "edges": [[e["source"], e["target"]] for e in sub["edges"]]},
            "question": cfg.question,
            "asked": {
                "entities": [e["entity_name"] for e in evidence.get("entities") or [] if e.get("entity_name")],
                "sources": sources,
            },
        }
    finally:
        if own:
            client.close()


SEP = "<SEP>"  # how LightRAG joins the documents behind an entity or a relation
MAP_THINGS = 10  # things on the film's maps: few enough to read every name


def _words(s: str) -> set[str]:
    return {w for w in re.split(r"[^a-z0-9]+", s.casefold()) if len(w) > 2}


def film_data(
    evidence: dict[str, Any], refs: list[dict[str, Any]], article: str, details: dict[str, Any], names: list[str]
) -> dict[str, Any]:
    """What the v2 scenes need from the evidence (LDR-0066): the keywords, the links used, the
    things linking the sources (and which sources each comes from), and a thing of article A that
    other articles already have."""
    keywords = evidence.get("keywords") or {}
    specific = list(keywords.get("low_level") or [])[:5]
    broad = list(keywords.get("high_level") or [])[:5]
    by_name = {r["document"]["name"]: i for i, r in enumerate(refs[:3])}
    ask_words = set().union(*(_words(k) for k in specific)) if specific else set()
    things = []
    for e in evidence.get("entities") or []:
        name = e.get("entity_name")
        if not name:
            continue
        docs = [d for d in str(e.get("file_path") or "").split(SEP) if d]
        sources = sorted({by_name[d] for d in docs if d in by_name})
        if sources:
            things.append({"name": name, "sources": sources, "hit": bool(_words(name) & ask_words)})
    # The things the question named first, then those shared by more sources, then the rest.
    things.sort(key=lambda n: (not n["hit"], -len(n["sources"])))
    things = things[:MAP_THINGS]
    kept = {n["name"] for n in things}
    links = []
    for r in evidence.get("relations") or []:
        a, b = r.get("src_id"), r.get("tgt_id")
        if a in kept and b in kept and [a, b] not in links and [b, a] not in links:
            links.append([a, b])
    asked = [n for n in (e.get("entity_name") for e in evidence.get("entities") or []) if n][:MAP_THINGS]
    used = [
        [r.get("src_id"), r.get("tgt_id")]
        for r in evidence.get("relations") or []
        if r.get("src_id") in asked and r.get("tgt_id") in asked
    ][:12]
    shared = None
    counted = [(len(details[n].get("documents") or []), n) for n in names if n in details]
    if counted:
        most, name = max(counted)
        if most > 1:
            shared = {"name": name, "documents": most - 1}
    return {
        "keywords": {"specific": specific, "broad": broad},
        "used_links": used,
        "lightrag": {"nodes": things, "links": links},
        "shared": shared,
        "answer": "",  # filled from the captured answer (capture_answer runs after this)
    }


def answer_opening(captured: dict[str, Any], limit: int = 220) -> str:
    """The answer's first sentences, as plain text, from the captured stream's last answer."""
    html = next((e["data"] for e in reversed(captured.get("events") or []) if e["name"] == "answer"), "")
    text = " ".join(re.sub(r"<[^>]+>", " ", re.sub(r"<(sup|a)[^>]*>.*?</\1>", "", html, flags=re.DOTALL)).split())
    text = re.sub(r"\s+([.,;:])", r"\1", text)
    out = ""
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if out and len(out) + len(sentence) + 1 > limit:
            break
        out = f"{out} {sentence}".strip()
    return out[:limit]


def save(data: dict[str, Any], path: Path = DATA) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def load(path: Path = DATA) -> dict[str, Any]:
    if not path.exists():
        raise StoryError(f"{path} doesn't exist: run `python -m demo capture` first (or pass --sample)")
    return json.loads(path.read_text(encoding="utf-8"))


def sample() -> dict[str, Any]:
    """Invented data in the real shape, for drafting the look and for tests."""
    chunks = [
        (
            "If a Card Member disputes a charge, the Customer Help Center opens a Chargeback with the Merchant. "
            "The Merchant has 20 days to respond with proof of the purchase, such as a signed receipt or a "
            "delivery confirmation. While the dispute is open, the Card Member does not pay the disputed amount."
        ),
        (
            "When the Merchant responds, the Dispute Team reviews the evidence. If the evidence supports the "
            "charge, the Card Member is billed again and told why. If it does not, the credit becomes final. "
            "Card Members can follow every step in the Dispute Tracker in the app."
        ),
        (
            "Some charges cannot be disputed, such as Annual Fees agreed at sign-up. For those, the Customer Help "
            "Center explains the fee and, where the Fee Policy allows, offers a one-time Courtesy Credit."
        ),
    ]
    names = [
        ("Card Member", "person"),
        ("Customer Help Center", "organization"),
        ("Chargeback", "concept"),
        ("Merchant", "organization"),
        ("Dispute Team", "organization"),
        ("Dispute Tracker", "artifact"),
        ("Annual Fees", "concept"),
        ("Fee Policy", "artifact"),
        ("Courtesy Credit", "concept"),
    ]
    rel = [
        ("Card Member", "Chargeback", "disputes"),
        ("Customer Help Center", "Chargeback", "opens"),
        ("Chargeback", "Merchant", "sent to"),
        ("Merchant", "Dispute Team", "responds to"),
        ("Dispute Team", "Card Member", "decides for"),
        ("Card Member", "Dispute Tracker", "follows"),
        ("Annual Fees", "Fee Policy", "governed by"),
        ("Fee Policy", "Courtesy Credit", "allows"),
        ("Customer Help Center", "Courtesy Credit", "offers"),
    ]
    rng = random.Random(7)
    words = [
        "Travel",
        "Points",
        "Rewards",
        "Statement",
        "Payment",
        "Account",
        "Card",
        "Insurance",
        "Lounge",
        "Offer",
        "Refund",
        "Limit",
    ]
    others = sorted({f"{rng.choice(words)} {rng.choice(words)} {i}" for i in range(220)})
    nodes = [n for n, _ in names] + others
    edges = [[a, b] for a, b, _ in rel]
    for i, n in enumerate(others):
        edges.append([n, nodes[rng.randrange(0, max(1, i + len(names)))]])
        if rng.random() < 0.4:
            edges.append([n, rng.choice(nodes)])
    return {
        "title": "Disputing a charge",
        "source": "help/disputes",
        "chunks": chunks,
        "more_chunks": 0,
        "entities": [{"name": n, "type": t} for n, t in names],
        "relations": [{"a": a, "b": b, "label": label} for a, b, label in rel],
        "counts": {"documents": 412, "entities": 5873, "relations": 9120},
        "map": {"nodes": nodes, "edges": [e for e in edges if e[0] != e[1]]},
        "question": "How long does a Merchant have to answer a dispute, and who decides it?",
        "asked": {
            "entities": ["Merchant", "Chargeback", "Dispute Team", "Card Member", others[3], others[40]],
            "sources": [
                {"title": "Disputing a charge", "article": True},
                {"title": "How the Dispute Team decides", "article": False},
                {"title": "Merchant response times", "article": False},
            ],
        },
        # Scene 4: a thing in article A that other articles already have (it merges, not duplicates).
        "shared": {"name": "Chargeback", "documents": 14},
        # Scene 5: the question's keywords as LightRAG extracted them, the links its evidence used,
        # and the answer's opening words.
        "keywords": {
            "specific": ["Merchant", "Dispute Team", "response time"],
            "broad": ["card disputes", "merchant obligations"],
        },
        "used_links": [["Merchant", "Chargeback"], ["Chargeback", "Dispute Team"], ["Card Member", "Chargeback"]],
        "answer": "A Merchant has 20 days to respond with proof of the purchase. The Dispute Team then reviews the evidence and decides.",
        # What links the sources (scenes 1 to 3; the capture fills it from the answer's evidence):
        # each thing, the sources it comes from (indexes into asked.sources), and whether the
        # question's keywords found it directly; the links between those things.
        "lightrag": {
            "nodes": [
                {"name": "Chargeback", "sources": [0, 1], "hit": True},
                {"name": "Merchant", "sources": [0, 2], "hit": True},
                {"name": "Card Member", "sources": [0], "hit": False},
                {"name": "Customer Help Center", "sources": [0], "hit": False},
                {"name": "Dispute Team", "sources": [1], "hit": False},
                {"name": "Evidence", "sources": [1], "hit": False},
                {"name": "Response Time", "sources": [2], "hit": False},
                {"name": "20 Days", "sources": [2], "hit": False},
            ],
            "links": [
                ["Card Member", "Chargeback"],
                ["Customer Help Center", "Chargeback"],
                ["Chargeback", "Merchant"],
                ["Chargeback", "Dispute Team"],
                ["Dispute Team", "Evidence"],
                ["Merchant", "Response Time"],
                ["Response Time", "20 Days"],
            ],
        },
    }


def _tokens() -> str:
    """The console's design tokens (its first :root block), so the explainer matches the console."""
    css = CONSOLE_CSS.read_text(encoding="utf-8")
    m = re.search(r":root\s*\{.*?\n\}", css, re.DOTALL)
    if not m:
        raise StoryError("no :root tokens in console.css")
    return m.group(0)
