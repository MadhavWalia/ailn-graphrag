"""Entity resolution and the custom legend (C05, M5): aliases and the glossary, the merge log and
undo, resolution jobs and their review, the legend. Entity names travel in JSON bodies, never in
paths or logs."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Request, status
from pydantic import BaseModel, Field

from ailn_graphrag.entity.aliases import as_dict

router = APIRouter(prefix="/stores/{store}", tags=["entities"])


async def _store(request: Request, store: str) -> Any:
    return await request.app.state.rag.store(store)


# --- aliases ---------------------------------------------------------------------------------------


class AliasIn(BaseModel):
    alias: str = Field(min_length=1, max_length=300)
    canonical: str = Field(min_length=1, max_length=300)


class AliasOut(BaseModel):
    alias: str
    canonical: str
    source: str
    created_by: str
    created_at: str


class GlossaryIn(BaseModel):
    text: str = Field(description="the glossary file's text", max_length=5_000_000)
    format: Literal["csv", "yaml"] = "csv"
    apply: bool = Field(False, description="import; without it, only say what would change")


@router.get("/aliases", response_model=list[AliasOut])
async def list_aliases(request: Request, store: str) -> list[dict[str, Any]]:
    """Every alias of the store: names renamed to their canonical entity as documents are extracted."""
    return [as_dict(a) for a in await (await _store(request, store)).aliases.list()]


@router.post("/aliases", response_model=AliasOut, status_code=status.HTTP_201_CREATED)
async def add_alias(request: Request, store: str, body: AliasIn) -> dict[str, Any]:
    """Map an alias to its canonical entity from the next chunk extracted. 422 when the rules refuse
    it: a chain, or a name that already means another entity."""
    handle = await _store(request, store)
    return as_dict(await handle.aliases.add(body.alias, body.canonical, created_by="api"))


@router.post("/aliases/remove")
async def remove_alias(request: Request, store: str, body: dict[str, str]) -> dict[str, bool]:
    """Stop mapping ``{"alias": name}`` (in the body: names may hold any character)."""
    return {"removed": await (await _store(request, store)).aliases.remove(body.get("alias", ""))}


@router.post("/aliases/import")
async def import_glossary(request: Request, store: str, body: GlossaryIn) -> dict[str, Any]:
    """Plan a glossary import (CSV ``canonical,alias[,type]`` or YAML); with ``apply``, import it
    in one transaction. Refused rows don't stop the rest."""
    handle = await _store(request, store)
    plan = await handle.aliases.import_glossary(text=body.text, fmt=body.format, apply=body.apply, created_by="api")
    return {
        "added": [{"alias": a, "canonical": c} for a, c in plan.added],
        "unchanged": [{"alias": a, "canonical": c} for a, c in plan.unchanged],
        "refused": [{"alias": a, "canonical": c, "reason": r} for a, c, r in plan.refused],
        "types": plan.types,
        "applied": plan.applied,
    }


# --- merges ----------------------------------------------------------------------------------------


class MergeOut(BaseModel):
    merge_id: str
    job_id: str | None
    sources: list[str]
    target: str
    target_existed: bool
    merged_by: str
    merged_at: str
    undone_at: str | None
    blocked_by: str | None = Field(None, description="why it can't be undone now, if it can't")


def _merge(m: Any) -> dict[str, Any]:
    return {
        **{k: getattr(m, k) for k in ("merge_id", "job_id", "sources", "target", "target_existed", "merged_by")},
        "merged_at": m.merged_at.isoformat(),
        "undone_at": m.undone_at.isoformat() if m.undone_at else None,
        "blocked_by": m.blocked_by,
    }


