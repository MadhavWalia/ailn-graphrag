"""`python -m demo`: build the demo video from code (LDR-0065). Commands: plan, scout, capture, explainer, record, build, motion."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx

from demo import console, explainer, film, frames, local, story
from demo import scout as scouting


@contextmanager
def _browser(*, headed: bool = False, motion: bool = False) -> Iterator[Any]:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = frames.launch(p.chromium) if motion else p.chromium.launch(headless=not headed)
        try:
            yield browser
        finally:
            browser.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m demo", description="Build the demo video from code.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan", help="check the storyboard; print its scenes and total length")
    s = sub.add_parser("scout", help="find the question's sources, graph terms and duplicate groups in a store")
    s.add_argument("--store", required=True)
    s.add_argument("--question", required=True)
    s.add_argument("--server", default="http://127.0.0.1:8621")
    s.add_argument("--write", action="store_true", help="draft demo/chc.local.yml from the best picks")
    s.add_argument("--force", action="store_true", help="with --write: replace an existing chc.local.yml")
    sub.add_parser(
        "capture", help="read the explainer's data and the answer's stream from the store into demo/out, once"
    )
    e = sub.add_parser("explainer", help="screenshot each explainer step into demo/out/explainer, for review")
    e.add_argument("--sample", action="store_true", help="invented data instead of the captured store's")
    r = sub.add_parser("record", help="record every scene (cards, explainer, console) into demo/out/clips")
    r.add_argument("--scene", action="append", help="only this scene (repeatable)")
    r.add_argument("--speed", type=float, default=1.0, help="hold and glide time multiplier; 1 is the video's pace")
    r.add_argument("--shots", action="store_true", help="also a screenshot at the end of every step")
    r.add_argument("--headed", action="store_true", help="show the browser while recording")
    sub.add_parser("build", help="caption the clips and join them into demo/out/demo.mp4")
    m = sub.add_parser("motion", help="render one motion scene: stills for review, or the whole scene as an MP4")
    m.add_argument("scene", help=f"one of: {', '.join(frames.scenes())}")
    m.add_argument("--stills", help="frame numbers, comma-separated (e.g. 0,45,90): PNGs instead of an MP4")
    m.add_argument("--any-font", action="store_true", help="don't require BentonSans (drafts off the Mac)")
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            print(story.plan_text(story.load()))
        elif args.command == "capture":
            cfg = local.load()
            args.server = cfg.server
            print(f"Wrote {explainer.save(explainer.gather(cfg))}.")
            with _browser() as browser:
                print(f"Wrote {console.capture_answer(browser, story.load(), cfg)}.")
        elif args.command == "explainer":
            s = story.load()
            data = explainer.sample() if args.sample else explainer.load()
            steps = [x.id for x in s.scene("explainer").steps]
            for path in explainer.shots(data, steps, explainer.OUT / "explainer", s.page):
                print(path)
        elif args.command == "record":
            cfg = local.load()
            args.server = cfg.server
            s = story.load()
            data = explainer.load()
            vals = film.values(s, cfg, data)
            with _browser(headed=args.headed) as browser:
                done = film.record_pages(browser, s, vals, explainer.page_html(data), args.scene, speed=args.speed)
                done += console.record(browser, s, cfg, args.scene, speed=args.speed, shots=args.shots)
            for tl in done:
                print(f"{tl.video}  {tl.steps[-1]['end']:.1f} s")
        elif args.command == "motion":
            data = explainer.load() if explainer.DATA.exists() else explainer.sample()
            font = None if args.any_font else frames.FONT
            with _browser(motion=True) as browser:
                if args.stills:
                    numbers = [int(x) for x in args.stills.split(",") if x.strip()]
                    for path in frames.stills(
                        browser, args.scene, data, numbers, frames.HERE / "out" / "motion", font=font
                    ):
                        print(path)
                else:
                    out, n = frames.render(
                        browser, args.scene, data, frames.HERE / "out" / "motion" / f"{args.scene}.mp4", font=font
                    )
                    print(f"Wrote {out}: {n} frames, {story.clock(n / 30)}.")
        elif args.command == "build":
            cfg = local.load()
            s = story.load()
            vals = film.values(s, cfg, explainer.load())
            with _browser() as browser:
                files = film.captions(browser, s, vals)
            out = film.build(s, files)
            print(f"Wrote {out}: {story.clock(film.duration(out))}.")
        else:
            found = scouting.scout(args.server, args.store, args.question)
            print(scouting.report(found, args.question))
            if args.write:
                path = scouting.write(scouting.draft(found, args.server, args.store, args.question), force=args.force)
                print(f"\nWrote {path}. Check it, then run the next step.")
    except httpx.TransportError:
        print(f"error: can't reach {args.server}: is `ailn-graphrag serve` running?", file=sys.stderr)
        return 1
    except story.StoryError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
