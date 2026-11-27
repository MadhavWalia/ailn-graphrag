"""Span attribute allowlist (P3, lld/modules/p3-telemetry; ported from cfr_v2, cfr LDR-0012).

Span attributes are passed as short names and exported as ``ailn.<name>``. Only the names below are
exported; anything else is dropped with a one-time warning, so document text, chunks, prompts or
queries cannot reach traces through an ad-hoc attribute. Adding a name is a deliberate change: its
value must never carry content, only names, ids, counts, codes and statuses.

Metric labels are separate and narrower: a small fixed set the code chooses, never an id of a
document or a query (one series per document would follow).
"""

from __future__ import annotations

PREFIX = "ailn."

SPAN_ATTRIBUTES: frozenset[str] = frozenset(
    {
        # scheduling and retries
        "attempt",
        "max_attempts",
        "queue_wait_sec",
        # stages and outcomes
        "stage",
        "program_version",
        "outcome",
        "error_type",
        # model calls: names, codes and counts only, never prompt or response content
        "program",
        "model",
        "http_status",
        "input_tokens",
        "output_tokens",
        # streamed model calls (LDR-0038)
        "streamed",
        "pieces",
        # store imports (LDR-0040): phase names and counts only
        "phase",
        "items",
        "documents",
        # HTTP requests (M2): the route's template and the method, never the path's values
        "route",
        "method",
    }
)

# Every value comes from a small fixed set: stage, outcome, status; program (a program id or an
# embedding purpose), kind (chat or embedding) and direction (input or output tokens).
METRIC_LABELS: frozenset[str] = frozenset({"stage", "outcome", "status", "program", "kind", "direction"})
