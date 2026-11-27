"""Keep document text out of LightRAG's logs (P2, P3; ported from cfr_v2's lightrag_engine).

At INFO, LightRAG logs entity names, queries and chunk previews. Its logger is set to ERROR, and
records it does emit keep their message only when they start with one of the prefixes known to
carry ids, counts and storage names; others are reduced to their source location.
"""

from __future__ import annotations

import logging

SAFE_PREFIXES = (
    "Aborting pipeline batch",
    "Error embedding pending vector ops",
    "Failed to extract document",
    "Merging stage failed",
    "Pipeline halted",
)


class NoTextInLightRagLogs(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if not record.getMessage().lstrip("[] ").startswith(SAFE_PREFIXES):
            record.msg, record.args = "message withheld (%s:%d)", (record.filename, record.lineno)
        return True


def quiet_lightrag_logs(level: int = logging.ERROR) -> None:
    """Idempotent: ERROR level for LightRAG, WARNING for per-request HTTP logs, and the filter.

    Importing ``lightrag.utils`` sets LightRAG's logger to INFO (``utils.py:105``), so it is imported
    here first: called before LightRAG's first import, the level would otherwise be reset after it
    (seen on the Mac: every INFO line printed as "message withheld")."""
    import importlib

    importlib.import_module("lightrag.utils")  # its import-time setLevel(INFO) must come before ours

    lightrag = logging.getLogger("lightrag")
    lightrag.setLevel(level)
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    if not any(isinstance(f, NoTextInLightRagLogs) for f in lightrag.filters):
        lightrag.addFilter(NoTextInLightRagLogs())
