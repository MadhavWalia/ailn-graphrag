"""C05 — finding duplicate entities (LDR-0057): candidate pairs from four sources, grouped, optionally
judged by a model, then reviewed. Accepting a group merges it through the logged merge (undoable).

Comparing every pair is out at CHC's scale (42,500 entities), so:

- **alias**: an alias and its canonical entity both exist;
- **acronym**: the initials of a multi-word name are another entity's name, confirmed by a shared
  neighbour or document, or a description that spells it out;
- **name**: the same key once case, spacing, punctuation, "&"/"and", a leading "the" and a final
  "s" are set aside; or a close spelling (``difflib`` ratio ≥ 0.92) inside a block of names that
  share their first three letters;
- **meaning**: among each entity's 5 nearest neighbours in LightRAG's entity vectors (pgvector,
  name and description embedded), cosine similarity ≥ 0.90. No model call.

Pairs become groups (union-find, strongest pairs first, at most 8 names a group). Rejected pairs are
never proposed again. The judge, when asked for, sees names, types and descriptions only; nothing it
reads or answers is logged.
"""

from __future__ import annotations

import asyncio
import difflib
import json
import re
import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ailn_graphrag.bridge import alias_key
from ailn_graphrag.engine import StoreRegistry
from ailn_graphrag.llm import ModelBlockedError, ModelError, ModelRequest
from ailn_graphrag.telemetry import get_logger

logger = get_logger(__name__)

SOURCES = ("alias", "acronym", "name", "meaning")
GROUP_MAX = 8
NEIGHBOURS = 5
MEANING_MIN = 0.90
NEAR_NAME_MIN = 0.92
BLOCK_MAX = 400  # names sharing a prefix compared pairwise only up to this many
JUDGE_DEFAULT_MAX = 200
JUDGE_PROGRAM = "ailn.resolution.judge"
JUDGE_VERSION = "judge-1"
JUDGE_INSTRUCTIONS = (
    "You are given entities from one knowledge graph. Decide whether they all name the same real-world "
    "thing (spelling variants, an acronym and its expansion, singular and plural, or synonyms used for "
    "the same thing), using only their names, types and descriptions. If they do, choose the name that "
    "should stay: the clearest full form. If they don't, say so. Give a one-sentence reason."
)
STOP_WORDS = frozenset({"of", "the", "and", "for", "a", "an", "in", "on", "to", "&"})


class ResolutionBusyError(RuntimeError):
    """A resolution job of this store is already running."""


class DecisionError(ValueError):
    """A decision the group can't take (a name not in it, a decided group, a name that's gone)."""


@dataclass
class Pair:
    a: str
    b: str
    score: float
    evidence: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class Candidate:
    """A group a duplicate search proposes: its ``names``, the ``evidence`` per pair, its ``score``
    (the strongest evidence), the judge's ``verdict`` when there was one, and the ``decision``
    (``pending``, ``accepted``, ``rejected``, ``stale``) with its ``canonical`` name, who decided and when."""

    job_id: str
    group_id: int
    names: list[str]
    evidence: list[dict[str, Any]]
    score: float
    verdict: dict[str, Any] | None
    decision: str
    canonical: str | None
    decided_by: str | None
    decided_at: datetime | None


@dataclass
class Job:
    """A duplicate search: its ``status``, ``options`` (sources, judge), ``progress``, ``counts``
    (entities, pairs, groups, judged), an ``error`` if it failed, who started it and when."""

    job_id: str
    store: str
    options: dict[str, Any]
    status: str
    progress: dict[str, Any]
    counts: dict[str, Any]
    error: str | None
    started_by: str
    started_at: datetime
    finished_at: datetime | None


# --- names ---------------------------------------------------------------------------------------------


def name_key(name: str) -> str:
    """Case, spacing, punctuation, "&"/"and", a leading "the" and a final plural "s" set aside."""
    text = name.casefold().replace("&", " and ")
    words = re.findall(r"[a-z0-9]+", text)
    if words and words[0] == "the" and len(words) > 1:
        words = words[1:]
    if words and len(words[-1]) > 3 and words[-1].endswith("s") and not words[-1].endswith("ss"):
        words[-1] = words[-1][:-1]
    return "".join(words)


