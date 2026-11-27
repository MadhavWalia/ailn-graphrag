"""``ailn-graphrag gateway-check``: a few real model calls with synthetic text (P2).

Ported from cfr_v2's ``llm/smoke.py`` (cfr LDR-0013), made async (AILN has no thread-hosted model
loop) and generalised (LDR-0027). Run on the enterprise Mac with safechain and the ee-config file
(``CONFIG_PATH``). Checks:

1. the chat model for ``AILN_LLM_MODEL_KEY`` builds from ``CONFIG_PATH`` with safechain redaction
   disabled and accepts our params (``max_retries=0``, ``request_timeout``, temperature, max tokens);
2. a plain-text call succeeds and reports token usage;
3. structured output: ``response_format`` (json_schema) reaches the gateway and returns JSON;
4. the same with ``strict`` json_schema (informational: tells you if ``AILN_LLM_STRICT_SCHEMA`` works);
5. per-call trace headers (``extra_headers``) reach the HTTP request (needs ee-logging telemetry);
6. the embedding model for ``AILN_EMBEDDING_MODEL_KEY`` builds and returns vectors of the expected size.

``--embeddings-load`` instead measures the embedding model at an ingest's load (about two minutes):
whether it took our retry and timeout settings, batches of real sizes, bursts at the real
concurrency, latencies, retries and a suggested attempt timeout. Nothing sent is real content.
"""

from __future__ import annotations

import asyncio
import dataclasses
import math
import statistics
import time
from collections.abc import Callable

from ailn_graphrag.checks import Check
from ailn_graphrag.telemetry import elf_headers, span

from .client import ModelError, ModelRequest
from .embeddings import EmbeddingSettings, GatewayEmbeddingClient, safechain_embeddings
from .gateway import GatewayModelClient, ModelFactory, safechain_model
from .settings import GatewaySettings

SCHEMA = {
    "title": "SmokeAnswer",
    "type": "object",
    "properties": {"colour": {"type": "string"}, "legs": {"type": "integer"}},
    "required": ["colour", "legs"],
    "additionalProperties": False,
}


def prerequisites(config_path) -> list[Check]:
    """What must hold before any call can work; empty when ready. Failures say what to do."""
    import importlib.util

    problems = []
    if importlib.util.find_spec("safechain") is None:
        problems.append(Check("safechain", "FAIL", "not installed: uv pip install -e '.[enterprise]' (LDR-0024)"))
    if config_path is None:
        problems.append(Check("CONFIG_PATH", "FAIL", "not set: point it at your ee-config file"))
    elif not config_path.is_file():
        problems.append(Check("CONFIG_PATH", "FAIL", f"{config_path} does not exist"))
    return problems


def _request(program: str, schema: dict | None) -> ModelRequest:
    return ModelRequest(
        program_id=f"smoke.{program}",
        program_version="1",
        instructions=(
            "Answer the question in the input. Reply with the sky's colour on a clear day and how many legs a cat has."
        ),
        inputs={"question": "synthetic gateway check, no real content"},
        output_schema=schema,
    )


async def run_checks(
    settings: GatewaySettings,
    *,
    model_factory: ModelFactory = safechain_model,
    check_headers: bool = True,
    echo: Callable[[str], None] = print,
) -> list[Check]:
    """Chat checks 1–5."""
    checks: list[Check] = []

    async def call(client: GatewayModelClient, program: str, schema: dict | None):
        started = time.monotonic()
        response = await client.complete(_request(program, schema))
        return response, time.monotonic() - started

    client = GatewayModelClient(settings, model_factory=model_factory)
    echo(f"chat model key {settings.model_key!r} ({settings.model_id}), params {settings.model_params()}")

    # 1 + 2: build and plain text
    try:
        response, took = await call(client, "text", None)
        checks.append(Check("chat model builds; safechain redaction disabled", "PASS"))
        usage = response.usage
        ok = usage.input_tokens > 0 and usage.output_tokens > 0
        checks.append(
            Check(
                "plain-text call",
                "PASS" if ok else "FAIL",
                f"{took:.1f}s, {usage.input_tokens} in / {usage.output_tokens} out tokens"
                + ("" if ok else " (usage missing)"),
            )
        )
    except ModelError as exc:
        checks.append(Check("chat model builds; plain-text call", "FAIL", f"{type(exc).__name__}: {exc}"))
        return checks

    # 3: structured output
    try:
        response, took = await call(client, "json", SCHEMA)
        ok = isinstance(response.output.get("colour"), str) and isinstance(response.output.get("legs"), int)
        checks.append(
            Check("structured output (json_schema)", "PASS" if ok else "FAIL", f"{took:.1f}s, got {response.output}")
        )
    except ModelError as exc:
        checks.append(Check("structured output (json_schema)", "FAIL", f"{type(exc).__name__}: {exc}"))

    # 4: strict schema (informational)
    strict = GatewayModelClient(dataclasses.replace(settings, strict_schema=True), model_factory=model_factory)
    try:
        _, took = await call(strict, "json_strict", SCHEMA)
        checks.append(
            Check(
                "strict json_schema", "INFO", f"supported ({took:.1f}s); AILN_LLM_STRICT_SCHEMA=true is usable", False
            )
        )
    except ModelError as exc:
        checks.append(Check("strict json_schema", "INFO", f"not supported ({type(exc).__name__}); keep it off", False))

    # 5: trace headers on the wire
    if check_headers:
        checks.append(await _check_trace_headers(client))

    # 6: streaming (OQ-06, LDR-0038): does the gateway send pieces, and how soon?
    checks.append(await _check_streaming(settings, model_factory))
    return checks


