# Duplicates, aliases and the legend

LightRAG merges two entities only when extraction gives them the same name. "CHC" and "Customer
Help Center", "Chargeback" and "Chargebacks", or "Card Member" and "Cardmember" stay separate. AILN
GraphRAG gives you four tools, per store:

- **aliases**: names that mean an entity, renamed to it as documents are extracted, so they never
  become duplicates;
- **duplicate searches**: find the duplicates already in the graph, with the evidence for each;
- **merges** that are logged and can be undone;
- a **legend**: the entity types extraction uses, and their colours in the graph.

```mermaid
flowchart LR
    glossary["Glossary"] --> aliases[("Aliases")]
    aliases --> ingest["Ingest: aliases renamed"]
    search["Duplicate search"] --> review["Review a group"]
    review -- "accept" --> merge["Merge (logged)"]
    merge --> aliases
    merge --> undo["Undo"]
    legend["Legend"] --> ingest
    legend --> colours["Graph colours"]
```

## Aliases and a glossary

```python
await store.aliases.add("CHC", "Customer Help Center")
plan = await store.aliases.import_glossary("glossary.csv")  # what would change
plan = await store.aliases.import_glossary("glossary.csv", apply=True)
```

A glossary is CSV, one alias per row with an optional type:

```text
canonical,alias,type
Customer Help Center,CHC,organization
Customer Help Center,Help Centre,
```

or YAML:

```yaml
- canonical: Customer Help Center
  aliases: [CHC, Help Centre]
  type: organization
```

The rules:

- An alias can't be the name of another alias's entity: aliases never chain.
- A name means one entity.
- Case and surrounding quotes don't matter.

A type sets the entity's type if it already exists. From the next chunk extracted, every alias is
renamed to its entity. Documents already in the store keep the names they have; merge those with a
duplicate search.

## Find duplicates

```python
job = await store.resolution.start(wait=True)  # every source; judge=True asks the model too
groups, total = await store.resolution.candidates(job.job_id)
await store.resolution.decide(job.job_id, groups[0].group_id, "accept", canonical="Customer Help Center")
```

A search finds candidates in four ways, and records the evidence for each:

| Source | Finds |
|---|---|
| Aliases | an alias and its entity, both in the graph |
| Acronyms | initials of a multi-word name that are another entity's name. A strong candidate when the two share a neighbour or a document, or a description spells the acronym out |
| Names | the same name apart from case, spacing, punctuation or a plural, or names spelled alike |
| Meaning | entities described alike, from the vectors LightRAG already stores. No model calls |

**The model judge** is optional and off by default. It costs one model call per group, up to 200
groups. It sees only names, types and descriptions, and says whether the entities are the same and
which name to keep.

**Decisions:**

- **Accept** merges the group into the name you choose. The merge is logged, and the other names
  become aliases of it.
- **Not the Same** remembers the pairs, so a later search never proposes them again.
- **Take Out of the Group** removes one entity from the group.

## Merges and undo

Every merge is logged, whether it comes from a search, from the graph panel, or from
`graph.merge_entities`. The log keeps what undo needs.

```python
for m in await store.graph.merges():
    print(m.sources, "→", m.target, m.blocked_by or "can be undone")
await store.graph.undo_merge(m.merge_id)
```

Undo does these things:

- brings the merged entities back, with their relations;
- takes the relations the merge moved off the target;
- restores the target's description and type, or deletes the target when the merge created it;
- removes the aliases the merge added.

Undo is refused when a later merge touched the same entities: undo that one first.

## Merging entities yourself

When you know some entities are the same and no search found them, merge them by hand on the
console's **Graph → Merges** tab:

1. Under **Merge entities yourself**, search for an entity. Each suggestion shows its type and
   relation count, so look-alikes can be told apart. Pick it to add it to the list.
2. Add the others the same way, up to 10. Take one off with its ✕.
3. **Review and Merge** shows them side by side: type, relations, documents and description.
   **Leave Out** drops one that isn't the same.
4. Choose **the name that stays** (the one with the most relations is chosen to start with), then
   **Merge Into the Chosen Name**.

It is the same merge as everywhere else: logged, aliased, and undone from the log below.

## The legend

```python
from ailn_graphrag.entity.legend import default_types

await store.legend.set(default_types())  # LightRAG's own 11 types, to start from
await store.legend.set(
    [
        {"name": "Organization", "description": "Companies, teams, card issuers.", "slot": 1},
        {"name": "Program", "description": "A card program or benefit.", "slot": 2},
    ]
)
await store.legend.map_types({"organisation": "Organization"}, apply=True)
```

- **Extraction:** a type's description goes into the extraction prompt, so new documents use the
  legend from the next chunk.
- **Existing entities** keep their types until you **map** them. Mapping changes only the type:
  nothing is extracted or embedded again.
- **Colours:** each type picks one of sixteen graph colours, and each colour is used once. Colours
  1–8 are drawn as filled dots, and 9–16 (a second set of in-between hues) as hollow rings, so
  the two sets differ in shape as well as colour. Types without a colour are drawn grey, as
  "Other".
- **No legend:** with no legend, LightRAG's own types apply, and the colours follow how common each
  type is.

## In the console and on the command line

In the console, **Graph** has tabs:

- **Duplicates**: the search, the groups and the review;
- **Merges**: merge entities yourself (search, pick, review), and the log, with Undo;
- **Aliases**: add an alias, import a glossary;
- **Legend**: the editor, and mapping existing types.

On the command line:

```bash
ailn-graphrag aliases import glossary.csv --store chc            # the plan; add --apply to import
ailn-graphrag resolve --store chc                                 # find duplicates; review in the console
ailn-graphrag legend set lightrag --store chc                     # start from LightRAG's types
ailn-graphrag legend map organisation Organization --store chc --apply
```
