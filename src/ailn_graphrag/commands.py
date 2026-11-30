"""The CLI's store commands: ``stores``, ``ingest``, ``query`` (P6, LDR-0039).

Until the server exists (M2) they open the stores themselves, in this process. Output names
documents and counts; only ``query`` prints content, and only to stdout, the answer you asked for
(nothing goes to logs). Exit codes: 0 done; 1 some documents failed, or the query failed; 2 a
refusal (bad arguments, a missing store, a busy store, an unconfirmed delete).
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any

from ailn_graphrag.config import Settings

DONE, FAILED, REFUSED = 0, 1, 2


def make_graphrag(settings: Settings) -> Any:
    """What a command works through: the running server when an AILN server answers on the port
    (one process owns the stores, LD-05; LDR-0045), else a ``GraphRAG`` opened here. Tests replace
    it to inject fake model clients."""
    from ailn_graphrag.client import RemoteGraphRAG, server_url

    url = server_url(settings)
    if url is not None:
        print(f"(through the server at {url})", file=sys.stderr)
        return RemoteGraphRAG(settings, url)
    from ailn_graphrag.api import GraphRAG

    return GraphRAG(settings)


def add_commands(commands: Any) -> None:
    serve = commands.add_parser("serve", help="Run the localhost server (the HTTP API and the console) on 127.0.0.1")
    serve.add_argument("--port", type=int, help="default: AILN_PORT")
    serve.set_defaults(handler=_serve)

    stores = commands.add_parser("stores", help="List, create or delete stores")
    sub = stores.add_subparsers(dest="stores_command", metavar="stores-command", required=True)
    sub.add_parser("list", help="Every store with its embedding model").set_defaults(handler=_stores_list)
    create = sub.add_parser("create", help="Create a store (a LightRAG workspace)")
    create.add_argument("name")
    create.add_argument("--label", default="")
    create.set_defaults(handler=_stores_create)
    delete = sub.add_parser("delete", help="Delete a store and everything in it")
    delete.add_argument("name")
    delete.add_argument("--yes", action="store_true", help="really delete (without it, only say what would go)")
    delete.set_defaults(handler=_stores_delete)
    repair = sub.add_parser(
        "repair", help="Audit a store's recovery anchors; --apply rebuilds them (when LightRAG refuses a purge)"
    )
    repair.add_argument("--store", help="store name (default: AILN_DEFAULT_STORE)")
    repair.add_argument("--apply", action="store_true", help="rebuild the missing anchors (default: audit only)")
    repair.add_argument("--json", action="store_true", help="the summary as JSON")
    repair.set_defaults(handler=_stores_repair)
    reset = sub.add_parser(
        "reset", help="Clear LightRAG's recovery fence (a store whose writes are stopped), as its force reset does"
    )
    reset.add_argument("--store", help="store name (default: AILN_DEFAULT_STORE)")
    reset.add_argument("--yes", action="store_true", help="really reset (without it, only say why it's fenced)")
    reset.set_defaults(handler=_stores_reset)
    imp = sub.add_parser("import", help="Copy a LightRAG file store (a folder of JSON files) into a store")
    imp.add_argument("folder", help="LightRAG's working directory (kv_store_*.json, vdb_*.json, the .graphml)")
    imp.add_argument("--store", required=True, help="the store to import into (new or empty)")
    imp.add_argument("--create", action="store_true", help="create the store if it doesn't exist")
    imp.add_argument("--label", default="", help="label for a store --create makes")
    imp.add_argument("--plan", action="store_true", help="say what the import would do; change nothing")
    imp.add_argument("--re-embed", action="store_true", help="compute new vectors instead of reusing the folder's")
    imp.add_argument("--json", action="store_true", help="the plan or report as JSON")
    imp.set_defaults(handler=_stores_import)

    ingest = commands.add_parser("ingest", help="Ingest files, folders or a loader's documents into a store")
    ingest.add_argument("paths", nargs="*", help="files and folders (LightRAG's parsers read them)")
    ingest.add_argument("--store", help="store name (default: AILN_DEFAULT_STORE)")
    ingest.add_argument("--create", action="store_true", help="create the store if it doesn't exist")
    ingest.add_argument("--loader", help="a loader instead of paths: files, text, or an installed plugin")
    ingest.add_argument(
        "--option", action="append", default=[], metavar="KEY=VALUE", help="a loader option (repeatable)"
    )
    ingest.add_argument("--no-recursive", action="store_true", help="only a folder's own files")
    ingest.add_argument("--prune", action="store_true", help="delete documents the folder no longer holds")
    ingest.add_argument("--plan", action="store_true", help="say what would happen; change nothing")
    ingest.add_argument("--redact", choices=["never", "always", "on-block"], help="default: AILN_REDACT")
    ingest.add_argument("--chunking", choices=["F", "R", "P"], help="for texts: fixed, recursive, paragraph")
    ingest.add_argument("--retry-failed", action="store_true", help="retry the store's failed documents instead")
    ingest.add_argument("--json", action="store_true", help="the report as JSON")
    ingest.set_defaults(handler=_ingest)

    documents = commands.add_parser("documents", help="A store's documents: list them, show one and why it failed")
    dsub = documents.add_subparsers(dest="documents_command", metavar="documents-command", required=True)
    dlist = dsub.add_parser("list", help="Documents with their status, chunks, blocks and (failed) errors")
    dlist.add_argument("--store", help="store name (default: AILN_DEFAULT_STORE)")
    dlist.add_argument(
        "--status",
        action="append",
        choices=["pending", "parsing", "analyzing", "processing", "processed", "failed", "processed_with_blocks"],
        help="only these statuses (repeatable)",
    )
    dlist.add_argument("--search", help="text in the title or source")
    dlist.add_argument("--limit", type=int, default=50, help="how many (10–200)")
    dlist.add_argument("--json", action="store_true", help="as JSON")
    dlist.set_defaults(handler=_documents_list)
    dshow = dsub.add_parser("show", help="One document: catalog, status, error, entities, blocks")
    dshow.add_argument("document", help="its doc id (doc-…) or its name")
    dshow.add_argument("--store", help="store name (default: AILN_DEFAULT_STORE)")
    dshow.add_argument("--json", action="store_true", help="as JSON")
    dshow.set_defaults(handler=_documents_show)

    aliases = commands.add_parser("aliases", help="Names that mean an entity, renamed to it at ingest")
    asub = aliases.add_subparsers(dest="aliases_command", metavar="aliases-command", required=True)
    alist = asub.add_parser("list", help="Every alias of the store")
    alist.add_argument("--store", help="store name (default: AILN_DEFAULT_STORE)")
    alist.add_argument("--json", action="store_true", help="as JSON")
    alist.set_defaults(handler=_aliases_list)
    aadd = asub.add_parser("add", help="Map ALIAS to CANONICAL from the next ingest")
    aadd.add_argument("alias")
    aadd.add_argument("canonical")
    aadd.add_argument("--store", help="store name (default: AILN_DEFAULT_STORE)")
    aadd.set_defaults(handler=_aliases_add)
    arm = asub.add_parser("remove", help="Stop mapping ALIAS")
    arm.add_argument("alias")
    arm.add_argument("--store", help="store name (default: AILN_DEFAULT_STORE)")
    arm.set_defaults(handler=_aliases_remove)
    aimp = asub.add_parser("import", help="Import a glossary: CSV canonical,alias[,type] or YAML")
    aimp.add_argument("file")
    aimp.add_argument("--store", help="store name (default: AILN_DEFAULT_STORE)")
    aimp.add_argument("--apply", action="store_true", help="import (without it, only say what would change)")
    aimp.add_argument("--json", action="store_true", help="the plan as JSON")
    aimp.set_defaults(handler=_aliases_import)

    resolve = commands.add_parser(
        "resolve", help="Find duplicate entities; decide on them in the console or through the API"
    )
    resolve.add_argument("--store", help="store name (default: AILN_DEFAULT_STORE)")
    resolve.add_argument(
        "--source", action="append", choices=["alias", "acronym", "name", "meaning"], help="only these (repeatable)"
    )
    resolve.add_argument("--judge", action="store_true", help="ask the model about each group (one call per group)")
    resolve.add_argument("--judge-max", type=int, default=200, help="the most groups judged (default 200)")
    resolve.add_argument("--json", action="store_true", help="the job and its groups as JSON")
    resolve.set_defaults(handler=_resolve)

    legend = commands.add_parser("legend", help="The entity types extraction uses, and their colours")
    lsub = legend.add_subparsers(dest="legend_command", metavar="legend-command", required=True)
    lshow = lsub.add_parser("show", help="The legend and the types the graph holds")
    lshow.add_argument("--store", help="store name (default: AILN_DEFAULT_STORE)")
    lshow.set_defaults(handler=_legend_show)
    lset = lsub.add_parser("set", help="Replace the legend from a YAML file: - {name, description, slot}")
    lset.add_argument("file", help="a YAML list; 'lightrag' for LightRAG's own types; 'none' to remove it")
    lset.add_argument("--store", help="store name (default: AILN_DEFAULT_STORE)")
    lset.set_defaults(handler=_legend_set)
    lmap = lsub.add_parser("map", help="Retype existing entities: OLD type to NEW legend type")
    lmap.add_argument("old")
    lmap.add_argument("new")
    lmap.add_argument("--store", help="store name (default: AILN_DEFAULT_STORE)")
    lmap.add_argument("--apply", action="store_true", help="retype them (without it, only count them)")
    lmap.set_defaults(handler=_legend_map)

    query = commands.add_parser("query", help="Ask a store")
    query.add_argument("question")
    query.add_argument("--store", help="store name (default: AILN_DEFAULT_STORE)")
    query.add_argument("--mode", default="mix", choices=["mix", "hybrid", "local", "global", "naive", "bypass"])
    out = query.add_mutually_exclusive_group()
    out.add_argument("--retrieve", action="store_true", help="retrieval only: no answer is generated")
    out.add_argument("--context", action="store_true", help="the assembled context, no answer")
    query.add_argument("--top-k", type=int, help="entities and relations to retrieve")
    query.add_argument("--chunk-top-k", type=int, help="chunks to retrieve")
    query.add_argument("--no-stream", action="store_true", help="print the answer when it is whole")
    query.add_argument("--json", action="store_true", help="the result as JSON")
    query.set_defaults(handler=_query)


# --- handlers ---------------------------------------------------------------------------------------


def _serve(args: argparse.Namespace, settings: Settings) -> int:
    """One process owns the stores (LD-05): one uvicorn worker. Its access log is off: request paths
    can carry entity names and document ids; the request spans record the route's template only."""
    import dataclasses as dc
    import os

    import uvicorn

    from ailn_graphrag.config import library_environment
    from ailn_graphrag.server import create_app
    from ailn_graphrag.server.security import check_bind
    from ailn_graphrag.telemetry import init_telemetry, shutdown_telemetry

    if args.port is not None:
        settings = dc.replace(settings, port=args.port)
    check_bind(settings.host)
    os.environ.update(library_environment(settings))
    if settings.telemetry or settings.otlp_endpoint:
        init_telemetry(
            str(settings.config_path) if settings.config_path else None,
            service_name="ailn-graphrag",
            otlp_endpoint=settings.otlp_endpoint,
        )
    print(f"AILN GraphRAG on http://{settings.host}:{settings.port}  (API docs: /api/docs)", file=sys.stderr)
    try:
        uvicorn.run(
            create_app(settings),
            host=settings.host,
            port=settings.port,
            workers=1,
            access_log=False,
            log_level="warning",
        )
    finally:
        shutdown_telemetry()
    return DONE