async def _check_streaming(settings: GatewaySettings, model_factory: ModelFactory) -> Check:
    """Stream one plain-text answer with streaming forced on, timing the first piece. INFO only:
    the result says which AILN_LLM_STREAM to use."""
    client = GatewayModelClient(dataclasses.replace(settings, stream="on"), model_factory=model_factory)
    started, first, pieces = time.monotonic(), None, 0
    try:
        async for _ in client.stream(_request("stream", None)):
            pieces += 1
            first = first if first is not None else time.monotonic() - started
    except ModelError as exc:
        return Check("streaming", "INFO", f"not supported ({type(exc).__name__}); set AILN_LLM_STREAM=off", False)
    total = time.monotonic() - started
    if pieces > 1:
        return Check(
            "streaming",
            "INFO",
            f"{pieces} pieces, first after {first:.1f}s of {total:.1f}s; AILN_LLM_STREAM=auto streams answers",
            False,
        )
    return Check(
        "streaming",
        "INFO",
        f"one piece after {total:.1f}s: the gateway buffers streamed answers; AILN_LLM_STREAM=off saves nothing, auto is fine",
        False,
    )


async def _check_trace_headers(client: GatewayModelClient) -> Check:
    name = "trace headers on the request"
    try:
        from ailn_graphrag.telemetry.http import get_instrumented_httpx2_async_client

        http = get_instrumented_httpx2_async_client()
    except ImportError as exc:  # openai/httpx stack missing: nothing to inspect
        return Check(name, "SKIP", f"no instrumented HTTP client ({type(exc).__name__})", False)

    sent: list[set[str]] = []

    async def record(request) -> None:
        sent.append({k.lower() for k in request.headers})  # names only

    hooks = http.event_hooks
    hooks["request"] = [*hooks.get("request", []), record]
    http.event_hooks = hooks
    try:
        with span("smoke.trace_headers"):
            expected = {k.lower() for k in elf_headers()}
            if not expected:
                return Check(name, "SKIP", "telemetry has no trace headers (ee-logging not active)", False)
            await client.complete(_request("headers", None))
    except ModelError as exc:
        return Check(name, "FAIL", f"{type(exc).__name__}: {exc}")
    finally:
        hooks["request"] = [h for h in hooks["request"] if h is not record]
        http.event_hooks = hooks
    if not sent:
        return Check(name, "FAIL", "request did not go through the instrumented client")
    missing = expected - sent[-1]
    return Check(
        name, "FAIL" if missing else "PASS", f"missing {sorted(missing)}" if missing else ", ".join(sorted(expected))
    )


async def run_embedding_check(settings: EmbeddingSettings, factory=safechain_embeddings) -> Check:
    """Check 6: the embedding model builds and returns vectors of ``settings.dimensions``."""
    client = GatewayEmbeddingClient(settings, model_factory=factory)
    start = time.monotonic()
    try:
        vectors = await client.embed(["a red bicycle", "a blue boat"], purpose="smoke.embed")
    except ModelError as exc:
        return Check("embeddings", "FAIL", f"{type(exc).__name__}: {exc}")
    return Check(
        "embeddings",
        "PASS",
        f"model key {settings.model_key!r} ({settings.model_id}): {len(vectors)} vectors of {len(vectors[0])} "
        f"({time.monotonic() - start:.1f}s)",
    )


