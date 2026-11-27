"""Model client backed by the enterprise GenAI gateway through safechain (P2, LDR-0003).

Ported from cfr_v2's ``llm/gateway.py`` (cfr LDR-0013). The prototype built a model per call with
``safechain.core.model.amodel("3", params, elf_headers())``. That builder is
synchronous despite its name (it reads ee-config and fetches an IDaaS token),
and the model it returns refreshes its own token when it expires, so here one
model per process serves every call: built off the event loop, rebuilt only
after a 401. Trace headers go on each request as ``extra_headers``; safechain
merges build-time headers into the shared config, so they would stick. The
openai SDK's own retries are turned off (``max_retries=0``) so they don't stack
on these:

- every failure is classified once (``classify``) from the HTTP status, falling
  back to the prototype's message checks;
- 429s pause the whole process through the shared ``RateGate`` and don't use up
  attempts; the call deadline bounds them;
- timeouts, 5xx, connection errors and 401s (the model is rebuilt for a fresh
  token) retry with jittered exponential backoff;
- 403 firewall / content-filter blocks (on the prompt or the output, including langchain-openai's
  ValueError for an answer the filter withheld), refusals,
  other 4xx and client or config errors fail at once;
- exhausting retries raises ``RetryableModelError`` subclasses, so the caller can
  try again later rather than fail.

AILN applies its own redaction policy at ingest (``AILN_REDACT``, LDR-0019), so safechain's
redaction must be ``disabled`` in the model config: masking every call would make the policy
meaningless. The client refuses a model with redaction on.

Logs and spans carry the program, status and exception type only, never the
exception message (it can quote the prompt) or any request content.
"""

from __future__ import annotations

import asyncio
import enum
import json
import random
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from ailn_graphrag.telemetry import (
    elf_headers,
    get_logger,
    model_call,
    record_llm_call,
    record_retry,
    set_attributes,
    span,
)

from .client import (
    ModelBlockedError,
    ModelConfigError,
    ModelError,
    ModelOutputInvalidError,
    ModelRateLimitedError,
    ModelRequest,
    ModelResponse,
    ModelStreamInterruptedError,
    ModelTimeoutError,
    ModelUsage,
    PermanentModelError,
    RetryableModelError,
)
from .limiter import RateGate
from .settings import GatewaySettings

logger = get_logger(__name__)

# (model_key, params) -> LangChain chat model (safechain's SafeAzureChatOpenAI) with ``ainvoke``.
ModelFactory = Callable[[str, dict[str, Any]], Awaitable[Any]]


async def safechain_model(model_key: str, params: dict[str, Any]) -> Any:
    """safechain's model for ``model_key``, built on a worker thread (the builder blocks).

    IDaaS auth, token refresh, the amexcerts CA bundle and gateway routing stay inside safechain.
    """
    from safechain.core.model import model

    from ailn_graphrag.telemetry import safechain_httpx_kwargs

    return await asyncio.to_thread(model, model_key, params | safechain_httpx_kwargs())


class Failure(enum.Enum):
    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"
    TRANSIENT = "transient"  # 5xx, 408/409, connection errors, unknown runtime errors
    AUTH = "auth"  # 401: gateway token blips; the model is rebuilt with a fresh token
    BLOCKED = "blocked"  # 403 firewall, content filter
    REJECTED = "rejected"  # other 4xx: the request itself is wrong
    BUG = "bug"  # programming or configuration error on our side


RETRIED = frozenset({Failure.RATE_LIMITED, Failure.TIMEOUT, Failure.TRANSIENT, Failure.AUTH})


@dataclass(frozen=True)
class Classified:
    failure: Failure
    status: int | None = None
    retry_after_sec: float | None = None


_TRANSIENT_STATUSES = frozenset({408, 409, 500, 502, 503, 504})
_TRANSIENT_TYPES = frozenset(
    {
        "APIConnectionError",
        "APITimeoutError",
        "InternalServerError",
        "ConnectError",
        "ConnectTimeout",
        "ReadError",
        "ReadTimeout",
        "WriteTimeout",
        "PoolTimeout",
        "RemoteProtocolError",
    }
)
_BUG_TYPES = (TypeError, AttributeError, KeyError, NameError, NotImplementedError, ImportError, FileNotFoundError)
# Raised while building the model: unknown model key, missing IDaaS section, ...
_BUG_TYPE_NAMES = frozenset({"ConfigValidationError"})
# cfr V1's message checks, kept as a fallback for wrappers that drop the status code.
_MSG_RATE_LIMITED = re.compile(r"\b429\b|Too Many Requests", re.IGNORECASE)
_MSG_BLOCKED = re.compile(r"\b403\b|Forbidden|Firewall", re.IGNORECASE)
_MSG_AUTH = re.compile(r"\b401\b|Unauthorized", re.IGNORECASE)
_MSG_TRANSIENT = re.compile(
    r"Could not contact endpoint|timed out|timeout|connection (reset|refused|aborted)", re.IGNORECASE
)