def _stores_list(args: argparse.Namespace, settings: Settings) -> int:
    async def work(rag: Any) -> int:
        records = await rag.stores()
        if not records:
            print("no stores yet: `ailn-graphrag stores create <name>`")
        for r in records:
            print(f"{r.name:<24} {r.label or '-':<24} {r.embedding_model} ({r.embedding_dimensions})")
        return DONE

    return _run(settings, work)


def _stores_create(args: argparse.Namespace, settings: Settings) -> int:
    async def work(rag: Any) -> int:
        await rag.create_store(args.name, args.label)
        print(f"created store {args.name!r}")
        return DONE

    return _run(settings, work)


def _stores_delete(args: argparse.Namespace, settings: Settings) -> int:
    async def work(rag: Any) -> int:
        store = await rag.store(args.name)
        counts = await store.documents.counts()
        total = counts.get("all") or sum(v for k, v in counts.items() if k != "processed_with_blocks")
        if not args.yes:
            print(
                f"would delete store {args.name!r}: {total} documents, its graph, runs and files; "
                "add --yes to delete it",
                file=sys.stderr,
            )
            return REFUSED
        await rag.delete_store(args.name)
        print(f"deleted store {args.name!r} ({total} documents)")
        return DONE

    return _run(settings, work)


def _stores_repair(args: argparse.Namespace, settings: Settings) -> int:
    async def work(rag: Any) -> int:
        store = await rag.store(args.store)
        summary = await store.repair_summary(apply=args.apply)
        if args.json:
            print(json.dumps(summary, indent=2))
            return DONE
        for key, value in summary.items():
            print(f"  {key.replace('_', ' '):<34} {value:>8,}")
        missing = summary["documents_missing_entity_anchors"] + summary["documents_missing_relation_anchors"]
        if args.apply:
            print(f"repaired {summary['repaired_documents']:,} documents' anchors")
        elif missing or summary["anchorless_documents"]:
            print("some anchors are missing: run again with --apply to rebuild them, then retry or delete")
        else:
            print("every document's anchors are complete")
        return DONE

    return _run(settings, work)


