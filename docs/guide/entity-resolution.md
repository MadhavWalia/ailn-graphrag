# Duplicates, aliases and the legend

LightRAG merges two entities only when extraction gives them the same name. "CHC" and "Customer
Help Center", "Chargeback" and "Chargebacks", or "Card Member" and "Cardmember" stay separate. AILN
GraphRAG gives you four tools, per store:

- **aliases**: names that mean an entity, renamed to it as documents are extracted, so they never
  become duplicates;
- **duplicate searches**: find the duplicates already in the graph, with the evidence for each;
- **merges** that are logged and can be undone;
- a **legend**: the entity types extraction uses.

```mermaid
flowchart LR
    glossary["Glossary"] --> aliases[("Aliases")]
    aliases --> ingest["Ingest: aliases renamed"]
    search["Duplicate search"] --> review["Decide on a group"]
    review -- "accept" --> merge["Merge (logged)"]
    yours["Your own merge"] --> merge
    merge --> aliases
    merge --> undo["Undo"]
    legend["Legend"] --> ingest
    legend --> retype["Retype existing entities"]
```

## Aliases

An alias is a name that means an entity. From the next chunk extracted, every alias is renamed to
its entity, so new documents never create the duplicate.

=== "CLI"

    ```bash
    ailn-graphrag aliases add CHC "Customer Help Center" --store help
    ailn-graphrag aliases list --store help
    ailn-graphrag aliases remove CHC --store help
    ```

=== "Python"

    ```python
    await store.aliases.add("CHC", "Customer Help Center")
    for a in await store.aliases.list():
        print(a.alias, "→", a.canonical, a.source)  # source: glossary, merge or manual
    await store.aliases.remove("CHC")
    ```

=== "HTTP"

    ```bash
    curl -s -X POST http://127.0.0.1:8621/api/v1/stores/help/aliases -H 'X-AILN-Client: me' \
      -H 'Content-Type: application/json' -d '{"alias": "CHC", "canonical": "Customer Help Center"}'
    curl -s http://127.0.0.1:8621/api/v1/stores/help/aliases
    curl -s -X POST http://127.0.0.1:8621/api/v1/stores/help/aliases/remove -H 'X-AILN-Client: me' \
      -H 'Content-Type: application/json' -d '{"alias": "CHC"}'
    ```

The rules keep the map simple, and an alias that breaks one is refused with the reason:

- An alias can't be the name of another alias's entity: aliases never chain.
- A name means one entity.
- Case and surrounding quotes don't matter.

Documents already in the store keep the names they have; merge those, or find them with a
duplicate search.

## A glossary

A glossary seeds many aliases at once. CSV, one alias per row with an optional type (a header row
is optional):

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

=== "CLI"

    ```bash
    ailn-graphrag aliases import glossary.csv --store help           # the plan: what would change
    ailn-graphrag aliases import glossary.csv --store help --apply   # import it
    ```

=== "Python"

    ```python
    plan = await store.aliases.import_glossary("glossary.csv")  # the plan
    plan.added, plan.unchanged, plan.refused, plan.types
    plan = await store.aliases.import_glossary("glossary.csv", apply=True)
    ```

=== "HTTP"

    ```bash
    curl -s -X POST http://127.0.0.1:8621/api/v1/stores/help/aliases/import -H 'X-AILN-Client: me' \
      -H 'Content-Type: application/json' --data-binary @- <<'JSON'
    {"text": "canonical,alias\nCustomer Help Center,CHC\n", "format": "csv", "apply": false}
    JSON
    ```

A refused row doesn't stop the others; the plan lists each with its reason. A **type** sets the
canonical entity's type when it already exists in the graph.

## Find duplicates

A **duplicate search** looks at every entity of the store and proposes **groups** of names that
may be the same thing, with the evidence for each pair.

=== "CLI"

    ```bash
    ailn-graphrag resolve --store help                     # every source, no model calls
    ailn-graphrag resolve --store help --source name --source acronym
    ailn-graphrag resolve --store help --judge --json      # also ask the model about each group
    ```

=== "Python"

    ```python
    await store.resolution.scope()  # entities and aliases it would look at
    job = await store.resolution.start(wait=True)  # or wait=False for the job's id at once
    groups, total = await store.resolution.candidates(job.job_id, decision="pending")
    for g in groups:
        print(g.group_id, g.names, round(g.score, 2), g.evidence, g.verdict)
    ```

=== "HTTP"

    ```bash
    curl -s -X POST http://127.0.0.1:8621/api/v1/stores/help/resolution/jobs -H 'X-AILN-Client: me' \
      -H 'Content-Type: application/json' -d '{"sources": ["alias", "acronym", "name", "meaning"], "judge": false}'
    curl -s http://127.0.0.1:8621/api/v1/stores/help/resolution/jobs/<job_id>
    curl -s 'http://127.0.0.1:8621/api/v1/stores/help/resolution/jobs/<job_id>/candidates?decision=pending'
    ```

A search finds candidates in four ways, and records the evidence for each:

| Source | Finds |
|---|---|
| `alias` | An alias and its entity, both in the graph |
| `acronym` | Initials of a multi-word name that are another entity's name. A strong candidate when the two share a neighbour or a document, or a description spells the acronym out |
| `name` | The same name apart from case, spacing, punctuation, "&"/"and", a leading "the" or a plural, or names spelled alike |
| `meaning` | Entities described alike, from the vectors LightRAG already stores. No model calls |

- **Groups** join pairs that share a name, strongest first, with at most 8 names in a group. A
  group's **score** is its strongest evidence: 1.0 for an alias, 0.95 for the same name written
  differently, 0.9 for a supported acronym, and the cosine similarity for meaning.
