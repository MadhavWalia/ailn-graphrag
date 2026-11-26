"""Check results shared by ``ailn-graphrag doctor`` and ``gateway-check`` (ported from cfr_v2's smoke)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

Status = Literal["PASS", "FAIL", "SKIP", "INFO"]


@dataclass(frozen=True)
class Check:
    name: str
    status: Status
    detail: str = ""
    required: bool = True  # a FAIL here fails the command; informational checks never do


def report(checks: Sequence[Check], title: str, echo: Callable[[str], None] = print) -> int:
    """Print one line per check and a verdict; return the exit code (1 if a required check failed)."""
    for c in checks:
        echo(f"[{c.status}] {c.name}" + (f": {c.detail}" if c.detail else ""))
    failed = [c for c in checks if c.required and c.status == "FAIL"]
    echo(f"{title}: {len(failed)} problem{'s' if len(failed) != 1 else ''}" if failed else f"{title}: OK")
    return 1 if failed else 0
