"""LightRAG's model function over AILN's gateway client (P2; ported from cfr_v2's lightrag_engine).

LightRAG calls ``llm_model_func(prompt, system_prompt=…, history_messages=…, **kwargs)`` with, at
times, ``response_format={"type": "json_object"}`` (keyword extraction), ``stream=True`` (streamed
answers), ``enable_cot`` and ``max_tokens``. A gateway block gives an empty answer, so one blocked
chunk costs that chunk's graph rows, not the ingest; during an ingest the prompt is handed to the
current run so the extraction hook can name the chunk (LDR-0031).
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Sequence
from typing import Any

from ailn_graphrag.llm import ChatTurn, ModelBlockedError, ModelClient, ModelRequest
from ailn_graphrag.telemetry import get_logger, record_stage

from .run import current_run

logger = get_logger(__name__)

PROGRAM_VERSION = "lightrag-1.5"
DEFAULT_INSTRUCTIONS = "Follow the instructions in the message."


class GatewayLlm:
    """One per LightRAG role (``lightrag.extract``, ``lightrag.keyword``, ``lightrag.query``), so
    model-call metrics are labelled by what LightRAG was doing."""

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
        text = await self._complete(prompt, system_prompt, history_messages)
        if stream:  # the gateway client answers whole; hand LightRAG an iterator of one piece
            return _single(text)
        return text

    async def _complete(self, prompt: str, system_prompt: str | None, history: Sequence[dict] | None) -> str:
        turns = [
            ChatTurn(role=m["role"], content=m["content"])
            for m in history or ()
            if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str)
        ]
        request = ModelRequest(
            program_id=self.program_id,
            program_version=PROGRAM_VERSION,
            instructions=system_prompt or DEFAULT_INSTRUCTIONS,
            inputs={},
            messages=(*turns, ChatTurn(role="user", content=prompt)),
        )
        self.calls += 1
        started, outcome = time.monotonic(), "failed"
        try:
            response = await self.client.complete(request)
            outcome = "ok"
        except ModelBlockedError:
            outcome = "blocked"
            self.blocked += 1
            run = current_run()
            if run is not None:
                # The extraction prompt carries the chunk; the hook matches it (LDR-0031).
                run.chat_blocked("\n".join([*(t.content for t in turns), prompt]))
            logger.warning(
                "lightrag: %s: the gateway blocked a call (%d so far); empty answer", self.program_id, self.blocked
            )
            return ""
        finally:
            record_stage("model_call", time.monotonic() - started, outcome)
        return str(response.output["text"])


async def _single(text: str) -> AsyncIterator[str]:
    yield text