@router.get("/merges", response_model=list[MergeOut])
async def merges(request: Request, store: str, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
    """The store's merges, newest first, each with why it can't be undone now (if it can't)."""
    return [_merge(m) for m in await (await _store(request, store)).graph.merges(min(limit, 200), offset)]


@router.post("/merges/{merge_id}/undo", response_model=MergeOut)
async def undo_merge(request: Request, store: str, merge_id: str) -> dict[str, Any]:
    """Undo a merge, best-effort: its sources and their relations come back, the target's fields are
    restored, its aliases go. 422 when a later merge touched the same entities."""
    return _merge(await (await _store(request, store)).graph.undo_merge(merge_id, undone_by="api"))


# --- resolution ------------------------------------------------------------------------------------


class ResolveIn(BaseModel):
    sources: list[Literal["alias", "acronym", "name", "meaning"]] = Field(
        default_factory=lambda: ["alias", "acronym", "name", "meaning"]
    )
    judge: bool = Field(False, description="ask the model about each group: one call per group")
    judge_max: int = Field(200, ge=0, le=5000, description="the most groups judged")


class DecisionIn(BaseModel):
    action: Literal["accept", "reject", "remove", "reopen"]
    canonical: str | None = Field(None, description="accept: the name that stays")
    name: str | None = Field(None, description="remove: the name to take out of the group")
    target_data: dict[str, Any] | None = Field(None, description="accept: entity_type, description for the merged one")


def _job(j: Any) -> dict[str, Any]:
    return {
        "job_id": j.job_id,
        "status": j.status,
        "options": j.options,
        "progress": j.progress,
        "counts": j.counts,
        "error": j.error,
        "started_by": j.started_by,
        "started_at": j.started_at.isoformat(),
        "finished_at": j.finished_at.isoformat() if j.finished_at else None,
    }


def _candidate(c: Any) -> dict[str, Any]:
    return {
        "group_id": c.group_id,
        "names": c.names,
        "score": round(c.score, 3),
        "evidence": c.evidence,
        "verdict": c.verdict,
        "decision": c.decision,
        "canonical": c.canonical,
        "decided_by": c.decided_by,
        "decided_at": c.decided_at.isoformat() if c.decided_at else None,
    }


@router.get("/resolution/scope")
async def resolution_scope(request: Request, store: str) -> dict[str, Any]:
    """What a duplicate search would look at, before it starts."""
    return await (await _store(request, store)).resolution.scope()


@router.post("/resolution/jobs", status_code=status.HTTP_202_ACCEPTED)
async def start_resolution(request: Request, store: str, body: ResolveIn) -> dict[str, str]:
    """Start a duplicate search in the background (409 while one of the store runs)."""
    handle = await _store(request, store)
    job_id = await handle.resolution.start(
        sources=body.sources, judge=body.judge, judge_max=body.judge_max, started_by="api"
    )
    return {"job_id": job_id}


@router.get("/resolution/jobs")
async def resolution_jobs(request: Request, store: str, limit: int = 20) -> list[dict[str, Any]]:
    return [_job(j) for j in await (await _store(request, store)).resolution.jobs(min(limit, 100))]


@router.get("/resolution/jobs/{job_id}")
async def resolution_job(request: Request, store: str, job_id: str) -> dict[str, Any]:
    return _job(await (await _store(request, store)).resolution.job(job_id))


@router.post("/resolution/jobs/{job_id}/cancel")
async def cancel_resolution(request: Request, store: str, job_id: str) -> dict[str, bool]:
    return {"cancelled": await (await _store(request, store)).resolution.cancel(job_id)}


@router.get("/resolution/jobs/{job_id}/candidates")
async def candidates(
    request: Request, store: str, job_id: str, decision: str | None = None, limit: int = 50, offset: int = 0
) -> dict[str, Any]:
    """A page of the search's groups, strongest first: names, evidence per pair, score, the judge's
    verdict when there was one, and the decision."""
    rows, total = await (await _store(request, store)).resolution.candidates(
        job_id, decision=decision, limit=min(limit, 200), offset=offset
    )
    return {"total": total, "candidates": [_candidate(c) for c in rows]}


@router.post("/resolution/jobs/{job_id}/candidates/{group_id}/decision")
async def decide(request: Request, store: str, job_id: str, group_id: int, body: DecisionIn) -> dict[str, Any]:
    """``accept`` merges the group into ``canonical`` (logged, undoable); ``reject`` remembers the
    group's pairs as different; ``remove`` takes ``name`` out of the group."""
    handle = await _store(request, store)
    cand = await handle.resolution.decide(
        job_id,
        group_id,
        body.action,
        canonical=body.canonical,
        name=body.name,
        target_data=body.target_data,
        decided_by="api",
    )
    return _candidate(cand)


# --- legend ----------------------------------------------------------------------------------------


class LegendTypeIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field("", max_length=300)
    slot: int | None = Field(
        None, ge=1, le=16, description="its colour: 1–8 the main palette, 9–16 the second (rings); none: Other"
    )


class TypeMapIn(BaseModel):
    mapping: dict[str, str] = Field(description="{type in the graph: legend type}")
    apply: bool = Field(False, description="retype the entities; without it, only count them")


def _legend(types: list[Any]) -> list[dict[str, Any]]:
    return [{"name": t.name, "description": t.description, "slot": t.slot} for t in types]


@router.get("/legend")
async def get_legend(request: Request, store: str) -> dict[str, Any]:
    """The legend (empty: LightRAG's default types), and the types the graph holds with their counts."""
    handle = await _store(request, store)
    return {"types": _legend(await handle.legend.get()), "in_graph": await handle.legend.types_in_graph()}


@router.put("/legend")
async def put_legend(request: Request, store: str, body: list[LegendTypeIn]) -> list[dict[str, Any]]:
    """Replace the legend; new extractions use it from the next chunk. ``[]`` goes back to LightRAG's
    default types."""
    handle = await _store(request, store)
    return _legend(await handle.legend.set([t.model_dump() for t in body]))


@router.post("/legend/map-types")
async def map_types(request: Request, store: str, body: TypeMapIn) -> dict[str, Any]:
    """Retype existing entities onto legend types: counts, and with ``apply``, the change."""
    handle = await _store(request, store)
    return {"counts": await handle.legend.map_types(body.mapping, apply=body.apply), "applied": body.apply}
