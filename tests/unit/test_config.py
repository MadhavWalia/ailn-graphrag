from __future__ import annotations

from pathlib import Path

import pytest

from ailn_graphrag.config import HOST, SettingsError, lightrag_environment, load_settings, mask_url

NO_TOML = Path("/nonexistent/ailn.toml")


def test_defaults():
    s = load_settings(env={}, toml_path=NO_TOML)
    assert s.home == Path("~/.ailn-graphrag").expanduser()
    assert s.default_store == "default"
    assert s.database_url == "postgresql://ailn:ailn@localhost:5433/ailn_graphrag"
    assert s.port == 9621
    assert s.config_path is None
    assert s.telemetry is False and s.truststore is False
    assert s.otlp_endpoint is None
    assert s.redact == "on-block"
    assert s.host == HOST == "127.0.0.1"
    assert set(s.sources.values()) == {"default"}


def test_environment_beats_toml_beats_defaults(tmp_path):
    toml = tmp_path / "ailn.toml"
    toml.write_text('AILN_PORT = 9700\nAILN_DEFAULT_STORE = "chc"\nAILN_TELEMETRY = true\n')
    s = load_settings(env={"AILN_PORT": "9800", "AILN_REDACT": "always"}, toml_path=toml)
    assert s.port == 9800 and s.sources["port"] == "environment"
    assert s.default_store == "chc" and s.sources["default_store"] == "ailn.toml"
    assert s.telemetry is True and s.sources["telemetry"] == "ailn.toml"
    assert s.redact == "always" and s.sources["redact"] == "environment"
    assert s.sources["database_url"] == "default"


def test_blank_environment_value_falls_through(tmp_path):
    toml = tmp_path / "ailn.toml"
    toml.write_text("AILN_PORT = 9700\n")
    assert load_settings(env={"AILN_PORT": "  "}, toml_path=toml).port == 9700


def test_every_problem_is_reported_at_once(tmp_path):
    toml = tmp_path / "ailn.toml"
    toml.write_text('AILN_PORTT = 1\nAILN_REDACT = "sometimes"\n')
    with pytest.raises(SettingsError) as err:
        load_settings(
            env={"AILN_PORT": "80", "AILN_DEFAULT_STORE": "Bad_Name", "AILN_DATABASE_URL": "mysql://x/y"},
            toml_path=toml,
        )
    problems = "\n".join(err.value.problems)
    assert "unknown setting 'AILN_PORTT'" in problems
    assert "AILN_PORT (environment): port must be between 1024 and 65535" in problems
    assert "AILN_DEFAULT_STORE (environment)" in problems
    assert "AILN_DATABASE_URL (environment): expected postgresql://" in problems
    assert "AILN_REDACT (ailn.toml): expected one of never, always, on-block" in problems
    assert len(err.value.problems) == 5


def test_invalid_toml(tmp_path):
    toml = tmp_path / "ailn.toml"
    toml.write_text("AILN_PORT = \n")
    with pytest.raises(SettingsError, match="not valid TOML"):
        load_settings(env={}, toml_path=toml)


@pytest.mark.parametrize("value, expected", [("1", True), ("yes", True), ("OFF", False), ("0", False)])
def test_booleans(value, expected):
    assert load_settings(env={"AILN_TRUSTSTORE": value}, toml_path=NO_TOML).truststore is expected


def test_bad_boolean():
    with pytest.raises(SettingsError, match="expected true or false"):
        load_settings(env={"AILN_TELEMETRY": "maybe"}, toml_path=NO_TOML)


@pytest.mark.parametrize("name", ["chc", "procedures-2026", "a", "a" * 63])
def test_valid_store_names(name):
    assert load_settings(env={"AILN_DEFAULT_STORE": name}, toml_path=NO_TOML).default_store == name


@pytest.mark.parametrize("name", ["-chc", "chc-", "CHC", "c_h", "a" * 64, "c h"])
def test_invalid_store_names(name):
    with pytest.raises(SettingsError, match="AILN_DEFAULT_STORE"):
        load_settings(env={"AILN_DEFAULT_STORE": name}, toml_path=NO_TOML)


def test_lightrag_environment():
    s = load_settings(env={"AILN_DATABASE_URL": "postgresql://u%40x:p%2Fw@db.local:6000/kb"}, toml_path=NO_TOML)
    assert lightrag_environment(s) == {
        "POSTGRES_HOST": "db.local",
        "POSTGRES_PORT": "6000",
        "POSTGRES_USER": "u@x",
        "POSTGRES_PASSWORD": "p/w",
        "POSTGRES_DATABASE": "kb",
        "POSTGRES_VECTOR_INDEX_TYPE": "HNSW_HALFVEC",
    }


def test_secrets_are_masked_in_display():
    s = load_settings(env={}, toml_path=NO_TOML)
    rows = {name: value for name, value, _ in s.display()}
    assert rows["AILN_DATABASE_URL"] == "postgresql://ailn:***@localhost:5433/ailn_graphrag"
    assert "ailn:ailn" not in "".join(rows.values())
    assert mask_url("postgresql://nouser@h/db") == "postgresql://nouser@h/db"


def test_config_path_expands_user():
    s = load_settings(env={"CONFIG_PATH": "~/config_gpt.yml"}, toml_path=NO_TOML)
    assert s.config_path == Path("~/config_gpt.yml").expanduser()
