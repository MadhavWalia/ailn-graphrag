# The demo video

A silent walkthrough of about 3.5 minutes for non-technical viewers: how AILN GraphRAG and
LightRAG work, then the console. Everything is built from code, so every take is the same:
`storyboard.yml` holds the scenes, captions and timings, and `python -m demo` builds the video.

| Command | Does |
|---|---|
| `python -m demo plan` | Checks the storyboard; prints its scenes, steps and total length |
| `python -m demo scout --store chc --question "…" [--write]` | For the question: the articles the answer draws on, the terms worth searching, the strongest duplicate groups. `--write` drafts `chc.local.yml` |
| `python -m demo capture` | Reads what the explainer shows (article A, the map, the question's evidence) into `out/explainer.json`, once |
| `python -m demo explainer [--sample]` | Screenshots each explainer step into `out/explainer/` for review; `--sample` uses invented data |
| `record`, `build` | Coming in the next steps |

## On the Mac

1. Start the server (`ailn-graphrag serve`) with the store loaded.
2. Run `python -m demo scout --store chc --question "…" --write`. Check the picks in
   `demo/chc.local.yml`: the article A the explainer follows (one of the sources), the graph
   term, and the two names to merge.
3. Run `python -m demo capture`, then `python -m demo explainer` to see the explainer with the
   real article.

`chc.local.yml` and `out/` are gitignored: they name the store's content. `example.yml` shows
the local file's shape. Scout changes nothing in the store; it asks the model once, for the
question's keywords.
