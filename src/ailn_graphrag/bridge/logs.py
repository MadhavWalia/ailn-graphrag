"""Keep document text out of LightRAG's logs (P2, P3; ported from cfr_v2's lightrag_engine).

At INFO, LightRAG logs entity names, queries and chunk previews. Its logger is set to ERROR, and
records it does emit keep their message only when they start with one of the prefixes known to
carry ids, counts and storage names; others are reduced to their source location.
"""

from __future__ import annotations

import logging
import re

SAFE_PREFIXES = (
    "Aborting pipeline batch",
    "Error embedding pending vector ops",
    "Failed to extract document",
    "Merging stage failed",
    "Pipeline halted",
    # A refused delete or purge (lightrag.py:7272-7285, 8673): a doc id, anchor namespaces, a write
    # state, operation hashes and the remedy; no content (seen on the Mac: a redacted retry's
    # refusal read "message withheld", hiding that Repair was the fix).
    "Refusing to delete document",
    "Refusing to purge document",
)


# AILN's own gateway errors, worded without content by design (llm/gateway.py): the program, the
# failure kind, the tries, the HTTP status, the exception type and a fixed error kind. LightRAG
# repeats them in "Failed to extract …: <error>"; the error alone may pass (seen on the Mac: a
# retry's every failure read "message withheld", hiding a gateway refusal).
MODEL_ERROR = re.compile(
    r"(lightrag(?:\.[a-z_]+)?): (rate_limited|timeout|transient|auth|blocked|rejected|bug)"
    r"(?: after \d+ tries)? \((?:HTTP \d{3}, )?[A-Za-z_]+(?:: [a-z_]+)?\)"
)


def model_error(message: str) -> str | None:
    """The content-free AILN gateway error inside ``message``, if there is one."""
    found = MODEL_ERROR.search(message)
    return found.group(0) if found else None


class NoTextInLightRagLogs(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        if message.lstrip("[] ").startswith(SAFE_PREFIXES):
            return True
        known = model_error(message)
        if known is not None:
            record.msg, record.args = "%s (%s:%d)", (known, record.filename, record.lineno)
        else:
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
