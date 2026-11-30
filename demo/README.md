# The demo video

A silent walkthrough of about 3.5 minutes for non-technical viewers: how AILN GraphRAG and
LightRAG work, then the console. Everything is built from code, so every take is the same:
`storyboard.yml` holds the scenes, captions and timings, and `python -m demo` builds the video.

| Command | Does |
|---|---|
| `python -m demo plan` | Checks the storyboard; prints its scenes, steps and total length |
| `python -m demo scout --store chc --question "…" [--write]` | For the question: the articles the answer draws on, the terms worth searching, the strongest duplicate groups. `--write` drafts `chc.local.yml` |
| `python -m demo capture` | Once: reads what the explainer shows into `out/explainer.json`, and asks the question in the console to keep the answer's stream in `out/answer.json` (it refuses an answer that doesn't list article A) |
| `python -m demo explainer [--sample]` | Screenshots each explainer step into `out/explainer/` for review; `--sample` uses invented data |
| `python -m demo record [--scene ID] [--speed 1] [--shots] [--headed]` | Records every scene into `out/clips/` (a `.webm` and a timeline `.json` each): the cards, the explainer, and the console (the answer replayed from the capture; the merge undone after its scene and the graph's counts checked) |
| `python -m demo motion SCENE [--stills 0,45,90] [--any-font]` | Renders a motion scene frame by frame (LDR-0066) into `out/motion/`: the whole scene as an MP4, or chosen frames as PNGs. It needs BentonSans, unless `--any-font` (drafts) |
| `python -m demo build` | Renders each caption as a bar image, lays them over the clips at their logged times, fades each scene in and out, and joins them into `out/demo.mp4` (1920×1080, 30 fps, H.264, no audio); prints the length |

## On the Mac

1. Start the server (`ailn-graphrag serve`) with the store loaded.
2. Run `python -m demo scout --store chc --question "…" --write`. Check the picks in
   `demo/chc.local.yml`: the article A the explainer follows (one of the sources), the graph
   term, and the two names to merge.
3. Run `python -m demo capture`, then `python -m demo explainer` to see the explainer with the
   real article.
4. Run `python -m demo record --shots` and look at `out/clips/*.png`, one per step.
5. Run `python -m demo build`: the video is `demo/out/demo.mp4`.

`build` needs ffmpeg: the one on the `PATH` if there is one, else the one bundled in
`imageio-ffmpeg` (in the dev group, so `--group dev` installs it).

`chc.local.yml` and `out/` are gitignored: they name the store's content. `example.yml` shows
the local file's shape. Scout changes nothing in the store; it asks the model once, for the
question's keywords.