def _stores_reset(args: argparse.Namespace, settings: Settings) -> int:
    async def work(rag: Any) -> int:
        store = await rag.store(args.store)
        state = await store.documents.pipeline_status()
        if not state.get("recovery_required"):
            print(f"store {store.name!r} isn't fenced: nothing to reset")
            return DONE
        if not args.yes:
            print(
                f"store {store.name!r} is fenced ({state.get('recovery_kind')}): {state.get('recovery_message')}\n"
                "the reset repairs nothing: run `stores repair` first, then add --yes to reset",
                file=sys.stderr,
            )
            return REFUSED
        result = await store.documents.reset_pipeline()
        print(f"reset store {store.name!r}: {result['cancelled_manual_retries']} queued retries cancelled")
        return DONE

    return _run(settings, work)


def _aliases_list(args: argparse.Namespace, settings: Settings) -> int:
    async def work(rag: Any) -> int:
        rows = await (await rag.store(args.store)).aliases.list()
        if args.json:
            print(
                json.dumps([{"alias": r.alias, "canonical": r.canonical, "source": r.source} for r in rows], indent=2)
            )
            return DONE
        for r in rows:
            print(f"  {r.alias}  →  {r.canonical}  ({r.source})")
        print(f"{len(rows)} alias{'' if len(rows) == 1 else 'es'}")
        return DONE

    return _run(settings, work)