- **The model judge** is optional and off by default. It costs one model call per group, up to
  `judge_max` (200) groups. It sees only names, types and descriptions, and says whether the
  entities are the same, which name to keep, and why.
- One search runs per store at a time. `store.resolution.cancel(job_id)` stops one.
- When a newer search finishes, the older search's undecided groups become `stale`.

## Decide on a group

```python
await store.resolution.decide(job_id, group_id, "accept", canonical="Customer Help Center")
await store.resolution.decide(job_id, group_id, "reject")
await store.resolution.decide(job_id, group_id, "remove", name="Help Desk")
await store.resolution.decide(job_id, group_id, "reopen")
```

| Action | Does |
|---|---|
| `accept` | Merges the group into `canonical` (one of its names), optionally with `target_data` (`entity_type`, `description`). The merge is logged, and the other names become its aliases |
| `reject` | Not the same: remembers the group's pairs, so a later search never proposes them again |
| `remove` | Takes one name out of the group (and remembers it as different from the rest) |
| `reopen` | Puts a rejected group back to `pending` |

Decisions are `pending`, `accepted`, `rejected` or `stale`. With the judge on,
`store.resolution.judged_same(job_id)` lists the groups the model called the same. Over HTTP:
`POST …/resolution/jobs/{job_id}/candidates/{group_id}/decision` with
`{"action": "accept", "canonical": "…"}`.

## Merge entities yourself

When you know entities are the same and no search found them, merge them directly. It is the same
logged, aliased, undoable merge:

=== "Python"

    ```python
    await store.graph.merge_entities(["Card Member", "Cardmember", "card members"], into="Card Member")
    ```

=== "HTTP"

    ```bash
    curl -s -X POST http://127.0.0.1:8621/api/v1/stores/help/graph/entities/merge -H 'X-AILN-Client: me' \
      -H 'Content-Type: application/json' \
      -d '{"sources": ["Cardmember", "card members"], "target": "Card Member"}'
    ```

To find the look-alikes first, `store.graph.search_labels("card member")` lists names like a text,
and `store.graph.briefs(names)` gives each one's type and relation count.

## Merges and undo

Every merge is logged, whether it comes from a decision, a rename into an existing name, or
`graph.merge_entities`. The log keeps what undo needs.

=== "Python"

    ```python
    for m in await store.graph.merges():
        print(m.sources, "→", m.target, m.merged_at, m.blocked_by or "can be undone")
    await store.graph.undo_merge(m.merge_id)
    ```

=== "HTTP"

    ```bash
    curl -s http://127.0.0.1:8621/api/v1/stores/help/merges
    curl -s -X POST http://127.0.0.1:8621/api/v1/stores/help/merges/<merge_id>/undo -H 'X-AILN-Client: me'
    ```

Undo does these things:

- brings the merged entities back, with their relations;
- takes the relations the merge moved off the target;
- restores the target's description and type, or deletes the target when the merge created it;
- removes the aliases the merge added.

Edits made to the target since the merge are lost. Undo is refused while a later merge touched
the same entities (`blocked_by` says which): undo that one first.

## The legend

A **legend** is the list of entity types extraction is told to use, each with a description. With
no legend, LightRAG's own types apply.

=== "CLI"

    ```bash
    ailn-graphrag legend show --store help                  # the legend, and the types the graph holds
    ailn-graphrag legend set lightrag --store help          # start from LightRAG's own types
    ailn-graphrag legend set legend.yml --store help        # your own
    ailn-graphrag legend set none --store help              # remove it: LightRAG's types again
    ailn-graphrag legend map organisation Organization --store help           # how many would change
    ailn-graphrag legend map organisation Organization --store help --apply   # retype them
    ```

=== "Python"

    ```python
    from ailn_graphrag.entity.legend import default_types

    await store.legend.set(default_types())  # LightRAG's own 11 types, to start from
    await store.legend.set(
        [
            {"name": "Organization", "description": "Companies, teams, card issuers.", "slot": 1},
            {"name": "Program", "description": "A card program or benefit.", "slot": 2},
        ]
    )
    await store.legend.types_in_graph()  # each type the graph holds, its count, in the legend or not
    await store.legend.map_types({"organisation": "Organization"}, apply=True)
    await store.legend.set([])  # remove it
    ```

=== "HTTP"

    ```bash
    curl -s http://127.0.0.1:8621/api/v1/stores/help/legend
    curl -s -X PUT http://127.0.0.1:8621/api/v1/stores/help/legend -H 'X-AILN-Client: me' \
      -H 'Content-Type: application/json' \
      -d '[{"name": "Organization", "description": "Companies, teams, card issuers.", "slot": 1}]'
    curl -s -X POST http://127.0.0.1:8621/api/v1/stores/help/legend/map-types -H 'X-AILN-Client: me' \
      -H 'Content-Type: application/json' -d '{"mapping": {"organisation": "Organization"}, "apply": true}'
    ```

A legend file for `legend set` is a YAML list:

```yaml
- name: Organization
  description: Companies, teams, card issuers.
  slot: 1
- name: Program
  description: A card program or benefit.
```

- **Extraction:** the types and their descriptions go into the extraction prompt, so new
  documents use the legend from the next chunk. An entity that fits no type is typed `Other`,
  which is always there and can't be listed.
- **Existing entities** keep their types until you **map** them. Mapping changes only the type:
  nothing is extracted or embedded again, and no model is called.
- **Types are matched as LightRAG stores them**: spaces removed and lower-cased, so the legend's
  `Natural Object` matches the graph's `naturalobject`.
- **Limits:** at most 40 types; a name is up to 60 letters, digits, spaces and `- ' / &`; a
  description up to 300 characters; no two names the same to LightRAG.
- **Colours:** `slot` (1–16, each used once, or none) is the colour a graph view draws the type
  in. Types without one are drawn as `Other`.
