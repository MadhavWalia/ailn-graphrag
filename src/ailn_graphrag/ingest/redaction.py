"""Redaction before indexing (C01, LDR-0034): ee-utils masking, behind a small protocol.

A ``Masker`` replaces personal data in a text. The ee-utils one reads the ``redaction:`` section of
the ee-config file (``config_gpt.yml``), as the prototype did. Redaction runs on worker threads so
the event loop stays free. A text that fails to redact is never indexed unredacted: the document
fails with ``RedactionFailedError`` (its type only, since library errors can carry text).
"""

from __future__ import annotations

import asyncio
from typing import Any, Protocol


class RedactionFailedError(RuntimeError):
    pass


class Masker(Protocol):
    def mask(self, text: str) -> str: ...


class EEUtilsMasker:
    """``ee_utils.redaction.redact_text`` with the ``redaction:`` settings of the ee-config file."""

    def __init__(self, config: Any = None) -> None:
        from ee_utils.redaction import redact_text

        if config is None:
            from ee_config import load_config

            config = load_config().redaction
        self._config = config
        self._redact_text = redact_text

    def mask(self, text: str) -> str:
        return self._redact_text(text, self._config).text


async def redact(masker: Masker, text: str) -> str:
    try:
        return await asyncio.to_thread(masker.mask, text) if text else text
    except Exception as exc:  # noqa: BLE001 - keep the type, never the message
        raise RedactionFailedError(f"redaction failed: {type(exc).__name__}") from None