def initials(name: str) -> str | None:
    """A multi-word name's initials (stop words skipped), or None."""
    words = [w for w in re.findall(r"[A-Za-z0-9&]+", name) if w.casefold() not in STOP_WORDS]
    if len(words) < 2:
        return None
    return "".join(w[0] for w in words).upper()


def group(pairs: Iterable[Pair], limit: int = GROUP_MAX) -> list[tuple[list[str], list[Pair]]]:
    """Union-find over pairs, strongest first, never past ``limit`` names in a group."""
    parent: dict[str, str] = {}
    size: dict[str, int] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        size.setdefault(x, 1)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    kept: list[Pair] = []
    for pair in sorted(pairs, key=lambda p: (-p.score, p.a, p.b)):
        ra, rb = find(pair.a), find(pair.b)
        if ra == rb:
            kept.append(pair)
            continue
        if size[ra] + size[rb] > limit:
            continue
        parent[rb] = ra
        size[ra] += size[rb]
        kept.append(pair)
    groups: dict[str, list[Pair]] = defaultdict(list)
    for pair in kept:
        groups[find(pair.a)].append(pair)
    out = []
    for members in groups.values():
        names = sorted({n for p in members for n in (p.a, p.b)}, key=str.casefold)
        out.append((names, members))
    out.sort(key=lambda g: (-max(p.score for p in g[1]), g[0]))
    return out


# --- the service -----------------------------------------------------------------------------------------


