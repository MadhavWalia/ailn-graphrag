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
import math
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
        # The article's own things: those it mentions most, weighed against how common they are in
        # the whole store (a name on every page, like "Email", says little about this article).
        ranked = rank_things(details, joined)[:ARTICLE_THINGS]
        within = set(ranked)
        # Kept whole, so the film can pick connected things at render time (pick_things).
        article = {
            "things": [
                {
                    "name": n,
                    "type": details[n].get("entity_type") or "",
                    "degree": int(details[n].get("degree") or 0),
                    "documents": len(details[n].get("documents") or []),
                }
                for n in ranked
            ],
            "links": [[a, b] for a, b in doc.get("relations") or [] if a in within and b in within],
        }
        picked = pick_things(article)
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
        slim = slim_evidence(evidence, refs, cfg.article)
        return {
            "evidence": slim,
            "article": article,
            **picked,
            **film_data(slim, picked["shared"]),
            "title": doc["info"].get("title") or doc["info"]["name"],
            "source": doc["info"].get("source_id") or "",
            "chunks": texts,
            "more_chunks": max(0, int(doc["info"].get("chunks") or 0) - len(texts)),
            "counts": {
                "documents": int(counts.get("processed", 0)),
                "entities": int(summary["entities"]),
                "relations": int(summary["relations"]),
            },
            "map": {"nodes": nodes, "edges": [[e["source"], e["target"]] for e in sub["edges"]]},
            "question": cfg.question,
        }  # "asked" (its things, and the sources in the scenes' order) comes from film_data
    finally:
        if own:
            client.close()


SEP = "<SEP>"  # how LightRAG joins the documents behind an entity or a relation
MAP_THINGS = 10  # things on the film's maps: few enough to read every name
ARTICLE_THINGS = 40  # article A's things kept by the capture, most telling first
SCENE_THINGS = 8  # article A's things the building scene shows


def _words(s: str) -> set[str]:
    return {w for w in re.split(r"[^a-z0-9]+", s.casefold()) if len(w) > 2}


def rank_things(details: dict[str, Any], text: str) -> list[str]:
    """Article A's things, most telling first: mentions in its text over how common they are."""

    def score(n: str) -> tuple[float, str]:
        mentions = text.count(n.casefold())
        common = math.log2(2 + int(details[n].get("degree") or 0))
        return (-(mentions / common), n)

    return sorted(details, key=score)


def pick_things(article: dict[str, Any], n: int = SCENE_THINGS) -> dict[str, Any]:
    """Article A's things for the building scene: the most telling first, then always the best
    ranked thing linked to those already picked (so the scene shows how they connect), else the
    next best; the links among them; the one other articles also have most (it merges)."""
    things = article.get("things") or []
    links = [tuple(x) for x in article.get("links") or []]
    linked = {t["name"]: set() for t in things}
    for a, b in links:
        if a in linked and b in linked:
            linked[a].add(b)
            linked[b].add(a)
    chosen: list[str] = []
    pool = [t["name"] for t in things]
    while pool and len(chosen) < n:
        near = next((x for x in pool if linked[x] & set(chosen)), None) if chosen else None
        pick = near or pool[0]
        chosen.append(pick)
        pool.remove(pick)
    keep = set(chosen)
    seen: set[frozenset[str]] = set()
    relations = []
    for a, b in links:
        if a in keep and b in keep and frozenset((a, b)) not in seen and a != b:
            seen.add(frozenset((a, b)))
            relations.append({"a": a, "b": b, "label": ""})
    by = {t["name"]: t for t in things}
    counted = [(by[x]["documents"], x) for x in chosen]
    most, name = max(counted, default=(0, ""))
    return {
        "entities": [{"name": x, "type": by[x].get("type", "")} for x in chosen],
        "relations": relations,
        "shared": {"name": name, "documents": most - 1} if most > 1 else None,
    }


def details_shared(details: dict[str, Any], names: list[str]) -> dict[str, Any] | None:
    """A thing of article A other articles already have: the one in most documents, if more than one."""
    counted = [(len(details[n].get("documents") or []), n) for n in names if n in details]
    if not counted:
        return None
    most, name = max(counted)
    return {"name": name, "documents": most - 1} if most > 1 else None


def slim_evidence(evidence: dict[str, Any], refs: list[dict[str, Any]], article: str) -> dict[str, Any]:
    """What the film needs from the evidence, kept whole so the choices can be made at render time:
    the keywords, every reference, every entity with the references it comes from, every relation."""
    keywords = evidence.get("keywords") or {}
    index = {r["document"]["name"]: i for i, r in enumerate(refs)}
    entities = []
    for e in evidence.get("entities") or []:
        name = e.get("entity_name")
        if not name:
            continue
        docs = [d for d in str(e.get("file_path") or "").split(SEP) if d]
        entities.append({"name": name, "refs": sorted({index[d] for d in docs if d in index})})
    return {
        "keywords": {
            "specific": list(keywords.get("low_level") or []),
            "broad": list(keywords.get("high_level") or []),
        },
        "refs": [
            {
                "title": r["document"].get("title") or r["document"]["name"],
                "article": r["document"]["doc_id"] == article,
            }
            for r in refs
        ],
        "entities": entities,
        "relations": [
            [r.get("src_id"), r.get("tgt_id")]
            for r in evidence.get("relations") or []
            if r.get("src_id") and r.get("tgt_id")
        ],
    }


