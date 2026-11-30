"""`python -m demo`: build the demo video from code (LDR-0065). Commands: plan, scout, capture, explainer."""

from __future__ import annotations

import argparse
import sys

import httpx

from demo import explainer, local, story
from demo import scout as scouting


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
    sub.add_parser("capture", help="read what the explainer shows from the store into demo/out (once per take set)")
    e = sub.add_parser("explainer", help="screenshot each explainer step into demo/out/explainer, for review")
    e.add_argument("--sample", action="store_true", help="invented data instead of the captured store's")
    args = parser.parse_args(argv)
    try:
        if args.command == "plan":
            print(story.plan_text(story.load()))
        elif args.command == "capture":
            cfg = local.load()
            args.server = cfg.server
            print(f"Wrote {explainer.save(explainer.gather(cfg))}.")
        elif args.command == "explainer":
            s = story.load()
            data = explainer.sample() if args.sample else explainer.load()
            steps = [x.id for x in s.scene("explainer").steps]
            for path in explainer.shots(data, steps, explainer.OUT / "explainer", s.page):
                print(path)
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