def _status(exc: BaseException) -> int | None:
    for candidate in (
        getattr(exc, "status_code", None),
        getattr(getattr(exc, "response", None), "status_code", None),
        getattr(exc, "http_status", None),
        getattr(exc, "status", None),
    ):
        if isinstance(candidate, int):
            return candidate
    return None


def _retry_after(exc: BaseException) -> float | None:
    headers = getattr(getattr(exc, "response", None), "headers", None)
    if not headers:
        return None
    try:
        if (ms := headers.get("retry-after-ms")) is not None:
            return max(0.0, float(ms) / 1000)
        if (sec := headers.get("retry-after")) is not None:
            return max(0.0, float(sec))
    except (TypeError, ValueError):  # an HTTP-date; the cooldown default applies
        return None
    return None


_MSG_CONTENT_FILTER = re.compile(r"content[ _]filter|ResponsibleAIPolicyViolation", re.IGNORECASE)
# What langchain-openai raises, without an HTTP status, for a response the model wrote that Azure's
# content filter then withheld (``AzureChatOpenAI._create_chat_result``): a block like any other.
_MSG_OUTPUT_FILTERED = "has not provided the response due to a content filter"
# The other ValueErrors langchain-openai raises on a response, by fixed words: for the log, which
# never shows the message itself (it can quote the prompt).
_VALUE_ERRORS = (
    ("content filter", _MSG_OUTPUT_FILTERED),
    ("error in the response", "'code':"),
    ("unexpected response", "Unexpected response type"),
    ("no choices", "choices"),
)


def _content_filtered(exc: BaseException) -> bool:
    code = getattr(exc, "code", None)
    return code == "content_filter" or bool(_MSG_CONTENT_FILTER.search(str(exc)))


def _value_error_kind(exc: BaseException) -> str | None:
    """Which langchain-openai response error a ValueError is, in fixed words; None when unknown."""
    if not isinstance(exc, ValueError):
        return None
    message = str(exc)
    return next((kind for kind, marker in _VALUE_ERRORS if marker in message), None)


def classify(exc: BaseException) -> Classified:
    """Map a gateway/safechain/openai exception to a failure kind. Inspects, never logs, the message."""
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)) or type(exc).__name__ in {
        "APITimeoutError",
        "ReadTimeout",
    }:
        return Classified(Failure.TIMEOUT, _status(exc))
    status = _status(exc)
    if status == 429:
        return Classified(Failure.RATE_LIMITED, status, _retry_after(exc))
    if status == 401:
        return Classified(Failure.AUTH, status)
    if status == 403:
        return Classified(Failure.BLOCKED, status)
    if status is not None and (status in _TRANSIENT_STATUSES or status >= 500):
        return Classified(Failure.TRANSIENT, status)
    if status == 400 and _content_filtered(exc):
        return Classified(Failure.BLOCKED, status)
    if status is None and isinstance(exc, ValueError) and _MSG_OUTPUT_FILTERED in str(exc):
        return Classified(Failure.BLOCKED)  # the model's answer withheld by the content filter
    if status is not None and 400 <= status < 500:
        return Classified(Failure.REJECTED, status)
    if type(exc).__name__ in _TRANSIENT_TYPES or isinstance(exc, ConnectionError):
        return Classified(Failure.TRANSIENT)
    if isinstance(exc, _BUG_TYPES) or type(exc).__name__ in _BUG_TYPE_NAMES:
        return Classified(Failure.BUG)
    message = str(exc)
    if _MSG_RATE_LIMITED.search(message):
        return Classified(Failure.RATE_LIMITED, None, _retry_after(exc))
    if _MSG_BLOCKED.search(message):
        return Classified(Failure.BLOCKED)
    if _MSG_AUTH.search(message):
        return Classified(Failure.AUTH)
    if _MSG_TRANSIENT.search(message):
        return Classified(Failure.TRANSIENT)
    return Classified(Failure.TRANSIENT)  # unknown runtime error: bounded retries, then the run is retried


class _InvalidOutput(Exception):
    """The response did not parse against ``output_schema``."""


