# The demo film

A silent film of about 4¼ minutes for non-technical viewers (LDR-0065, LDR-0066): the problem,
why plain AI search falls short, what LightRAG does differently, how one article becomes part of
the store, how a question is answered, then the real console, and a recap. Everything is made
from code, so every build is the same: `storyboard.yml` holds the scenes, beats and captions;
the explanation scenes are frame-rendered motion graphics (`motion/`), the console scenes are
the real console, recorded.

| Command | Does |
|---|---|
| `python -m demo plan` | Checks the storyboard; prints its scenes, beats and total length |
| `python -m demo scout --store chc --question "…" [--write]` | For the question: the articles the answer draws on, the terms worth searching, the strongest duplicate groups. `--write` drafts `chc.local.yml` |
| `python -m demo capture` | Once: reads what the film shows (article A, the map, the question's keywords and evidence) into `out/explainer.json`, and asks the question in the console to keep the answer in `out/answer.json` (it refuses an answer that doesn't list article A) |
| `python -m demo render [--scene ID] [--any-font]` | Renders the motion scenes frame by frame into `out/clips/` (an MP4 and a timeline each); each must last exactly its beats. Needs BentonSans, unless `--any-font` (drafts) |
| `python -m demo record [--scene ID] [--speed 1] [--shots] [--headed]` | Records the console scenes into `out/clips/` (the answer replayed from the capture) |
| `python -m demo build` | Captions every captioned scene, fades each in and out, and joins them into `out/demo.mp4` (1920×1080, 30 fps, H.264, no audio); prints the length |
| `python -m demo check [--scene ID] [--every 0.5] [--any-font]` | Draws every motion scene with the capture and lists text that doesn't show properly (off the frame, in the caption band, over other text or a dot, cut off), with a still of each in `out/check/`; brief overlaps while things move are listed apart |
| `python -m demo motion SCENE [--stills 0,45,90] [--any-font]` | Previews one motion scene: chosen frames as PNGs, or the scene as an MP4, into `out/motion/` |

## On the Mac

1. Start the server (`ailn-graphrag serve`) with the store loaded.
2. `python -m demo scout --store chc --question "…" --write`, then check `demo/chc.local.yml`:
   article A (one of the sources), the graph term, and, if you like, `title:` and `uses:`.
3. `python -m demo capture`
4. `python -m demo check`: it should say "0 problem(s)"; send `out/check/` if not.
5. `python -m demo render` (about 10 minutes: every frame is drawn)
6. `python -m demo record --shots`, and look at `out/clips/*.png`, one per console step.
7. `python -m demo build`: the film is `demo/out/demo.mp4`.

**The browser.** Where `playwright install chromium` can't download (the enterprise Mac), place
Chrome for Testing by hand under Playwright's cache folder
(`~/Library/Caches/ms-playwright/chromium-<n>/chrome-mac-arm64/Google Chrome for Testing.app`):
every command, the frame renderer and the browser tests find the newest one there when
Playwright's own isn't installed (`demo/chrome.py`). Or set `AILN_CHROMIUM` to the executable's
path. `AILN_CHROMIUM_HEADED=1` shows the window, if the Mac won't run it headless.

The local file can also set `title:`, `tagline:`, `uses:`, `answer:` (the answer's words as the
answering scene shows them), `highlights:` (phrases of the question highlighted wherever the film
shows it) and `title_background:` (a picture behind the title, e.g.
`demo/local/title-background.png`; `demo/local/` is gitignored too). The film shows `question:` as
the local file words it, so rewording it needs no new capture (`render` and `record` again).

`chc.local.yml` and `out/` are gitignored: they hold the store's content. `example.yml` shows
the local file's shape. `build` uses the ffmpeg on the `PATH` if there is one, else the one
bundled in `imageio-ffmpeg` (in the dev group).

The motion scenes are deterministic: every value is a function of the frame number, and the
renderer starts Chromium so that a frame's pixels never depend on the frames drawn before it
(`frames.LAUNCH_ARGS`). Tests check both.