def _aliases_add(args: argparse.Namespace, settings: Settings) -> int:
    async def work(rag: Any) -> int:
        await (await rag.store(args.store)).aliases.add(args.alias, args.canonical, created_by="cli")
        print(f"{args.alias} now means {args.canonical} from the next ingest")
        return DONE

    return _run(settings, work)


def _aliases_remove(args: argparse.Namespace, settings: Settings) -> int:
    async def work(rag: Any) -> int:
        if not await (await rag.store(args.store)).aliases.remove(args.alias):
            return _refuse(f"{args.alias!r} isn't an alias")
        print(f"{args.alias} is no longer an alias")
        return DONE

    return _run(settings, work)


def _aliases_import(args: argparse.Namespace, settings: Settings) -> int:
    async def work(rag: Any) -> int:
        store = await rag.store(args.store)
        plan = await store.aliases.import_glossary(Path(args.file), apply=args.apply, created_by="cli")
        if args.json:
            print(
                json.dumps(
                    {
                        "added": plan.added,
                        "unchanged": plan.unchanged,
                        "refused": plan.refused,
                        "types": plan.types,
                        "applied": plan.applied,
                    },
                    indent=2,
                )
            )
        else:
            verb = "added" if plan.applied else "would add"
            print(f"{verb} {len(plan.added)}, {len(plan.unchanged)} already there, {len(plan.refused)} refused")
            for alias, canonical, reason in plan.refused:
                print(f"  refused  {alias} → {canonical}: {reason}")
            if plan.types:
                print(f"{'set' if plan.applied else 'would set'} the type of {len(plan.types)} existing entities")
            if not plan.applied:
                print("add --apply to import")
        return DONE

    return _run(settings, work)


