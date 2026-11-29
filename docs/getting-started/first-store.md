# Your first store

A **store** is one knowledge base: its documents, its graph and its vectors, in Postgres.

```bash
ailn-graphrag stores create help --label "Help center"
```

## Ingest

```bash
ailn-graphrag ingest ./articles --store help --plan    # what would happen; nothing changes
ailn-graphrag ingest ./articles --store help           # parse, chunk, extract, embed
```

Each document gets one line: what happened to it, LightRAG's status, and any gateway blocks:

```text
run ingest_4f…: succeeded
  new         processed  disputes-b4d68dc8.md
  new         processed  fees-c90548c6.md, 1 blocked
2 documents: 1 processed, 1 processed with blocks
```

Run the same command again later: unchanged files are skipped, changed ones replaced. Add
`--prune` to also remove documents whose files are gone.

## Ask

```bash
ailn-graphrag query "how do I dispute a charge?" --store help              # a streamed answer
ailn-graphrag query "how do I dispute a charge?" --store help --retrieve   # the evidence only
```

The answer ends with its references, by title and URL.

## Next

- Everything about ingest: [Ingest documents](../guide/ingest.md), and what each run recorded:
  [Runs](../guide/runs.md).
- Look at what was extracted: [The knowledge graph](../guide/graph.md), and keep one name per
  thing: [Duplicates, aliases and the legend](../guide/entity-resolution.md).
- Already have a LightRAG store? [Import it](../guide/import-lightrag.md).
- Prefer Python? See [Python: GraphRAG and Store](../reference/python-api.md).
- Prefer a browser? `ailn-graphrag serve`, then open <http://127.0.0.1:8621>.
