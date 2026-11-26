from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from ailn_graphrag.llm import (
    ChatTurn,
    FakeModelClient,
    ModelBlockedError,
    ModelError,
    ModelRateLimitedError,
    ModelRequest,
    PermanentModelError,
    RetryableModelError,
    canonical_hash,
)


def _req(text="how do I dispute a charge?", program="chc.decompose"):
    return ModelRequest(
        program_id=program,
        program_version="v1",
        instructions="Split the question into retrieval queries.",
        inputs={"question": text},
    )


def test_input_hash_is_deterministic_and_content_sensitive():
    assert _req().input_hash == _req().input_hash
    assert _req().input_hash != _req("other").input_hash
    assert _req().input_hash != _req(program="other").input_hash


def test_canonical_hash_ignores_key_order_and_keeps_unicode():
    assert canonical_hash({"a": 1, "b": "é"}) == canonical_hash({"b": "é", "a": 1})
    assert canonical_hash({"a": "é"}) != canonical_hash({"a": "e"})


def test_inputs_or_messages_not_both():
    turn = ChatTurn(role="user", content="hi")
    with pytest.raises(ValidationError, match="either inputs or messages"):
        ModelRequest(program_id="p", program_version="v", instructions="i", inputs={"x": 1}, messages=(turn,))
    with pytest.raises(ValidationError, match="end with a user turn"):
        ModelRequest(
            program_id="p",
            program_version="v",
            instructions="i",
            inputs={},
            messages=(turn, ChatTurn(role="assistant", content="hello")),
        )


def test_requests_are_frozen_and_strict():
    with pytest.raises(ValidationError):
        _req().program_id = "x"
    with pytest.raises(ValidationError, match="case_id"):  # cfr's case and task ids are gone (LDR-0027)
        ModelRequest(program_id="p", program_version="v", instructions="i", inputs={}, case_id="c")


async def test_fixture_lookup_and_request_recording():
    fake = FakeModelClient({("chc.decompose", _req().input_hash): {"queries": []}})
    resp = await fake.complete(_req())
    assert resp.output == {"queries": []}
    assert resp.usage.input_tokens > 0
    assert fake.requests == [_req()]


async def test_responder_fallback_and_missing_fixture():
    fake = FakeModelClient(responder=lambda r: {"echo": r.inputs["question"]})
    assert (await fake.complete(_req("x"))).output == {"echo": "x"}
    with pytest.raises(LookupError):
        await FakeModelClient().complete(_req())


@pytest.mark.parametrize(
    "error, code",
    [
        (RetryableModelError, "MODEL_RETRYABLE"),
        (ModelRateLimitedError, "MODEL_RATE_LIMITED"),
        (PermanentModelError, "MODEL_PERMANENT"),
        (ModelBlockedError, "MODEL_BLOCKED"),
    ],
)
async def test_fixture_can_raise_errors(error, code):
    fake = FakeModelClient({("chc.decompose", _req().input_hash): error})
    with pytest.raises(error) as exc_info:
        await fake.complete(_req())
    assert exc_info.value.error_code == code
    assert isinstance(exc_info.value, ModelError)


def test_retryable_errors_carry_a_retry_hint():
    assert RetryableModelError("x", retry_after_sec=7.5).retry_after_sec == 7.5
    assert issubclass(ModelRateLimitedError, RetryableModelError)
    assert not issubclass(ModelBlockedError, RetryableModelError)


async def test_from_file(tmp_path):
    path = tmp_path / "fixtures.json"
    path.write_text(json.dumps([{"program_id": "chc.decompose", "input_hash": _req().input_hash, "output": {"ok": 1}}]))
    assert (await FakeModelClient.from_file(path).complete(_req())).output == {"ok": 1}