def _resolve(args: argparse.Namespace, settings: Settings) -> int:
    async def work(rag: Any) -> int:
        store = await rag.store(args.store)
        job = await store.resolution.start(
            sources=args.source or ("alias", "acronym", "name", "meaning"),
            judge=args.judge,
            judge_max=args.judge_max,
            started_by="cli",
            wait=True,
        )
        groups, total = await store.resolution.candidates(job.job_id, limit=200)
        if args.json:
            print(
                json.dumps(
                    {
                        "job_id": job.job_id,
                        "status": job.status,
                        "counts": job.counts,
                        "groups": [{"names": g.names, "score": g.score} for g in groups],
                    },
                    indent=2,
                    default=str,
                )
            )
            return DONE if job.status == "succeeded" else FAILED
        if job.status != "succeeded":
            print(f"search {job.job_id}: {job.status} ({job.error})", file=sys.stderr)
            return FAILED
        for g in groups[:50]:
            sources = ", ".join(sorted({e["source"] for e in g.evidence}))
            print(f"  {g.score:.2f}  {'  ·  '.join(g.names)}  ({sources})")
        print(
            f"{total} group{'' if total == 1 else 's'} to review (search {job.job_id}); decide on them in the console or through the API"
        )
        return DONE

    return _run(settings, work)


def _legend_show(args: argparse.Namespace, settings: Settings) -> int:
    async def work(rag: Any) -> int:
        store = await rag.store(args.store)
        types = await store.legend.get()
        if not types:
            print("no legend: LightRAG's default types apply")
        for t in types:
            print(f"  {t.slot or '-'}  {t.name}: {t.description}")
        for row in await store.legend.types_in_graph():
            mark = "" if row["in_legend"] else "  (not in the legend)"
            print(f"  {row['count']:>8,}  {row['type'] or '(none)'}{mark}")
        return DONE

    return _run(settings, work)


def _legend_set(args: argparse.Namespace, settings: Settings) -> int:
    async def work(rag: Any) -> int:
        import yaml

        from ailn_graphrag.entity.legend import default_types

        store = await rag.store(args.store)
        if args.file == "lightrag":
            rows: list[Any] = default_types()
        elif args.file == "none":
            rows = []
        else:
            data = yaml.safe_load(Path(args.file).read_text(encoding="utf-8")) or []
            if not isinstance(data, list):
                return _refuse("a legend file is a YAML list of {name, description, slot}")
            rows = [
                {"name": str(d.get("name", "")), "description": str(d.get("description") or ""), "slot": d.get("slot")}
                for d in data
            ]
        types = await store.legend.set(rows)
        print(f"the legend has {len(types)} types; new extractions use it from the next chunk")
        return DONE

    return _run(settings, work)


def _legend_map(args: argparse.Namespace, settings: Settings) -> int:
    async def work(rag: Any) -> int:
        store = await rag.store(args.store)
        counts = await store.legend.map_types({args.old: args.new}, apply=args.apply)
        n = sum(counts.values())
        print(f"{'retyped' if args.apply else 'would retype'} {n:,} entities from {args.old} to {args.new}")
        return DONE

    return _run(settings, work)


def _repair_summary(report: dict[str, Any]) -> dict[str, int]:
    from ailn_graphrag.api import repair_summary

    return repair_summary(report)


def _stores_import(args: argparse.Namespace, settings: Settings) -> int:
    from ailn_graphrag.lightrag_import import ImportRefusedError, NotALightRagStoreError

    async def work(rag: Any) -> int:
        if args.plan:
            if args.create:
                await rag.store(args.store, create=True, label=args.label)
            plan = await rag.plan_import(args.folder, args.store, re_embed=args.re_embed)
            if args.json:
                _print_json(plan)
            else:
                _print_import_plan(plan)
            return DONE
        show = _ProgressLine(sys.stderr)
        try:
            report = await rag.import_lightrag(
                args.folder,
                args.store,
                create=args.create,
                label=args.label,
                re_embed=args.re_embed,
                progress=show,
                started_by="cli",
            )
        finally:
            show.close()
        if args.json:
            _print_json(report)
        else:
            _print_import_report(report)
        return DONE if report.status == "succeeded" else FAILED

    try:
        return _run(settings, work)
    except (ImportRefusedError, NotALightRagStoreError) as exc:
        return _refuse(str(exc))


