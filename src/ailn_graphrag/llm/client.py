"""P2 model-client interface and error taxonomy (lld/modules/p2-llm-gateway).

Code never talks to the gateway directly; it calls a ``ModelClient``. The gateway-backed client is
in ``gateway.py``; tests use the fakes in ``fake.py``. Ported from cfr_v2's ``llm/client.py``
(LDR-0003), without cfr's case and task ids, per-case budgets, run-retry statuses and ``redacted``
flag, which have no meaning here (LDR-0027).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator


class _Frozen(BaseModel):
    """Strict, immutable request and response models."""

    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)


def canonical_hash(value: Any) -> str:
    """Hex SHA-256 of ``value`` as canonical JSON (sorted keys, no whitespace, UTF-8)."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ChatTurn(_Frozen):
    role: Literal["user", "assistant"]
    content: str


class ModelRequest(_Frozen):
    program_id: str = Field(min_length=1)
    program_version: str = Field(min_length=1)
    # Untrusted content (document text, a user's question) goes in delimited data fields or
    # messages, never into the instructions.
    instructions: str = Field(min_length=1)
    inputs: dict[str, JsonValue]
    # JSON schema for structured output; None asks for plain text, returned as {"text": ...}.
    output_schema: dict[str, JsonValue] | None = None
    # A conversation already formatted by the caller (LightRAG's prompts), sent after the
    # instructions in place of the single user message built from ``inputs``.
    messages: tuple[ChatTurn, ...] = ()

    @model_validator(mode="after")
    def _messages_or_inputs(self) -> ModelRequest:
        if self.messages and self.inputs:
            raise ValueError("give either inputs or messages, not both")
        if self.messages and self.messages[-1].role != "user":
            raise ValueError("the conversation must end with a user turn")
        return self

    @property
    def input_hash(self) -> str:
        hashed: dict[str, Any] = {
            "program": self.program_id,
            "version": self.program_version,
            "instructions": self.instructions,
            "inputs": self.inputs,
        }
        if self.output_schema is not None:  # absent from the hash when unset
            hashed["output_schema"] = self.output_schema
        if self.messages:
            hashed["messages"] = [t.model_dump(mode="json") for t in self.messages]
        return canonical_hash(hashed)


class ModelUsage(_Frozen):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)


class ModelResponse(_Frozen):
    output: dict[str, JsonValue]
    usage: ModelUsage
    model_id: str


class ModelError(RuntimeError):
    error_code: str = "MODEL_ERROR"


class RetryableModelError(ModelError):
    """429, timeout or 5xx after the client's own retries; worth trying again later."""

    error_code = "MODEL_RETRYABLE"

    def __init__(self, message: str = "", *, retry_after_sec: float | None = None) -> None:
        super().__init__(message)
        # Earliest sensible retry, e.g. from a 429's Retry-After.
        self.retry_after_sec = retry_after_sec


class ModelRateLimitedError(RetryableModelError):
    error_code = "MODEL_RATE_LIMITED"


class ModelTimeoutError(RetryableModelError):
    error_code = "MODEL_TIMEOUT"


class PermanentModelError(ModelError):
    """Retrying cannot help: rejected request, blocked content, invalid output, client bug."""

    error_code = "MODEL_PERMANENT"


class ModelBlockedError(PermanentModelError):
    """Firewall 403 or content filter."""

    error_code = "MODEL_BLOCKED"


class ModelConfigError(PermanentModelError):
    """The model can't be used as configured (e.g. safechain redaction left on)."""

    error_code = "MODEL_CONFIG"


class ModelOutputInvalidError(PermanentModelError):
    """The model kept returning output that does not match ``output_schema``."""

    error_code = "MODEL_OUTPUT_INVALID"


class ModelStreamInterruptedError(ModelError):
    """A streamed answer stopped after some of it was sent (a cut connection, a content filter
    mid-answer, the deadline). What was sent stands; the caller says it is incomplete."""

    error_code = "MODEL_STREAM_INTERRUPTED"

    def __init__(self, message: str, *, blocked: bool = False) -> None:
        super().__init__(message)
        self.blocked = blocked


class ModelClient(Protocol):
    async def complete(self, request: ModelRequest) -> ModelResponse: ...


STREAM_MODES = ("auto", "on", "off")
