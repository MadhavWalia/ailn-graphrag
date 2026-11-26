"""The ``ailn-graphrag`` command line.

The only place ``.env`` is read (P1): ``main`` loads it from the working directory, without
overriding variables already set, and then resolves ``Settings`` once.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from ailn_graphrag import __version__
from ailn_graphrag.config import Settings, SettingsError, load_settings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ailn-graphrag",
        description="AILN GraphRAG: LightRAG knowledge graphs as a Python package and a localhost console.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", metavar="command")

    show = commands.add_parser("settings", help="Show the resolved settings and where each came from")
    show.set_defaults(handler=_settings)
    return parser


def _settings(_args: argparse.Namespace, settings: Settings) -> int:
    rows = settings.display() + [("host (fixed)", settings.host, "default")]
    width = max(len(name) for name, _, _ in rows)
    for name, value, source in rows:
        print(f"{name:<{width}}  {value or '-':<56}  {source}")
    return 0


def main(argv: Sequence[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        sys.exit(0)

    from dotenv import load_dotenv

    load_dotenv(Path.cwd() / ".env", override=False)
    try:
        settings = load_settings()
    except SettingsError as exc:
        print(f"ailn-graphrag: {exc}", file=sys.stderr)
        sys.exit(2)
    sys.exit(args.handler(args, settings))


if __name__ == "__main__":
    main()