def _documents_list(args: argparse.Namespace, settings: Settings) -> int:
    """LightRAG's error for a failed document is shown here, on your terminal (C02: shown, never
    logged); it can quote the document."""

    async def work(rag: Any) -> int:
        store = await rag.store(args.store)
        page = await store.documents.list(
            statuses=args.status, text=args.search, page_size=max(10, min(args.limit, 200))
        )
        docs = page.documents[: args.limit]
        errors = {}
        for d in docs:
            if d.status == "failed":
                errors[d.doc_id] = (await store.documents.get(d.doc_id)).error
        if args.json:
            print(
                json.dumps(
                    [
                        {**(dataclasses.asdict(d) if dataclasses.is_dataclass(d) else d), "error": errors.get(d.doc_id)}
                        for d in docs
                    ],
                    default=str,
                    indent=2,
                    ensure_ascii=False,
                )
            )
            return DONE
        for d in docs:
            blocks = f", {d.blocks} blocked" if d.blocks else ""
            print(f"{d.status:<11} {d.chunks if d.chunks is not None else '-':>4} chunks{blocks}  {d.name}")
            if d.doc_id in errors:
                print(f"            error: {_one_line(errors[d.doc_id])}")
        print(f"{len(docs)} of {page.total:,} documents")
        return DONE

    return _run(settings, work)


def _documents_show(args: argparse.Namespace, settings: Settings) -> int:
    from ailn_graphrag.engine import lightrag_api

    doc_id = args.document if args.document.startswith(("doc-", "dup-")) else lightrag_api.doc_id_for(args.document)

    async def work(rag: Any) -> int:
        store = await rag.store(args.store)
        detail = await store.documents.get(doc_id)
        if args.json:
            _print_json(detail)
            return DONE
        i = detail.info
        print(f"{i.name}  ({i.doc_id})")
        print(f"  status   {i.status}" + (f", {i.blocks} blocked" if i.blocks else ""))
        print(f"  source   {i.source_id or '-'}  title {i.title or '-'}" + (f"  <{i.url}>" if i.url else ""))
        print(
            f"  chunks   {i.chunks if i.chunks is not None else '-'}   run {i.run_id or '-'}   updated {i.updated_at}"
        )
        if detail.error:
            print(f"  error    {detail.error}")
        print(f"  entities {len(detail.entities)}   relations {len(detail.relations)}")
        for b in detail.blocks:
            print(f"  block    {b.kind} on {b.chunk_id or 'an unknown chunk'}")
        return DONE

    return _run(settings, work)


def _one_line(text: str | None, width: int = 300) -> str:
    flat = " ".join((text or "-").split())
    return flat if len(flat) <= width else flat[: width - 1] + "…"


def _ingest(args: argparse.Namespace, settings: Settings) -> int:
    if args.retry_failed and (args.paths or args.loader):
        return _refuse("--retry-failed takes no paths or loader")
    if not args.retry_failed and bool(args.paths) == bool(args.loader):
        return _refuse("give paths, or --loader, but not both")
    if args.prune and (args.loader or len(args.paths) != 1):
        return _refuse("--prune needs exactly one folder")
    options = {}
    for item in args.option:
        key, sep, value = item.partition("=")
        if not sep or not key:
            return _refuse(f"--option takes KEY=VALUE, got {item!r}")
        options[key] = value

    async def work(rag: Any) -> int:
        store = await rag.store(args.store, create=args.create)
        if args.retry_failed:
            report = await store.retry_failed(started_by="cli")
        elif args.plan:
            if args.loader:
                plan = await store.plan_loader(args.loader, options, redact=args.redact)
            else:
                plan = await store.plan_paths(
                    args.paths, recursive=not args.no_recursive, prune=args.prune, redact=args.redact
                )
            return _print_plan(plan, args.json)
        elif args.loader:
            report = await store.ingest_loader(
                args.loader, options, started_by="cli", redact=args.redact, chunking=args.chunking
            )
        else:
            report = await store.ingest_paths(
                args.paths,
                recursive=not args.no_recursive,
                prune=args.prune,
                started_by="cli",
                redact=args.redact,
                chunking=args.chunking,
            )
        return _print_report(report, args.json)

    return _run(settings, work)