class Resolution:
    def __init__(self, registry: StoreRegistry, graph: Any) -> None:
        self.registry = registry
        self.pool = registry.pool
        self.graph = graph  # ailn_graphrag.graph.Graph: merges go through its logged merge
        self._tasks: dict[str, asyncio.Task] = {}

    # --- jobs ---------------------------------------------------------------------------------------

    async def scope(self, store: str) -> dict[str, Any]:
        """What a job would look at: entities, aliases, and the judge's cap."""
        g = await self._graph_table(store)
        entities = await self.pool.fetchval(
            "SELECT count(*) FROM lightrag_graph_nodes WHERE workspace = $1 AND namespace = $2", *g
        )
        aliases = await self.pool.fetchval("SELECT count(*) FROM ailn.alias WHERE store = $1", store)
        running = await self.pool.fetchval(
            "SELECT job_id FROM ailn.resolution_job WHERE store = $1 AND status = 'running'", store
        )
        return {"entities": int(entities), "aliases": int(aliases), "judge_max": JUDGE_DEFAULT_MAX, "running": running}

    async def start(
        self,
        store: str,
        *,
        sources: Iterable[str] = SOURCES,
        judge: bool = False,
        judge_max: int = JUDGE_DEFAULT_MAX,
        started_by: str = "python",
    ) -> str:
        """Start a job in the background; its id. One job per store at a time."""
        await self.registry.get(store)
        sources = [s for s in dict.fromkeys(sources) if s in SOURCES]
        if not sources:
            raise ValueError(f"choose at least one of: {', '.join(SOURCES)}")
        job_id = uuid.uuid4().hex
        options = {"sources": sources, "judge": bool(judge), "judge_max": max(0, int(judge_max))}
        async with self.pool.acquire() as conn, conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext('ailn.resolution:' || $1))", store)
            running = await conn.fetchval(
                "SELECT job_id FROM ailn.resolution_job WHERE store = $1 AND status = 'running'", store
            )
            if running:
                raise ResolutionBusyError(f"a duplicate search of store {store!r} is already running")
            await conn.execute(
                "INSERT INTO ailn.resolution_job (job_id, store, options, started_by) VALUES ($1, $2, $3::jsonb, $4)",
                job_id,
                store,
                json.dumps(options),
                started_by,
            )
        self._tasks[job_id] = asyncio.create_task(self._run(store, job_id, options))
        return job_id

    async def wait(self, job_id: str) -> None:
        task = self._tasks.get(job_id)
        if task is not None:
            await asyncio.shield(task)

    async def cancel(self, store: str, job_id: str) -> bool:
        task = self._tasks.get(job_id)
        if task is None or task.done():
            return False
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return True

    async def aclose(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    async def recover_interrupted(self) -> int:
        """Jobs left running by a process that stopped are marked failed."""
        done = await self.pool.execute(
            "UPDATE ailn.resolution_job SET status = 'failed', error = 'interrupted: the process stopped',"
            " finished_at = now() WHERE status = 'running'"
        )
        return int(done.split()[-1])

    async def jobs(self, store: str, limit: int = 20) -> list[Job]:
        await self.registry.get(store)
        rows = await self.pool.fetch(
            "SELECT * FROM ailn.resolution_job WHERE store = $1 ORDER BY started_at DESC LIMIT $2", store, limit
        )
        return [_job(r) for r in rows]

    async def job(self, store: str, job_id: str) -> Job:
        row = await self.pool.fetchrow(
            "SELECT * FROM ailn.resolution_job WHERE store = $1 AND job_id = $2", store, job_id
        )
        if row is None:
            raise LookupError(f"no duplicate search {job_id!r} in store {store!r}")
        return _job(row)

    async def candidates(
        self, store: str, job_id: str, *, decision: str | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[list[Candidate], int]:
        """A page of the job's groups, strongest first, and how many there are."""
        await self.job(store, job_id)
        where, args = "job_id = $1", [job_id]
        if decision:
            args.append(decision)
            where += f" AND decision = ${len(args)}"
        total = await self.pool.fetchval(f"SELECT count(*) FROM ailn.resolution_candidate WHERE {where}", *args)
        rows = await self.pool.fetch(
            f"SELECT * FROM ailn.resolution_candidate WHERE {where} ORDER BY score DESC, group_id"
            f" LIMIT ${len(args) + 1} OFFSET ${len(args) + 2}",
            *args,
            limit,
            offset,
        )
        return [_candidate(r) for r in rows], int(total)

    async def candidate(self, store: str, job_id: str, group_id: int) -> Candidate:
        await self.job(store, job_id)
        row = await self.pool.fetchrow(
            "SELECT * FROM ailn.resolution_candidate WHERE job_id = $1 AND group_id = $2", job_id, group_id
        )
        if row is None:
            raise LookupError(f"no group {group_id} in this search")
        return _candidate(row)

    # --- decisions ------------------------------------------------------------------------------------

    async def decide(
        self,
        store: str,
        job_id: str,
        group_id: int,
        action: str,
        *,
        canonical: str | None = None,
        name: str | None = None,
        target_data: dict[str, Any] | None = None,
        decided_by: str = "python",
    ) -> Candidate:
        """``accept`` (merge into ``canonical``), ``reject`` (never propose these again), or
        ``remove`` (take ``name`` out of the group: it isn't the same as the rest)."""
        cand = await self.candidate(store, job_id, group_id)
        if action == "reopen":  # take back "not the same" or "out of date": the group is open again
            if cand.decision not in ("rejected", "stale"):
                raise DecisionError("only a group marked not the same or out of date can be reviewed again")
            if cand.decision == "rejected":
                keys = [alias_key(n) for n in cand.names]
                await self.pool.execute(
                    "DELETE FROM ailn.resolution_rejection WHERE store = $1 AND a_key = ANY($2::text[])"
                    " AND b_key = ANY($2::text[])",
                    store,
                    keys,
                )
            row = await self.pool.fetchrow(
                "UPDATE ailn.resolution_candidate SET decision = 'pending', canonical = NULL, decided_by = NULL,"
                " decided_at = NULL WHERE job_id = $1 AND group_id = $2 RETURNING *",
                job_id,
                group_id,
            )
            return _candidate(row)
        if cand.decision != "pending":
            raise DecisionError(f"this group was already {cand.decision}")
        if action == "accept":
            if canonical not in cand.names:
                raise DecisionError("choose the name that stays from the group")
            graph = (await self.registry.open(store)).rag.chunk_entity_relation_graph
            gone = [n for n in cand.names if not await graph.has_node(n)]
            if gone:
                await self._set(job_id, group_id, "stale", None, decided_by)
                raise DecisionError(f"{', '.join(gone)} isn't in the store any more; the group is out of date")
            sources = [n for n in cand.names if n != canonical]
            await self.graph.merge_entities(
                store, sources, canonical, target_data or None, merged_by=decided_by, job_id=job_id
            )
            return await self._set(job_id, group_id, "accepted", canonical, decided_by)
        if action == "reject":
            await self._reject(store, cand.names, cand.names, decided_by)
            return await self._set(job_id, group_id, "rejected", None, decided_by)
        if action == "remove":
            if name not in cand.names:
                raise DecisionError("that name isn't in the group")
            rest = [n for n in cand.names if n != name]
            await self._reject(store, [name], rest, decided_by)
            if len(rest) < 2:
                await self.pool.execute(
                    "UPDATE ailn.resolution_candidate SET names = $3 WHERE job_id = $1 AND group_id = $2",
                    job_id,
                    group_id,
                    [*rest, name],
                )
                return await self._set(job_id, group_id, "rejected", None, decided_by)
            evidence = [e for e in cand.evidence if name not in (e.get("a"), e.get("b"))]
            score = max((e.get("score", 0) for e in evidence), default=0.0)
            await self.pool.execute(
                "UPDATE ailn.resolution_candidate SET names = $3, evidence = $4::jsonb, score = $5"
                " WHERE job_id = $1 AND group_id = $2",
                job_id,
                group_id,
                rest,
                json.dumps(evidence),
                score,
            )
            return await self.candidate(store, job_id, group_id)
        raise DecisionError("the decision is accept, reject, remove or reopen")

    async def next_pending(self, store: str, job_id: str, after: int | None = None) -> int | None:
        """The strongest group still to review (other than ``after``), for "review the next one"."""
        await self.job(store, job_id)
        return await self.pool.fetchval(
            "SELECT group_id FROM ailn.resolution_candidate WHERE job_id = $1 AND decision = 'pending'"
            " AND group_id <> COALESCE($2, -1) ORDER BY score DESC, group_id LIMIT 1",
            job_id,
            after,
        )

    async def judged_same(self, store: str, job_id: str) -> list[Candidate]:
        """Open groups the model called the same, with a name to keep."""
        await self.job(store, job_id)
        rows = await self.pool.fetch(
            "SELECT * FROM ailn.resolution_candidate WHERE job_id = $1 AND decision = 'pending'"
            " AND (verdict->>'same')::boolean IS TRUE AND verdict->>'canonical' IS NOT NULL ORDER BY score DESC",
            job_id,
        )
        return [_candidate(r) for r in rows]

    async def _reject(self, store: str, left: list[str], right: list[str], by: str) -> None:
        rows = {
            tuple(sorted((alias_key(a), alias_key(b)))) for a in left for b in right if alias_key(a) != alias_key(b)
        }
        if rows:
            await self.pool.executemany(
                "INSERT INTO ailn.resolution_rejection (store, a_key, b_key, rejected_by) VALUES ($1, $2, $3, $4)"
                " ON CONFLICT DO NOTHING",
                [(store, a, b, by) for a, b in rows],
            )

    async def _set(self, job_id: str, group_id: int, decision: str, canonical: str | None, by: str) -> Candidate:
        row = await self.pool.fetchrow(
            "UPDATE ailn.resolution_candidate SET decision = $3, canonical = $4, decided_by = $5, decided_at = now()"
            " WHERE job_id = $1 AND group_id = $2 RETURNING *",
            job_id,
            group_id,
            decision,
            canonical,
            by,
        )
        return _candidate(row)

    # --- the job --------------------------------------------------------------------------------------

    async def _run(self, store: str, job_id: str, options: dict[str, Any]) -> None:
        try:
            counts = await self._find(store, job_id, options)
        except asyncio.CancelledError:
            await self._finish(job_id, "cancelled", None, None)
            raise
        except Exception as exc:  # noqa: BLE001 - recorded on the job; no content in the message
            logger.warning("resolution job failed: %s", type(exc).__name__)
            await self._finish(job_id, "failed", None, f"{type(exc).__name__}: the search stopped")
        else:
            await self._finish(job_id, "succeeded", counts, None)
        finally:
            self._tasks.pop(job_id, None)

    async def _finish(self, job_id: str, status: str, counts: dict[str, Any] | None, error: str | None) -> None:
        await self.pool.execute(
            "UPDATE ailn.resolution_job SET status = $2, counts = COALESCE($3::jsonb, counts), error = $4,"
            " finished_at = now() WHERE job_id = $1",
            job_id,
            status,
            json.dumps(counts) if counts is not None else None,
            error,
        )

    async def _progress(self, job_id: str, phase: str, done: int = 0, total: int = 0) -> None:
        await self.pool.execute(
            "UPDATE ailn.resolution_job SET progress = $2::jsonb WHERE job_id = $1",
            job_id,
            json.dumps({"phase": phase, "done": done, "total": total}),
        )

    async def _find(self, store: str, job_id: str, options: dict[str, Any]) -> dict[str, Any]:
        await self._progress(job_id, "reading")
        entities = await self._entities(store)
        names = list(entities)
        pairs: dict[tuple[str, str], Pair] = {}

        def add(a: str, b: str, score: float, source: str, detail: str) -> None:
            if a == b:
                return
            key = (a, b) if a < b else (b, a)
            pair = pairs.setdefault(key, Pair(key[0], key[1], 0.0))
            pair.score = max(pair.score, score)
            if not any(e["source"] == source and e["detail"] == detail for e in pair.evidence):  # found from both ends
                pair.evidence.append({"source": source, "detail": detail, "score": round(score, 3)})

        sources = set(options["sources"])
        if "alias" in sources:
            await self._progress(job_id, "aliases")
            by_key: dict[str, list[str]] = defaultdict(list)
            for n in names:
                by_key[alias_key(n)].append(n)
            for row in await self.pool.fetch("SELECT alias, canonical FROM ailn.alias WHERE store = $1", store):
                for a in by_key.get(alias_key(row["alias"]), []):
                    for c in by_key.get(alias_key(row["canonical"]), []):
                        add(a, c, 1.0, "alias", "an alias of it in the alias table")
        if "name" in sources:
            await self._progress(job_id, "names")
            keyed: dict[str, list[str]] = defaultdict(list)
            for n in names:
                k = name_key(n)
                if k:
                    keyed[k].append(n)
            for same in keyed.values():
                for i, a in enumerate(same):
                    for b in same[i + 1 :]:
                        add(a, b, 0.95, "name", "the same name apart from case, spacing, punctuation or a plural")
            blocks: dict[str, list[str]] = defaultdict(list)
            for k in keyed:
                if len(k) >= 5:
                    blocks[k[:3]].append(k)
            for block in blocks.values():
                if len(block) > BLOCK_MAX:
                    continue
                for i, ka in enumerate(block):
                    for kb in block[i + 1 :]:
                        ratio = difflib.SequenceMatcher(None, ka, kb).ratio()
                        if ratio >= NEAR_NAME_MIN:
                            for a in keyed[ka]:
                                for b in keyed[kb]:
                                    add(a, b, 0.9 * ratio, "name", f"spelled alike ({ratio:.2f})")
        if "acronym" in sources:
            await self._progress(job_id, "acronyms")
            upper = defaultdict(list)
            for n in names:
                if 2 <= len(n) <= 10 and " " not in n.strip():
                    upper[n.casefold()].append(n)
            proposed = []
            for n in names:
                short = initials(n)
                if short and short.casefold() in upper:
                    for s in upper[short.casefold()]:
                        if s != n:
                            proposed.append((n, s))
            if proposed:
                neighbours = await self._neighbours(store, {x for p in proposed for x in p})
                for long, short in proposed:
                    el, es = entities[long], entities[short]
                    shared = (neighbours.get(long, set()) & neighbours.get(short, set())) - {long, short}
                    docs = set(el["documents"]) & set(es["documents"])
                    spelled = (
                        short.casefold() in (el["description"] or "").casefold()
                        or long.casefold() in (es["description"] or "").casefold()
                    )
                    if shared or docs or spelled:
                        why = (
                            "shares neighbours"
                            if shared
                            else ("shares documents" if docs else "its description spells it out")
                        )
                        add(long, short, 0.9, "acronym", f"{short} is its initials; {why}")
                    else:
                        add(long, short, 0.6, "acronym", f"{short} is its initials, but they share nothing")
        if "meaning" in sources:
            async for done, total, found in self._meaning(store):
                for a, b, sim in found:
                    add(a, b, float(sim), "meaning", f"described alike (cosine {sim:.2f})")
                await self._progress(job_id, "meaning", done, total)
        # Pairs a reviewer rejected, and pairs with a gone entity, are left out.
        rejected = {
            (r["a_key"], r["b_key"])
            for r in await self.pool.fetch("SELECT a_key, b_key FROM ailn.resolution_rejection WHERE store = $1", store)
        }
        kept = [
            p
            for p in pairs.values()
            if tuple(sorted((alias_key(p.a), alias_key(p.b)))) not in rejected and p.a in entities and p.b in entities
        ]
        groups = group(kept)
        await self._progress(job_id, "grouping", len(groups), len(groups))
        verdicts: dict[int, dict[str, Any]] = {}
        judged = 0
        if options.get("judge"):
            cap = min(len(groups), int(options.get("judge_max", JUDGE_DEFAULT_MAX)))
            for i in range(cap):
                await self._progress(job_id, "judging", i, cap)
                verdicts[i] = await self._judge(groups[i][0], entities)
                judged += 1
        # Older searches' open groups are out of date once this one lands.
        await self.pool.execute(
            "UPDATE ailn.resolution_candidate c SET decision = 'stale' FROM ailn.resolution_job j"
            " WHERE c.job_id = j.job_id AND j.store = $1 AND j.job_id <> $2 AND c.decision = 'pending'",
            store,
            job_id,
        )
        rows = []
        for i, (members, group_pairs) in enumerate(groups):
            evidence = [{"a": p.a, "b": p.b, **e} for p in group_pairs for e in p.evidence]
            rows.append(
                (
                    job_id,
                    i + 1,
                    members,
                    json.dumps(evidence),
                    max(p.score for p in group_pairs),
                    json.dumps(verdicts[i]) if i in verdicts else None,
                )
            )
        if rows:
            await self.pool.executemany(
                "INSERT INTO ailn.resolution_candidate (job_id, group_id, names, evidence, score, verdict)"
                " VALUES ($1, $2, $3, $4::jsonb, $5, $6::jsonb)",
                rows,
            )
        by_source: dict[str, int] = defaultdict(int)
        for p in kept:
            for s in {e["source"] for e in p.evidence}:
                by_source[s] += 1
        return {
            "entities": len(names),
            "pairs": len(kept),
            "groups": len(groups),
            "judged": judged,
            "by_source": by_source,
        }

    async def _entities(self, store: str) -> dict[str, dict[str, Any]]:
        g = await self._graph_table(store)
        rows = await self.pool.fetch(
            "SELECT id, properties->>'entity_type' AS type, properties->>'description' AS description,"
            " properties->>'file_path' AS file_path FROM lightrag_graph_nodes WHERE workspace = $1 AND namespace = $2",
            *g,
        )
        return {
            r["id"]: {
                "type": r["type"],
                "description": (r["description"] or "").split("<SEP>")[0],
                "documents": [d for d in (r["file_path"] or "").split("<SEP>") if d and d != "manual_creation"],
            }
            for r in rows
        }

    async def _neighbours(self, store: str, names: set[str]) -> dict[str, set[str]]:
        g = await self._graph_table(store)
        rows = await self.pool.fetch(
            "SELECT src_id, tgt_id FROM lightrag_graph_edges WHERE workspace = $1 AND namespace = $2"
            " AND (src_id = ANY($3::text[]) OR tgt_id = ANY($3::text[]))",
            *g,
            list(names),
        )
        out: dict[str, set[str]] = defaultdict(set)
        for r in rows:
            out[r["src_id"]].add(r["tgt_id"])
            out[r["tgt_id"]].add(r["src_id"])
        return out

    async def _meaning(self, store: str):
        """Batches of (done, total, [(a, b, cosine)]) from LightRAG's entity vectors (pgvector)."""
        vdb = (await self.registry.open(store)).rag.entities_vdb
        table, workspace = vdb.table_name, vdb.workspace
        if not re.fullmatch(r"[A-Za-z0-9_]+", table):
            raise RuntimeError("unexpected vector table name")
        ids = [
            r["id"]
            for r in await self.pool.fetch(f"SELECT id FROM {table} WHERE workspace = $1 ORDER BY id", workspace)
        ]
        total = len(ids)
        step = 200
        for start in range(0, total, step):
            batch = ids[start : start + step]
            rows = await self.pool.fetch(
                f"SELECT a.entity_name AS a, n.entity_name AS b, 1 - (a.content_vector <=> n.content_vector) AS sim"
                f" FROM {table} a CROSS JOIN LATERAL ("
                f"   SELECT b.entity_name, b.content_vector FROM {table} b"
                f"   WHERE b.workspace = a.workspace AND b.id <> a.id"
                f"   ORDER BY b.content_vector <=> a.content_vector LIMIT {NEIGHBOURS}) n"
                f" WHERE a.workspace = $1 AND a.id = ANY($2::text[])",
                workspace,
                batch,
            )
            found = [
                (r["a"], r["b"], float(r["sim"])) for r in rows if r["sim"] is not None and r["sim"] >= MEANING_MIN
            ]
            yield min(start + step, total), total, found

    async def _judge(self, names: list[str], entities: dict[str, dict[str, Any]]) -> dict[str, Any]:
        request = ModelRequest(
            program_id=JUDGE_PROGRAM,
            program_version=JUDGE_VERSION,
            instructions=JUDGE_INSTRUCTIONS,
            inputs={
                "entities": [
                    {
                        "name": n,
                        "type": entities[n]["type"] or "",
                        "description": (entities[n]["description"] or "")[:800],
                    }
                    for n in names
                ]
            },
            output_schema={
                "type": "object",
                "properties": {
                    "same": {"type": "boolean"},
                    "canonical": {"type": "string", "enum": names},
                    "reason": {"type": "string"},
                },
                "required": ["same", "canonical", "reason"],
                "additionalProperties": False,
            },
        )
        try:
            out = (await self.registry.chat.complete(request)).output
        except ModelBlockedError:
            return {"error": "the gateway blocked this group"}
        except ModelError:
            return {"error": "the judge couldn't answer"}
        canonical = out.get("canonical") if out.get("canonical") in names else None
        return {"same": bool(out.get("same")), "canonical": canonical, "reason": str(out.get("reason") or "")[:500]}

    async def _graph_table(self, store: str) -> tuple[str, str]:
        g = (await self.registry.open(store)).rag.chunk_entity_relation_graph
        return g.workspace, g.namespace


def _job(row: Any) -> Job:
    d = dict(row)
    for k in ("options", "progress", "counts"):
        if isinstance(d[k], str):
            d[k] = json.loads(d[k])
    return Job(**d)


def _candidate(row: Any) -> Candidate:
    d = dict(row)
    for k in ("evidence", "verdict"):
        if isinstance(d[k], str):
            d[k] = json.loads(d[k])
    d["names"] = list(d["names"])
    return Candidate(**d)
