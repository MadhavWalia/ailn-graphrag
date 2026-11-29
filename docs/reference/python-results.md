# Python: results

Results are dataclasses; `dataclasses.asdict` turns any of them into JSON-ready data.

```mermaid
flowchart LR
    ingest["Ingest"] --> report["RunReport → RunDocument"]
    docs["Documents"] --> page["DocumentPage → DocumentInfo"]
    kg["Graph"] --> sub["Subgraph · EntityDetail · MergeRecord"]
    query["Query"] --> answer["Answer → Retrieval → Reference"]
    er["Aliases · resolution · legend"] --> recs["Alias · Job · Candidate · LegendType"]
```

## Stores

::: ailn_graphrag.engine.StoreRecord

## Ingest

::: ailn_graphrag.ingest.SourceDocument

::: ailn_graphrag.ingest.loaders.LoaderOption

::: ailn_graphrag.ingest.RunReport

::: ailn_graphrag.ingest.RunDocument

::: ailn_graphrag.ingest.IngestPlan

::: ailn_graphrag.ingest.runs.PlannedDocument

## Documents

::: ailn_graphrag.documents.DocumentPage

::: ailn_graphrag.documents.DocumentInfo

::: ailn_graphrag.documents.DocumentDetail

::: ailn_graphrag.documents.Block

::: ailn_graphrag.documents.Chunk

::: ailn_graphrag.documents.DeleteResult

## The graph

::: ailn_graphrag.graph.GraphSummary

::: ailn_graphrag.graph.Subgraph

::: ailn_graphrag.graph.Node

::: ailn_graphrag.graph.Edge

::: ailn_graphrag.graph.EntityDetail

::: ailn_graphrag.graph.RelationDetail

::: ailn_graphrag.graph.MergeRecord

## Query

::: ailn_graphrag.query.Retrieval

::: ailn_graphrag.query.Reference

::: ailn_graphrag.query.Answer

::: ailn_graphrag.query.StreamEvent

## Aliases, duplicates and the legend

::: ailn_graphrag.entity.aliases.Alias

::: ailn_graphrag.entity.aliases.GlossaryPlan

::: ailn_graphrag.entity.resolution.Job

::: ailn_graphrag.entity.resolution.Candidate

::: ailn_graphrag.entity.legend.LegendType
