"""The local file (``demo/chc.local.yml``): one recording's specifics, kept out of git (LDR-0065).

It names a store's content (the question, an article, entity names), so only its shape is
committed, in ``demo/example.yml``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from demo.story import HERE, StoryError

LOCAL = HERE / "chc.local.yml"
# What the local file may set beyond the recording's specifics: the title's words and picture,
# the closing uses, the answer's words as the answering scene shows them, and the question's
# phrases to highlight wherever the film shows the question.
OVERRIDES = ("title", "tagline", "uses", "answer", "title_background", "highlights")


@dataclass(frozen=True)
class Local:
    server: str
    store: str
    question: str
    article: str
    graph_search: str
    graph_open: str
    merge_names: tuple[str, ...]
    merge_keep: str
    overrides: dict[str, Any] = field(
        default_factory=dict
    )  # title, tagline, uses, answer, title_background, highlights

    @property
    def api(self) -> str:
        return self.server.rstrip("/") + "/api/v1"


def _text(raw: dict[str, Any], *keys: str) -> str:
    v: Any = raw
    for k in keys:
        v = v.get(k) if isinstance(v, dict) else None
    if not isinstance(v, str) or not v.strip():
        raise StoryError(f"{LOCAL.name}: {'.'.join(keys)} is required (see demo/example.yml)")
    return v.strip()


def load(path: Path = LOCAL) -> Local:
    if not path.exists():
        raise StoryError(f"{path} doesn't exist: copy demo/example.yml, or run `python -m demo scout … --write`")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    names = (raw.get("merge") or {}).get("names") or []
    if not isinstance(names, list) or len({str(n).strip() for n in names}) < 2:
        raise StoryError(f"{path.name}: merge.names needs two or more different names")
    keep = _text(raw, "merge", "keep")
    names_t = tuple(str(n).strip() for n in names)
    if keep not in names_t:
        raise StoryError(f"{path.name}: merge.keep must be one of merge.names")
    return Local(
        server=str(raw.get("server") or "http://127.0.0.1:8621"),
        store=_text(raw, "store"),
        question=_text(raw, "question"),
        article=_text(raw, "article"),
        graph_search=_text(raw, "graph", "search"),
        graph_open=_text(raw, "graph", "open"),
        merge_names=names_t,
        merge_keep=keep,
        overrides=_overrides(raw, path),
    )


def _overrides(raw: dict[str, Any], path: Path) -> dict[str, Any]:
    out = {k: raw[k] for k in OVERRIDES if k in raw}
    marks = out.get("highlights")
    if marks is not None and (not isinstance(marks, list) or not all(isinstance(m, str) and m.strip() for m in marks)):
        raise StoryError(f"{path.name}: highlights must be a list of phrases from the question")
    return out
