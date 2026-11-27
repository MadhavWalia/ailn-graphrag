"""Streamed answers through the gateway client and the bridge (OQ-06, LDR-0038)."""

from __future__ import annotations

import asyncio
import dataclasses
from types import SimpleNamespace

import pytest

from ailn_graphrag.bridge import GatewayLlm, run_scope
from ailn_graphrag.llm import (
    FakeModelClient,
    GatewayModelClient,
    GatewaySettings,
    ModelBlockedError,
    ModelRequest,
    ModelStreamInterruptedError,
    PermanentModelError,
)
from ailn_graphrag.llm.settings import VariableError
from tests.unit.llm.test_gateway import FAST, HTTPError


def _chunk(text="", finish=None, usage=None):
    return SimpleNamespace(
        content=text,
        response_metadata={"finish_reason": finish} if finish else {},
        usage_metadata=usage or {},
        additional_kwargs={},
    )


class StreamModel:
    """Shaped like safechain's chat model: ``astream`` yields chunks, ``ainvoke`` answers whole.
    Each ``astream`` call takes the next plan: a list of chunks and exceptions (raised in place),
    or an exception raised before any chunk."""

    def __init__(self, *plans, whole="whole answer"):
        self.plans = list(plans)
        self.whole = whole
        self.streams = self.invokes = 0
        self.inflight = self.peak = 0
        self.redaction = SimpleNamespace(mode="disabled")

    async def ainvoke(self, messages, **kwargs):
        self.invokes += 1
        return SimpleNamespace(
            content=self.whole,
            usage_metadata={"input_tokens": 5, "output_tokens": 2},
            response_metadata={},
            additional_kwargs={},
        )

    def astream(self, messages, **kwargs):
        self.streams += 1
        plan = self.plans.pop(0) if len(self.plans) > 1 else self.plans[0]
        return self._run(plan)

    async def _run(self, plan):
        self.inflight += 1
        self.peak = max(self.peak, self.inflight)
        try:
            if isinstance(plan, BaseException):
                raise plan
            for item in plan:
                await asyncio.sleep(0)
                if isinstance(item, BaseException):
                    raise item
                if isinstance(item, float):
                    await asyncio.sleep(item)
                    continue
                yield item
        finally:
            self.inflight -= 1


def _client(model, **changes):
    async def factory(key, params):
        return model

    return GatewayModelClient(dataclasses.replace(FAST, **changes), model_factory=factory)


def _req(**kw):
    return ModelRequest(program_id="t.answer", program_version="1", instructions="Answer.", inputs={"q": "x"}, **kw)


async def _collect(it):
    return [p async for p in it]


async def test_pieces_arrive_in_order_and_usage_is_summed():
    model = StreamModel([_chunk("The "), _chunk("answer"), _chunk("", usage={"input_tokens": 9, "output_tokens": 3})])
    assert await _collect(_client(model).stream(_req())) == ["The ", "answer"]
    assert (model.streams, model.invokes) == (1, 0)


async def test_a_failure_before_the_first_piece_is_retried():
    model = StreamModel(HTTPError(503), [_chunk("ok")])
    assert await _collect(_client(model).stream(_req())) == ["ok"]
    assert model.streams == 2


async def test_a_failure_after_a_piece_is_not_retried_and_says_so():
    model = StreamModel([_chunk("half "), HTTPError(503)])
    pieces = []
    with pytest.raises(ModelStreamInterruptedError) as err:
        async for p in _client(model).stream(_req()):
            pieces.append(p)
    assert pieces == ["half "] and model.streams == 1 and not err.value.blocked
    assert err.value.error_code == "MODEL_STREAM_INTERRUPTED"


async def test_a_content_filter_before_or_after_the_first_piece():
    with pytest.raises(ModelBlockedError):
        await _collect(_client(StreamModel([_chunk("", finish="content_filter")])).stream(_req()))
    with pytest.raises(ModelStreamInterruptedError) as err:
        await _collect(_client(StreamModel([_chunk("some "), _chunk("", finish="content_filter")])).stream(_req()))
    assert err.value.blocked