_EXHAUSTED: dict[Failure, type[RetryableModelError]] = {
    Failure.RATE_LIMITED: ModelRateLimitedError,
    Failure.TIMEOUT: ModelTimeoutError,
}
_FATAL: dict[Failure, type[PermanentModelError]] = {Failure.BLOCKED: ModelBlockedError}


class GatewayModelClient:
    """``ModelClient`` over the gateway. Use one instance per process, from one event loop (``ModelLoop``)."""

    # LightRAG deep-copies its fields on every operation (``asdict`` in ``_build_global_config``,
    # lightrag.py:1837). The real client holds the safechain model and its HTTP client, whose
    # thread lock can't be copied (on the Mac: "cannot pickle '_thread.RLock' object" for every
    # document), and a copy would also bring its own rate gate. Copies are this object (LD-33).
    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self

    def __init__(
        self,
        settings: GatewaySettings | None = None,
        *,
        model_factory: ModelFactory = safechain_model,
        gate: RateGate | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.settings = settings or GatewaySettings()
        s = self.settings
        self.gate = gate or RateGate(
            max_concurrency=s.max_concurrency,
            start_concurrency=s.start_concurrency,
            requests_per_minute=s.requests_per_minute,
            cooldown_sec=s.rate_limit_cooldown_sec,
            cooldown_max_sec=s.rate_limit_cooldown_max_sec,
            clock=clock,
            sleep=sleep,
        )
        self._model_factory = model_factory
        self._stream_refused = False  # "auto": the gateway refused streaming once; answer whole from then
        self._model: Any = None
        self._model_lock = asyncio.Lock()
        self._clock = clock
        self._sleep = sleep

    async def complete(self, request: ModelRequest) -> ModelResponse:
        s = self.settings
        deadline = self._clock() + s.call_deadline_sec
        tries = failures = invalid = 0
        while True:
            tries += 1
            try:
                response = await self._attempt(request, deadline, tries)
            except _InvalidOutput as exc:
                invalid += 1
                if invalid >= s.invalid_output_attempts:
                    raise ModelOutputInvalidError(
                        f"{request.program_id}: output did not match its schema in {invalid} responses"
                    ) from exc
                logger.warning("llm: %s returned schema-invalid output; asking again", request.program_id)
                continue
            except ModelError:  # already decided: blocked output, refusal, misconfigured model
                raise
            except Exception as exc:  # noqa: BLE001 - classified: retried or raised as a ModelError
                failures = await self._retry_or_raise(request, exc, tries, failures, deadline)
                continue
            self.gate.succeeded()
            return response

    async def stream(self, request: ModelRequest) -> AsyncIterator[str]:
        """The answer in pieces as the gateway sends them (OQ-06, LDR-0038). It waits in the rate
        gate and retries like ``complete``, but only until the first piece; a failure after that
        raises ``ModelStreamInterruptedError`` (``blocked`` when a content filter cut it). Text only.
        With ``stream`` "off", or "auto" once the gateway refused to stream, the answer comes whole,
        as one piece."""
        if request.output_schema is not None:
            raise ValueError("stream() is for text answers; use complete() for structured output")
        s = self.settings
        if s.stream == "off" or self._stream_refused:
            yield str((await self.complete(request)).output["text"])
            return
        deadline = self._clock() + s.call_deadline_sec
        tries = failures = 0
        while True:
            tries += 1
            sent = 0
            try:
                async for piece in self._stream_attempt(request, deadline, tries):
                    sent += 1
                    yield piece
            except ModelStreamInterruptedError:
                raise
            except ModelError as exc:
                if sent:
                    raise ModelStreamInterruptedError(
                        f"{request.program_id}: stopped after {sent} pieces ({type(exc).__name__})",
                        blocked=isinstance(exc, ModelBlockedError),
                    ) from exc
                raise
            except Exception as exc:
                found = classify(exc)
                if sent:
                    raise ModelStreamInterruptedError(
                        f"{request.program_id}: stopped after {sent} pieces ({_describe(found, exc)})",
                        blocked=found.failure is Failure.BLOCKED,
                    ) from exc
                if s.stream == "auto" and found.failure in (Failure.REJECTED, Failure.BUG):
                    self._stream_refused = True
                    logger.warning(
                        "llm: the gateway refused a streamed call (%s); answering whole from now on (AILN_LLM_STREAM=auto)",
                        _describe(found, exc),
                    )
                    yield str((await self.complete(request)).output["text"])
                    return
                failures = await self._retry_or_raise(request, exc, tries, failures, deadline)
                continue
            self.gate.succeeded()
            return

    async def _retry_or_raise(
        self, request: ModelRequest, exc: Exception, tries: int, failures: int, deadline: float
    ) -> int:
        """After a failed attempt: raise if it isn't retried or time is up, else wait (a 429 waits in
        the gate) and return the failure count."""
        s = self.settings
        found = classify(exc)
        detail = _describe(found, exc)
        if found.failure is Failure.AUTH:
            self._model = None  # next attempt builds a model with a fresh token
        if found.failure not in RETRIED:
            raise _FATAL.get(found.failure, PermanentModelError)(
                f"{request.program_id}: {found.failure.value} ({detail})"
            ) from exc
        if found.failure is Failure.RATE_LIMITED:
            wait = self.gate.rate_limited(found.retry_after_sec)  # every caller waits it out in slot()
        else:
            failures += 1
            cap = min(s.backoff_max_sec, s.backoff_base_sec * 2 ** (failures - 1))
            wait = random.uniform(cap / 2, cap)
        worst = self.gate.resume_by(wait) if found.failure is Failure.RATE_LIMITED else wait
        exhausted = failures >= s.max_attempts or self._clock() + worst >= deadline
        if exhausted:
            raise _EXHAUSTED.get(found.failure, RetryableModelError)(
                f"{request.program_id}: {found.failure.value} after {tries} tries ({detail})",
                retry_after_sec=wait,
            ) from exc
        record_retry("chat", found.failure.value, found.status)
        logger.warning(
            "llm: %s try %d %s (%s); retrying in %.1fs", request.program_id, tries, found.failure.value, detail, wait
        )
        if found.failure is not Failure.RATE_LIMITED:
            await self._sleep(wait)
        return failures

    async def _stream_attempt(self, request: ModelRequest, deadline: float, tries: int) -> AsyncIterator[str]:
        """One streamed attempt, holding a gate slot until the last piece. The first piece must come
        within the attempt timeout; the whole stream within the call deadline."""
        s = self.settings
        queued = self._clock()
        async with self.gate.slot():
            queue_wait = self._clock() - queued
            with (
                span(
                    "llm.call",
                    program=request.program_id,
                    program_version=request.program_version,
                    model=s.model_id,
                    attempt=tries,
                    queue_wait_sec=round(queue_wait, 3),
                    streamed=True,
                ) as call_span,
                record_llm_call(s.model_id, operation=request.program_id),
                model_call("chat", request.program_id) as call,
            ):
                llm = await self._get_model()
                pieces = llm.astream(self._messages(request), **self._kwargs(request))
                usage = {"input_tokens": 0, "output_tokens": 0}
                first, count = True, 0
                try:
                    while True:
                        left = deadline - self._clock()
                        timeout = min(s.attempt_timeout_sec, left) if first else left
                        if timeout <= 0:
                            raise TimeoutError("call deadline reached while streaming")
                        try:
                            chunk = await asyncio.wait_for(anext(pieces), timeout)
                        except StopAsyncIteration:
                            break
                        meta = getattr(chunk, "response_metadata", None) or {}
                        if meta.get("finish_reason") == "content_filter":
                            raise ModelBlockedError(f"{request.program_id}: output blocked by the content filter")
                        for key, value in (getattr(chunk, "usage_metadata", None) or {}).items():
                            if key in usage and isinstance(value, int):
                                usage[key] += value
                        text = _text(chunk)
                        if text:
                            first = False
                            count += 1
                            yield text
                except ModelError as exc:
                    call.outcome = exc.error_code.lower()
                    set_attributes(call_span, outcome=call.outcome, pieces=count)
                    raise
                except Exception as exc:
                    found = classify(exc)
                    call.outcome = found.failure.value
                    set_attributes(call_span, outcome=call.outcome, http_status=found.status, pieces=count)
                    raise
                finally:
                    close = getattr(pieces, "aclose", None)
                    if close is not None:
                        await close()
                call.input_tokens, call.output_tokens = usage["input_tokens"], usage["output_tokens"]
                set_attributes(call_span, outcome="ok", pieces=count, **usage)

    async def _attempt(self, request: ModelRequest, deadline: float, tries: int) -> ModelResponse:
        s = self.settings
        queued = self._clock()
        async with self.gate.slot():
            queue_wait = self._clock() - queued
            timeout = min(s.attempt_timeout_sec, deadline - self._clock())
            if timeout <= 0:
                raise TimeoutError("call deadline reached while waiting for a slot")
            with (
                span(
                    "llm.call",
                    program=request.program_id,
                    program_version=request.program_version,
                    model=s.model_id,
                    attempt=tries,
                    queue_wait_sec=round(queue_wait, 3),
                ) as call_span,
                record_llm_call(s.model_id, operation=request.program_id),
                model_call("chat", request.program_id) as call,
            ):
                try:
                    response = await asyncio.wait_for(self._invoke(request), timeout)
                except _InvalidOutput:
                    call.outcome = "invalid_output"
                    set_attributes(call_span, outcome=call.outcome)
                    raise
                except ModelError as exc:
                    call.outcome = exc.error_code.lower()
                    set_attributes(call_span, outcome=call.outcome)
                    raise
                except Exception as exc:
                    found = classify(exc)
                    call.outcome = found.failure.value
                    set_attributes(call_span, outcome=call.outcome, http_status=found.status)
                    raise
                call.input_tokens, call.output_tokens = response.usage.input_tokens, response.usage.output_tokens
                set_attributes(
                    call_span,
                    outcome="ok",
                    input_tokens=response.usage.input_tokens,
                    output_tokens=response.usage.output_tokens,
                )
                return response

    @staticmethod
    def _messages(request: ModelRequest) -> list[dict[str, Any]]:
        return _messages_for(request)

    @staticmethod
    def _kwargs(request: ModelRequest) -> dict[str, Any]:
        kwargs: dict[str, Any] = {}
        if headers := elf_headers():  # this call's trace context, for gateway-side correlation
            kwargs["extra_headers"] = headers
        return kwargs

    async def _get_model(self) -> Any:
        if self._model is None:
            async with self._model_lock:
                if self._model is None:
                    llm = await self._model_factory(self.settings.model_key, self.settings.model_params())
                    mode = getattr(getattr(llm, "redaction", None), "mode", None)
                    if mode not in (None, "disabled"):
                        raise ModelConfigError(
                            f"model {self.settings.model_key!r} has safechain redaction {mode!r}; set "
                            "`redaction: mode: disabled` for it in CONFIG_PATH (AILN applies its own redaction policy)"
                        )
                    self._model = llm
        return self._model

    async def _invoke(self, request: ModelRequest) -> ModelResponse:
        s = self.settings
        llm = await self._get_model()
        messages, kwargs = self._messages(request), self._kwargs(request)
        if request.output_schema is not None:
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": _schema_name(request),
                    "schema": request.output_schema,
                    "strict": s.strict_schema,
                },
            }
        message = await llm.ainvoke(messages, **kwargs)

        metadata = getattr(message, "response_metadata", None) or {}
        if metadata.get("finish_reason") == "content_filter":
            raise ModelBlockedError(f"{request.program_id}: output blocked by the content filter")
        if (getattr(message, "additional_kwargs", None) or {}).get("refusal"):
            raise ModelBlockedError(f"{request.program_id}: the model refused")
        text = _text(message)
        if request.output_schema is None:
            return ModelResponse(output={"text": text}, usage=_usage(message), model_id=s.model_id)
        try:
            parsed = json.loads(text)
        except ValueError:
            raise _InvalidOutput() from None  # truncated (finish_reason "length") or not JSON
        if not isinstance(parsed, dict):
            raise _InvalidOutput()
        return ModelResponse(output=parsed, usage=_usage(message), model_id=s.model_id)


