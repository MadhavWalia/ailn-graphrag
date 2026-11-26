"""gateway-check's checks, against fake safechain models (no network). Ported from cfr_v2."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from ailn_graphrag.checks import Check
from ailn_graphrag.cli import main
from ailn_graphrag.llm import GatewaySettings, smoke
from ailn_graphrag.llm.embeddings import EmbeddingSettings
from ailn_graphrag.llm.smoke import prerequisites, run_checks, run_embedding_check, run_embedding_load


class FakeChat:
    def __init__(self, strict_ok: bool) -> None:
        self.redaction = SimpleNamespace(mode="disabled")
        self.strict_ok = strict_ok

    async def ainvoke(self, messages, **kwargs):
        fmt = kwargs.get("response_format")
        if fmt and fmt["json_schema"]["strict"] and not self.strict_ok:
            raise type("BadRequestError", (Exception,), {"status_code": 400})("strict not supported")
        content = json.dumps({"colour": "blue", "legs": 4}) if fmt else "Blue; four."
        return SimpleNamespace(
            content=content,
            usage_metadata={"input_tokens": 40, "output_tokens": 8},
            response_metadata={"finish_reason": "stop"},
            additional_kwargs={},
        )


async def _run(strict_ok: bool):
    async def factory(key, params):
        return FakeChat(strict_ok)

    return await run_checks(GatewaySettings(), model_factory=factory, check_headers=False, echo=lambda _: None)


async def test_all_required_checks_pass_against_a_working_model():
    checks = await _run(strict_ok=True)
    assert [c.status for c in checks if c.required] == ["PASS", "PASS", "PASS"]
    assert next(c for c in checks if c.name == "strict json_schema").detail.startswith("supported")


async def test_unsupported_strict_schema_is_informational_only():
    checks = await _run(strict_ok=False)
    strict = next(c for c in checks if c.name == "strict json_schema")
    assert strict.status == "INFO" and not strict.required and "not supported" in strict.detail
    assert all(c.status == "PASS" for c in checks if c.required)


async def test_a_model_with_safechain_redaction_on_fails_the_first_check():
    async def factory(key, params):
        model = FakeChat(True)
        model.redaction = SimpleNamespace(mode="masking")
        return model

    checks = await run_checks(GatewaySettings(), model_factory=factory, check_headers=False, echo=lambda _: None)
    assert [c.status for c in checks] == ["FAIL"] and "ModelConfigError" in checks[0].detail


class EmbedModel:
    def __init__(self, dims=3):
        self.redaction = SimpleNamespace(mode="disabled")
        self.dims = dims

    def embed_documents(self, batch):
        return [[1.0] * self.dims for _ in batch]


async def test_embedding_check_reports_vectors_and_catches_the_wrong_size():
    async def right(key, params):
        return EmbedModel(dims=3)

    async def wrong(key, params):
        return EmbedModel(dims=5)

    ok = await run_embedding_check(EmbeddingSettings(dimensions=3), right)
    assert ok.status == "PASS" and "2 vectors of 3" in ok.detail
    bad = await run_embedding_check(EmbeddingSettings(dimensions=3, max_attempts=1), wrong)
    assert bad.status == "FAIL" and "ModelOutputInvalidError" in bad.detail


def test_prerequisites_say_what_is_missing(tmp_path, monkeypatch):
    import importlib.util

    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None if name == "safechain" else real(name))
    names = {c.name: c.detail for c in prerequisites(None)}
    assert "uv pip install -e '.[enterprise]'" in names["safechain"] and "not set" in names["CONFIG_PATH"]
    assert "does not exist" in {c.name: c.detail for c in prerequisites(tmp_path / "nope.yml")}["CONFIG_PATH"]

    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    config = tmp_path / "config_gpt.yml"
    config.write_text("models: {}\n")
    assert prerequisites(config) == []


class LoadModel:
    """Stands in for the real embedding model, with a stall on chosen attempts."""

    def __init__(self, *, max_retries=0, request_timeout=120.0, fail_on=()):
        self.max_retries, self.request_timeout = max_retries, request_timeout
        self.redaction = SimpleNamespace(mode="disabled")
        self.fail_on, self.calls = set(fail_on), 0

    def embed_documents(self, batch):
        self.calls += 1
        if self.calls in self.fail_on:
            raise TimeoutError("stalled")
        return [[1.0] * 3 for _ in batch]


async def _load(model, **settings):
    async def factory(key, params):
        return model

    config = EmbeddingSettings(dimensions=3, batch_size=64, backoff_base_sec=0.0, backoff_max_sec=0.0, **settings)
    return {c.name: c for c in await run_embedding_load(config, factory, rounds=2, texts_per_call=4)}


async def test_the_load_check_reports_latency_retries_and_a_timeout():
    checks = await _load(LoadModel(fail_on={6}))
    burst = checks["embedding burst: 2 x 5 at once"]
    assert checks["embedding settings"].status == "PASS"
    assert checks["embedding batch: 64 long"].status == "PASS"
    assert burst.status == "PASS" and "1 attempts lost, 1 retries" in burst.detail
    assert "AILN_EMBEDDING_ATTEMPT_TIMEOUT_SEC=30" in checks["suggested attempt timeout"].detail


async def test_the_load_check_fails_when_the_model_ignored_our_settings():
    assert (await _load(LoadModel(max_retries=2)))["embedding settings"].status == "FAIL"


# --- the command -----------------------------------------------------------------------------


def _cli(argv, capsys):
    with pytest.raises(SystemExit) as exit_:
        main(argv)
    return exit_.value.code, capsys.readouterr().out


def test_gateway_check_stops_at_missing_prerequisites(capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(smoke, "prerequisites", lambda _path: [Check("safechain", "FAIL", "not installed")])
    called = []
    monkeypatch.setattr(smoke, "run_checks", lambda *a, **k: called.append(1))
    code, out = _cli(["gateway-check"], capsys)
    assert code == 1 and "[FAIL] safechain: not installed" in out and not called


def test_gateway_check_runs_chat_and_embedding_checks_and_exports_config_path(capsys, monkeypatch, tmp_path):
    import os

    config = tmp_path / "config_gpt.yml"
    config.write_text("models: {}\n")
    (tmp_path / "ailn.toml").write_text(f'CONFIG_PATH = "{config}"\n')  # not in the environment
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CONFIG_PATH", raising=False)
    monkeypatch.setattr(smoke, "prerequisites", lambda _path: [])
    seen = {}

    async def chat(settings, **_):
        seen["config_path"] = os.environ.get("CONFIG_PATH")
        return [Check("plain-text call", "PASS")]

    async def embed(settings, *_):
        return Check("embeddings", "PASS", f"{settings.dimensions}")

    monkeypatch.setattr(smoke, "run_checks", chat)
    monkeypatch.setattr(smoke, "run_embedding_check", embed)
    code, out = _cli(["gateway-check"], capsys)
    assert code == 0 and "[PASS] plain-text call" in out and "[PASS] embeddings: 3072" in out
    assert out.strip().endswith("gateway-check: OK")
    assert seen["config_path"] == str(config)  # exported for safechain


def test_the_load_flag_runs_the_load_check(capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(smoke, "prerequisites", lambda _path: [])

    async def load(settings):
        return [Check("load", "PASS")]

    monkeypatch.setattr(smoke, "run_embedding_load", load)
    code, out = _cli(["gateway-check", "--embeddings-load"], capsys)
    assert code == 0 and "[PASS] load" in out