class TimedEmbeddings:
    """The real model, timing every attempt: the client's retries are otherwise out of sight."""

    def __init__(self, model, attempts: list[tuple[float, bool]]) -> None:
        self.model = model
        self.attempts = attempts  # shared: a 401 rebuilds the model

    def __getattr__(self, name: str):
        return getattr(self.model, name)

    def embed_documents(self, batch: list[str]) -> list[list[float]]:
        start = time.monotonic()
        try:
            vectors = self.model.embed_documents(batch)
        except Exception:
            self.attempts.append((time.monotonic() - start, False))
            raise
        self.attempts.append((time.monotonic() - start, True))
        return vectors


def _texts(count: int, chars: int, salt: str) -> list[str]:
    """Synthetic, and different on every call so nothing can be answered from a cache."""
    return [
        (f"{salt} item {i}: the red bicycle crossed the blue bridge. " * (chars // 40 + 1))[:chars]
        for i in range(count)
    ]


def _percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


async def run_embedding_load(
    settings: EmbeddingSettings, factory=safechain_embeddings, *, rounds: int = 6, texts_per_call: int = 30
) -> list[Check]:
    timed: list[TimedEmbeddings] = []
    attempts: list[tuple[float, bool]] = []

    async def wrapped(key: str, params: dict) -> TimedEmbeddings:
        timed.append(TimedEmbeddings(await factory(key, params), attempts))
        return timed[-1]

    client = GatewayEmbeddingClient(settings, model_factory=wrapped)

    async def call(texts: list[str]) -> float:
        start = time.monotonic()
        await client.embed(texts, purpose="smoke.embed.load")
        return time.monotonic() - start

    checks = []
    try:
        await call(_texts(1, 20, "warm"))
    except ModelError as exc:
        return [Check("embedding load", "FAIL", f"{type(exc).__name__}: {exc}")]
    model = timed[-1]
    retries, timeout = getattr(model, "max_retries", None), getattr(model, "request_timeout", None)
    applied = retries == 0 and timeout == settings.attempt_timeout_sec
    checks.append(
        Check("embedding settings", "PASS" if applied else "FAIL", f"max_retries={retries}, request_timeout={timeout}")
    )

    for name, count, chars in (
        ("8 short", 8, 300),
        (f"{settings.batch_size} short", settings.batch_size, 300),
        (f"{settings.batch_size} long", settings.batch_size, 6000),
    ):
        try:
            seconds = await call(_texts(count, chars, name))
            checks.append(Check(f"embedding batch: {name}", "PASS", f"{seconds:.1f}s"))
        except ModelError as exc:
            checks.append(Check(f"embedding batch: {name}", "FAIL", type(exc).__name__))

    attempts.clear()
    size, failures, latencies = settings.max_concurrency, 0, []
    for number in range(rounds):
        burst = [call(_texts(texts_per_call, 300, f"burst {number} {i}")) for i in range(size)]
        for result in await asyncio.gather(*burst, return_exceptions=True):
            if isinstance(result, ModelError):
                failures += 1
            elif isinstance(result, BaseException):
                raise result
            else:
                latencies.append(result)
    extra, lost = len(attempts) - rounds * size, sum(not ok for _, ok in attempts)
    name = f"embedding burst: {rounds} x {size} at once"
    if not latencies:
        return [*checks, Check(name, "FAIL", f"all {failures} calls failed")]
    p95 = _percentile(latencies, 0.95)
    detail = (
        f"median {statistics.median(latencies):.1f}s, p95 {p95:.1f}s, slowest {max(latencies):.1f}s; "
        f"{failures} failed, {lost} attempts lost, {extra} retries"
    )
    checks.append(Check(name, "FAIL" if failures else "PASS", detail))
    good = [seconds for seconds, ok in attempts if ok]
    if good:
        suggested = max(30, math.ceil(3 * _percentile(good, 0.95) / 5) * 5)
        hint = f"AILN_EMBEDDING_ATTEMPT_TIMEOUT_SEC={suggested} (3 x p95 of good attempts, at least 30)"
        checks.append(Check("suggested attempt timeout", "INFO", hint, required=False))
    return checks