def _messages_for(request: ModelRequest) -> list[dict[str, Any]]:
    # Untrusted content stays in the data message, never in the instructions.
    messages = [{"role": "system", "content": request.instructions}]
    if request.messages:
        messages += [t.model_dump() for t in request.messages]
    else:
        messages.append({"role": "user", "content": json.dumps(request.inputs, ensure_ascii=False, sort_keys=True)})
    return messages


def _schema_name(request: ModelRequest) -> str:
    title = (request.output_schema or {}).get("title") or request.program_id
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(title))[:64]


def _text(message: Any) -> str:
    content = getattr(message, "content", message)
    if isinstance(content, list):  # content blocks
        return "".join(b if isinstance(b, str) else str(b.get("text", "")) for b in content)
    return str(content)


def _usage(message: Any) -> ModelUsage:
    meta = getattr(message, "usage_metadata", None) or {}
    if meta:
        return ModelUsage(input_tokens=meta.get("input_tokens", 0), output_tokens=meta.get("output_tokens", 0))
    token_usage = (getattr(message, "response_metadata", None) or {}).get("token_usage") or {}
    return ModelUsage(
        input_tokens=token_usage.get("prompt_tokens", 0), output_tokens=token_usage.get("completion_tokens", 0)
    )


def _describe(found: Classified, exc: BaseException) -> str:
    status = f"HTTP {found.status}, " if found.status is not None else ""
    kind = _value_error_kind(exc)
    return f"{status}{type(exc).__name__}" + (f": {kind}" if kind else "")
