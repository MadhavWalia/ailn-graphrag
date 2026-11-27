"""LightRAG's model function over AILN's gateway client (P2; ported from cfr_v2's lightrag_engine).

LightRAG calls ``llm_model_func(prompt, system_prompt=…, history_messages=…, **kwargs)`` with, at
times, ``response_format={"type": "json_object"}`` (keyword extraction), ``stream=True`` (streamed
answers), ``enable_cot`` and ``max_tokens``. A streamed answer comes in the gateway's pieces when the client
streams (``AILN_LLM_STREAM``, LDR-0038), else as one piece. A gateway block gives an empty answer, so one blocked
chunk costs that chunk's graph rows, not the ingest; during an ingest the prompt is handed to the
current run so the extraction hook can name the chunk (LDR-0031).
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Sequence
from typing import Any

from ailn_graphrag.llm import ChatTurn, ModelBlockedError, ModelClient, ModelRequest, ModelStreamInterruptedError
from ailn_graphrag.telemetry import get_logger, record_stage

from .run import current_run

logger = get_logger(__name__)

PROGRAM_VERSION = "lightrag-1.5"
DEFAULT_INSTRUCTIONS = "Follow the instructions in the message."


class GatewayLlm:
    """One per LightRAG role (``lightrag.extract``, ``lightrag.keyword``, ``lightrag.query``), so
    model-call metrics are labelled by what LightRAG was doing."""

    # LightRAG deep-copies its fields on every operation (``asdict`` in ``_build_global_config``,
    # lightrag.py:1837). The real client holds the safechain model and its HTTP client, whose
    # thread lock can't be copied (on the Mac: "cannot pickle '_thread.RLock' object" for every
    # document), and a copy would also bring its own rate gate. Copies are this object (LD-33).
    def __copy__(self):
        return self

    def __deepcopy__(self, memo):
        return self

    def __init__(self, client: ModelClient, program_id: str = "lightrag") -> None:
        self.client = client
        self.program_id = program_id
        self.calls = 0
        self.blocked = 0

    async def __call__(
        self,
        prompt: str,
        system_prompt: str | None = None,
        history_messages: Sequence[dict] | None = None,
        *,
        stream: bool = False,
        **_ignored: Any,  # response_format json_object, enable_cot, max_tokens: see the module doc
    ) -> str | AsyncIterator[str]:
        if stream:
            if getattr(self.client, "stream", None) is None:  # a client that only answers whole
                return _single(await self._complete(prompt, system_prompt, history_messages))
            return self._stream(prompt, system_prompt, history_messages)
        return await self._complete(prompt, system_prompt, history_messages)

    def _request(self, prompt: str, system_prompt: str | None, history: Sequence[dict] | None) -> ModelRequest:
        turns = [
            ChatTurn(role=m["role"], content=m["content"])
            for m in history or ()
            if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)
        ]
        return ModelRequest(
            program_id=self.program_id,
            program_version=PROGRAM_VERSION,
            instructions=system_prompt or DEFAULT_INSTRUCTIONS,
            inputs={},
            messages=(*turns, ChatTurn(role="user", content=prompt)),
        )

    def _blocked(self, request: ModelRequest) -> None:
        self.blocked += 1
        run = current_run()
        if run is not None:
            # The extraction prompt carries the chunk; the hook matches it (LDR-0031).
            run.chat_blocked("\n".join(t.content for t in request.messages))
        logger.warning("lightrag: %s: the gateway blocked a call (%d so far)", self.program_id, self.blocked)

    async def _stream(
        self, prompt: str, system_prompt: str | None, history: Sequence[dict] | None
    ) -> AsyncIterator[str]:
        """Pieces as the gateway sends them (OQ-06, LDR-0038). Blocked before the first piece: no
        pieces, counted like a whole call. Cut after some: counted if a filter cut it, and raised
        so the caller can say the answer is incomplete."""
        request = self._request(prompt, system_prompt, history)
        self.calls += 1
        started, outcome = time.monotonic(), "failed"
        try:
            async for piece in self.client.stream(request):  # type: ignore[attr-defined]
                yield piece
            outcome = "ok"
        except ModelBlockedError:
            outcome = "blocked"
            self._blocked(request)
        except ModelStreamInterruptedError as exc:
            outcome = "interrupted"
            if exc.blocked:
                self._blocked(request)
            raise
        finally:
            record_stage("model_call", time.monotonic() - started, outcome)

    async def _complete(self, prompt: str, system_prompt: str | None, history: Sequence[dict] | None) -> str:
        request = self._request(prompt, system_prompt, history)
        self.calls += 1
        started, outcome = time.monotonic(), "failed"
        try:
            response = await self.client.complete(request)
            outcome = "ok"
        except ModelBlockedError:
            outcome = "blocked"
            self._blocked(request)
            return ""
        finally:
            record_stage("model_call", time.monotonic() - started, outcome)
        return str(response.output["text"])


async def _single(text: str) -> AsyncIterator[str]:
    yield text