def _query(args: argparse.Namespace, settings: Settings) -> int:
    params = {"mode": args.mode}
    if args.top_k is not None:
        params["top_k"] = args.top_k
    if args.chunk_top_k is not None:
        params["chunk_top_k"] = args.chunk_top_k

    async def work(rag: Any) -> int:
        store = await rag.store(args.store)
        if args.context:
            print(await store.prompt(args.question, context_only=True, **params))
            return DONE
        if args.retrieve:
            result = await store.retrieve(args.question, **params)
            if args.json:
                _print_json(result)
            else:
                _print_retrieval(result)
            return DONE if result.status == "success" else FAILED
        if args.json or args.no_stream:
            answer = await store.answer(args.question, **params)
            if args.json:
                _print_json(answer)
            else:
                print(answer.text)
                _print_references(answer.retrieval)
            return DONE
        evidence, code = None, DONE
        async for event in store.answer_stream(args.question, **params):
            if event.kind == "evidence":
                evidence = event.data
            elif event.kind == "delta":
                sys.stdout.write(event.data)
                sys.stdout.flush()
            elif event.kind == "error":
                print(f"\nailn-graphrag: the answer stopped early ({event.data})", file=sys.stderr)
                code = FAILED
        print()
        if evidence is not None:
            _print_references(evidence)
        return code

    return _run(settings, work)


# --- helpers ----------------------------------------------------------------------------------------


def _run(settings: Settings, work: Any) -> int:
    """Open the stores, run ``work(rag)``, close them; turn the expected refusals into messages."""
    from ailn_graphrag.engine import StoreBusyError, StoreExistsError, StoreMismatchError, StoreNotFoundError
    from ailn_graphrag.query import QueryRejectedError

    async def main() -> int:
        async with make_graphrag(settings) as rag:
            return await work(rag)

    try:
        return asyncio.run(main())
    except StoreNotFoundError as exc:
        return _refuse(f"{exc} (create it with `ailn-graphrag stores create`, or pass --create)")
    except (StoreExistsError, StoreBusyError, StoreMismatchError, QueryRejectedError, FileNotFoundError) as exc:
        return _refuse(str(exc))
    except (ValueError, LookupError) as exc:
        return _refuse(str(exc))


def _refuse(message: str) -> int:
    print(f"ailn-graphrag: {message}", file=sys.stderr)
    return REFUSED


def _print_report(report: Any, as_json: bool) -> int:
    # A duplicate (the same content under another source) is reported, not failed: LightRAG marks
    # its record failed, but nothing went wrong.
    failed = sum(d.outcome == "failed" or (d.status == "failed" and d.outcome != "duplicate") for d in report.documents)
    if as_json:
        _print_json(report)
    else:
        print(f"run {report.run_id}: {report.status}")
        for d in report.documents:
            extra = f" ({d.error_class})" if d.error_class else ""
            blocks = f", {d.blocks} blocked" if d.blocks else ""
            redacted = ", redacted" if d.redacted else ""
            print(f"  {d.outcome:<11} {d.status:<10} {d.name}{blocks}{redacted}{extra}")
        counts = ", ".join(f"{n} {k}" for k, n in sorted(report.counts().items()))
        print(f"{len(report.documents)} documents: {counts or 'none'}")
    return FAILED if failed or report.status != "succeeded" else DONE


def _print_plan(plan: Any, as_json: bool) -> int:
    if as_json:
        _print_json(plan)
        return DONE
    for d in plan.documents:
        print(f"  {d.outcome:<11} {d.source_id}")
    counts = ", ".join(f"{n} {k}" for k, n in sorted(plan.counts().items()))
    print(f"plan for {plan.store!r}: {counts or 'nothing'}; {plan.to_index} to index (nothing changed)")
    return DONE