def film_data(slim: dict[str, Any], shared: dict[str, Any] | None = None) -> dict[str, Any]:
    """What scenes 1 to 5 show, chosen from the evidence (LDR-0066):

    - the sources in the order the scenes use them: article A, then the two sources that share
      the most of the evidence's things with A and the question (so the map links them);
    - the things on the LightRAG map: those of the three sources, the ones the question named
      first, then the ones shared by more sources, at least two of each source when it has them;
    - the links among them, and the links the evidence used among its first things."""
    refs = slim.get("refs") or []
    specific = list((slim.get("keywords") or {}).get("specific") or [])[:5]
    broad = list((slim.get("keywords") or {}).get("broad") or [])[:5]
    ask_words = set().union(*(_words(k) for k in specific)) if specific else set()
    a = next((i for i, r in enumerate(refs) if r.get("article")), 0)
    of = {i: {e["name"] for e in slim.get("entities") or [] if i in e["refs"]} for i in range(len(refs))}
    hits = {e["name"] for e in slim.get("entities") or [] if _words(e["name"]) & ask_words}
    near = of.get(a, set()) | hits
    others = sorted((i for i in of if i != a), key=lambda i: (-len(of[i] & near), -len(of[i]), i))[:2]
    order = [a, *others] + [i for i in range(len(refs)) if i not in (a, *others)]
    pos = {old: new for new, old in enumerate(order)}
    things = []
    for e in slim.get("entities") or []:
        sources = sorted(pos[i] for i in e["refs"] if pos.get(i, 9) < 3)
        if sources:
            things.append({"name": e["name"], "sources": sources, "hit": e["name"] in hits})
    things.sort(key=lambda n: (not n["hit"], -len(n["sources"]), 0 not in n["sources"], n["name"]))
    picked: list[dict[str, Any]] = []
    for src in range(3):  # at least two of each source, when it has them
        picked += [n for n in things if src in n["sources"] and n not in picked][
            : max(0, 2 - sum(src in p["sources"] for p in picked))
        ]
    picked += [n for n in things if n not in picked]
    picked = picked[:MAP_THINGS]
    kept = {n["name"] for n in picked}
    links: list[list[str]] = []
    for x, y in slim.get("relations") or []:
        if x in kept and y in kept and [x, y] not in links and [y, x] not in links:
            links.append([x, y])
    asked = [e["name"] for e in slim.get("entities") or []][:MAP_THINGS]
    used = [[x, y] for x, y in slim.get("relations") or [] if x in asked and y in asked][:12]
    return {
        "keywords": {"specific": specific, "broad": broad},
        "used_links": used,
        "lightrag": {"nodes": picked, "links": links},
        "shared": shared,
        "asked": {"entities": asked, "sources": [refs[i] for i in order]},
        "answer": "",  # filled from the captured answer (capture_answer runs after this)
    }


def prepare(data: dict[str, Any], answer_file: Path | None = None) -> dict[str, Any]:
    """The capture as the scenes draw it: the evidence's choices made again (when the capture kept
    the evidence), and the answer's opening read again from the captured answer."""
    out = dict(data)
    if out.get("article"):
        out |= pick_things(out["article"])
    if out.get("evidence"):
        chosen = film_data(out["evidence"], out.get("shared"))
        chosen.pop("answer")
        out |= chosen
    if answer_file is not None and answer_file.exists():
        out["answer"] = answer_opening(json.loads(answer_file.read_text(encoding="utf-8")))
    return out


def answer_opening(captured: dict[str, Any], limit: int = 220) -> str:
    """The answer's opening as plain text, from the captured stream's last answer: its paragraphs
    and list items, without heading-like lines (short, no full stop), whole sentences only."""
    html = next((e["data"] for e in reversed(captured.get("events") or []) if e["name"] == "answer"), "")
    html = re.sub(r"<(sup|a)\b[^>]*>.*?</\1>", "", html, flags=re.DOTALL)
    blocks = [
        " ".join(re.sub(r"<[^>]+>", " ", b).split())
        for b in re.findall(r"<(?:p|li)\b[^>]*>(.*?)</(?:p|li)>", html, re.DOTALL)
    ]
    if not blocks:
        blocks = [" ".join(re.sub(r"<[^>]+>", " ", html).split())]
    blocks = [re.sub(r"\s+([.,;:])", r"\1", b) for b in blocks if b]
    body = [b for b in blocks if re.search(r"[.!?][”\"’')]*$", b) or len(b.split()) >= 8]
    out = ""
    for sentence in re.split(r"(?<=[.!?])\s+|(?<=[.!?][”\"’')])\s+", " ".join(body or blocks)):
        sentence = sentence.strip()
        if not sentence:
            continue
        if out and len(out) + len(sentence) + 1 > limit:
            break
        out = f"{out} {sentence}".strip()
    if len(out) > limit:  # one sentence longer than the limit: cut at a word, and say so
        out = out[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return out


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
