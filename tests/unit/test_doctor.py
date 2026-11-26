"""doctor's checks without the enterprise packages or a database (those parts are faked)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from packaging.version import Version

from ailn_graphrag import doctor
from ailn_graphrag.checks import Check, report
from ailn_graphrag.cli import main
from ailn_graphrag.config import load_settings

NO_TOML = Path("/nonexistent/ailn.toml")

GOOD_CONFIG = """
idaas: {url: "https://idaas", scope: ["s"]}
models:
  "3": {deployment_name: chat-dep, redaction: {mode: disabled}}
  "4": {deployment_name: embed-dep, redaction: {mode: disabled}}
redaction: {mode: masking}
elf: {service_name: ailn-graphrag}
"""


def _settings(tmp_path, config: str | None, **env):
    if config is not None:
        path = tmp_path / "config_gpt.yml"
        path.write_text(config)
        env["CONFIG_PATH"] = str(path)
    return load_settings(env=env, toml_path=NO_TOML)


def _by_name(checks):
    return {c.name: c for c in checks}


def test_report_prints_each_check_and_fails_only_on_required_failures():
    lines: list[str] = []
    checks = [Check("a", "PASS"), Check("b", "FAIL", "why", required=False), Check("c", "INFO", "note")]
    assert report(checks, "doctor", lines.append) == 0
    assert lines == ["[PASS] a", "[FAIL] b: why", "[INFO] c: note", "doctor: OK"]
    lines.clear()
    assert report([Check("x", "FAIL"), Check("y", "FAIL")], "doctor", lines.append) == 1
    assert lines[-1] == "doctor: 2 problems"


def test_missing_enterprise_packages_say_how_to_install(monkeypatch):
    real = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None if name == "ee_utils" else real(name))
    checks = _by_name(doctor.check_enterprise_packages())
    assert checks["package ee-utils"].status == "FAIL"
    assert "uv pip install -e '.[enterprise]'" in checks["package ee-utils"].detail


@pytest.mark.parametrize(
    "lightrag, status, detail",
    [
        ("1.5.8", "PASS", "1.5.8"),
        ("1.5.9", "PASS", "1.5.9 (tested on 1.5.8)"),
        ("1.6.0", "FAIL", "needs >=1.5.7,<1.6"),
        ("1.5.6", "FAIL", "needs >=1.5.7,<1.6"),
    ],
)
def test_lightrag_version_is_held_to_ldr_0007(monkeypatch, lightrag, status, detail):
    versions = {"lightrag-hku": Version(lightrag), "fastapi": Version("0.141.1")}
    monkeypatch.setattr(doctor, "_version", versions.get)
    check = _by_name(doctor.check_libraries())["lightrag-hku"]
    assert check.status == status and detail in check.detail


def test_fastapi_above_the_cap_fails(monkeypatch):
    monkeypatch.setattr(doctor, "_version", {"lightrag-hku": Version("1.5.8"), "fastapi": Version("0.163.2")}.get)
    check = _by_name(doctor.check_libraries())["fastapi"]
    assert check.status == "FAIL" and "LDR-0029" in check.detail


def test_a_good_config_file_passes(tmp_path):
    checks = doctor.check_config_file(_settings(tmp_path, GOOD_CONFIG, AILN_TELEMETRY="true"))
    assert [c.status for c in checks] == ["PASS"] * len(checks)
    names = _by_name(checks)
    assert names["config: models.3 (chat)"].detail == "chat-dep"
    assert names["config: models.4 (embedding)"].detail == "embed-dep"
    assert "config: elf" in names and "config: redaction" in names


def test_model_keys_written_as_numbers_are_found(tmp_path):
    config = GOOD_CONFIG.replace('"3":', "3:").replace('"4":', "4:")
    assert all(c.status == "PASS" for c in doctor.check_config_file(_settings(tmp_path, config)))


def test_config_problems_are_named(tmp_path):
    config = """
models:
  "3": {deployment_name: chat-dep, redaction: {mode: masking}}
"""
    checks = _by_name(doctor.check_config_file(_settings(tmp_path, config, AILN_TELEMETRY="true")))
    assert checks["config: idaas"].status == "FAIL"
    assert "safechain redaction is masking" in checks["config: models.3 (chat)"].detail
    assert "AILN_EMBEDDING_MODEL_KEY=4" in checks["config: models.4 (embedding)"].detail
    assert checks["config: redaction"].status == "FAIL"
    assert checks["config: elf"].status == "FAIL"


def test_redaction_and_elf_are_only_required_when_used(tmp_path):
    config = GOOD_CONFIG.replace("redaction: {mode: masking}\n", "").replace("elf: {service_name: ailn-graphrag}\n", "")
    names = _by_name(doctor.check_config_file(_settings(tmp_path, config, AILN_REDACT="never")))
    assert "config: redaction" not in names and "config: elf" not in names
    assert all(c.status == "PASS" for c in names.values())


@pytest.mark.parametrize(
    "config, detail",
    [(None, "not set"), (": : not yaml [", "not valid YAML"), ("- a list\n", "not a YAML mapping")],
)
def test_an_unusable_config_file(tmp_path, config, detail):
    (check,) = doctor.check_config_file(_settings(tmp_path, config))
    assert check.status == "FAIL" and detail in check.detail


def test_a_config_path_that_does_not_exist(tmp_path):
    settings = load_settings(env={"CONFIG_PATH": str(tmp_path / "nope.yml")}, toml_path=NO_TOML)
    (check,) = doctor.check_config_file(settings)
    assert check.status == "FAIL" and "does not exist" in check.detail


async def test_an_unreachable_database_says_how_to_start_it(monkeypatch):
    import asyncpg

    async def refuse(*_a, **_k):
        raise ConnectionRefusedError(111, "refused")

    monkeypatch.setattr(asyncpg, "connect", refuse)
    settings = load_settings(env={"AILN_DATABASE_URL": "postgresql://me:s3cret@localhost:5433/kb"}, toml_path=NO_TOML)
    (check,) = await doctor.check_database(settings)
    assert check.status == "FAIL" and "docker compose up -d" in check.detail
    assert "postgresql://me:***@localhost:5433/kb" in check.detail and "s3cret" not in check.detail


def test_doctor_command_prints_settings_then_checks(capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)

    async def fake(_settings):
        return [Check("database", "FAIL", "down"), Check("python", "PASS")]

    monkeypatch.setattr(doctor, "run_doctor", fake)
    with pytest.raises(SystemExit) as exit_:
        main(["doctor"])
    out = capsys.readouterr().out
    assert exit_.value.code == 1
    assert out.index("AILN_DATABASE_URL") < out.index("[FAIL] database: down")
    assert out.strip().endswith("doctor: 1 problem")