async def test_auto_falls_back_to_whole_answers_once_the_gateway_refuses():
    model = StreamModel(HTTPError(400))
    client = _client(model)
    assert await _collect(client.stream(_req())) == ["whole answer"]
    assert await _collect(client.stream(_req())) == ["whole answer"]
    assert (model.streams, model.invokes) == (1, 2)  # refused once, then not asked again


async def test_on_never_falls_back_and_off_never_streams():
    with pytest.raises(PermanentModelError):
        await _collect(_client(StreamModel(HTTPError(400)), stream="on").stream(_req()))
    model = StreamModel([_chunk("x")])
    assert await _collect(_client(model, stream="off").stream(_req())) == ["whole answer"]
    assert model.streams == 0


async def test_the_first_piece_must_come_within_the_attempt_timeout():
    model = StreamModel([0.5, _chunk("late")], [_chunk("on time")])
    client = _client(model, attempt_timeout_sec=0.05, backoff_base_sec=0.01, backoff_max_sec=0.01)
    assert await _collect(client.stream(_req())) == ["on time"]
    assert model.streams == 2


async def test_a_stream_holds_its_gate_slot_to_the_end():
    model = StreamModel([_chunk("a"), 0.05, _chunk("b")])
    client = _client(model, start_concurrency=1, max_concurrency=1)
    results = await asyncio.gather(*(_collect(client.stream(_req())) for _ in range(3)))
    assert results == [["a", "b"]] * 3 and model.peak == 1


async def test_structured_requests_and_bad_settings_are_refused():
    with pytest.raises(ValueError, match="text answers"):
        await _collect(_client(StreamModel([_chunk("x")])).stream(_req(output_schema={"type": "object"})))
    with pytest.raises(VariableError, match="AILN_LLM_STREAM"):
        GatewaySettings.from_env({"AILN_LLM_STREAM": "sometimes"})
    assert GatewaySettings.from_env({"AILN_LLM_STREAM": "off"}).stream == "off"


# --- the bridge -------------------------------------------------------------------------------------


async def test_lightrag_gets_the_gateways_pieces():
    llm = GatewayLlm(FakeModelClient(responder=lambda r: {"text": "An answer in pieces."}), "lightrag.query")
    pieces = await _collect(await llm("q?", stream=True))
    assert pieces == ["An ", "answer ", "in ", "pieces."]
    assert await llm("q?") == "An answer in pieces."  # not streamed: whole


async def test_a_stream_blocked_before_its_first_piece_is_an_empty_answer_counted_on_the_scope():
    def blocked(request):
        raise ModelBlockedError("filter")

    llm = GatewayLlm(FakeModelClient(responder=blocked), "lightrag.query")
    with run_scope("query_x") as scope:
        assert await _collect(await llm("q?", stream=True)) == []
        assert len(scope.finish()) == 1 and llm.blocked == 1


async def test_a_stream_cut_by_a_filter_is_counted_and_raised():
    async def factory(key, params):
        return StreamModel([_chunk("some "), _chunk("", finish="content_filter")])

    llm = GatewayLlm(GatewayModelClient(FAST, model_factory=factory), "lightrag.query")
    with run_scope("query_y") as scope:
        pieces = []
        with pytest.raises(ModelStreamInterruptedError):
            async for p in await llm("q?", stream=True):
                pieces.append(p)
        assert pieces == ["some "] and len(scope.finish()) == 1


async def test_gateway_check_reports_what_the_gateway_does_with_streams():
    from ailn_graphrag.llm import smoke

    async def factory_for(model):
        async def factory(key, params):
            return model

        return factory

    streams = await smoke._check_streaming(FAST, await factory_for(StreamModel([_chunk("a "), _chunk("b")])))
    assert streams.status == "INFO" and "2 pieces" in streams.detail and "auto streams" in streams.detail
    buffered = await smoke._check_streaming(FAST, await factory_for(StreamModel([_chunk("all at once")])))
    assert "buffers" in buffered.detail
    refused = await smoke._check_streaming(FAST, await factory_for(StreamModel(HTTPError(400))))
    assert "AILN_LLM_STREAM=off" in refused.detail