def _print_import_plan(plan: Any) -> None:
    print(f"import {plan.folder} into store {plan.store!r}:")
    for name, n in plan.counts.items():
        print(f"  {name:<24} {n:>8,}")
    vectors = (
        f"reused ({plan.vector_dimensions} dimensions, no embedding calls)"
        if plan.vectors == "reuse"
        else f"computed again: about {plan.embedding_calls:,} embedding calls"
    )
    by_status = ", ".join(f"{n:,} {s}" for s, n in sorted(plan.statuses.items()))
    print(
        f"{plan.documents:,} documents ({by_status or 'none'}), renamed to AILN names; vectors {vectors}; no LLM calls"
    )
    if plan.bundled_passages:
        print(f"{plan.bundled_passages:,} passages are bundled into {plan.documents:,} documents, one per source")
    if plan.duplicates_dropped:
        print(f"{plan.duplicates_dropped:,} duplicate records (LightRAG's dup-*, no content) are left out")
    if plan.resumes:
        print(f"continues the unfinished import {plan.resumes}")
    for warning in plan.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    print("(nothing changed)")


def _print_import_report(report: Any) -> None:
    print(f"run {report.run_id}: {report.status} in {report.seconds:,.0f}s")
    for name, n in sorted(report.written.items()):
        print(f"  {name:<24} {n:>8,}")
    print(f"vectors: {report.vectors_reused:,} reused, {report.vectors_embedded:,} embedded")
    for problem in report.problems:
        print(f"problem: {problem}", file=sys.stderr)


class _ProgressLine:
    """An import's progress on stderr: one line rewritten in place on a terminal; otherwise a line
    when a phase starts and ends and at each tenth of it."""

    def __init__(self, stream: Any) -> None:
        self.stream = stream
        self.tty = bool(getattr(stream, "isatty", lambda: False)())
        self._last: tuple[str, int] | None = None
        self._phase_started = 0.0

    def __call__(self, p: Any) -> None:
        import time

        if self._last is None or self._last[0] != p.phase:
            self._phase_started = time.monotonic()
        tenth = int(p.fraction * 10)
        rate = p.done / max(time.monotonic() - self._phase_started, 1e-6)
        eta = (p.total - p.done) / rate if rate and p.done < p.total else 0.0
        line = (
            f"[{p.phase_index}/{p.phases}] {p.phase:<12} {p.done:>9,}/{p.total:<9,} {p.fraction:>4.0%}"
            + (f"  {rate:,.0f}/s  eta {eta:,.0f}s" if p.done and p.done < p.total else "")
            + f"  ({p.elapsed_sec:,.0f}s)"
        )
        if self.tty:
            self.stream.write("\r" + line.ljust(90))
            self.stream.flush()
        elif self._last != (p.phase, tenth):
            self.stream.write(line + "\n")
        self._last = (p.phase, tenth)

    def close(self) -> None:
        if self.tty and self._last is not None:
            self.stream.write("\n")
            self.stream.flush()


def _print_retrieval(result: Any) -> None:
    kw = result.keywords
    print(f"keywords: high {', '.join(kw['high_level']) or '-'}; low {', '.join(kw['low_level']) or '-'}")
    print(f"{len(result.entities)} entities, {len(result.relations)} relations, {len(result.chunks)} chunks")
    for e in result.entities[:20]:
        print(f"  entity    {e.get('entity_name')}")
    for r in result.relations[:20]:
        print(f"  relation  {r.get('src_id')} – {r.get('tgt_id')}")
    _print_references(result)


def _print_references(result: Any) -> None:
    if result.blocked:
        print(f"(the gateway blocked {result.blocked} call(s) for this query)", file=sys.stderr)
    for ref in result.references:
        doc = ref.document
        label = doc.title or ref.name
        print(f"[{ref.reference_id}] {label}" + (f" <{doc.url}>" if doc.url else ""))


def _print_json(value: Any) -> None:
    data = dataclasses.asdict(value) if dataclasses.is_dataclass(value) else value
    print(json.dumps(data, default=str, indent=2, ensure_ascii=False))
