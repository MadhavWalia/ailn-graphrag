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
    assert s.port == 8621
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
        "POSTGRES_SERVER_SETTINGS": "search_path=public",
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


# --- gateway client settings (P2) resolve through P1 too ---------------------------------------


def test_llm_and_embedding_settings_default_as_in_cfr():
    s = load_settings(env={}, toml_path=NO_TOML)
    assert (s.llm.model_key, s.llm.model_id, s.llm.temperature) == ("3", "gpt-5", 0.0)
    assert (s.embedding.model_key, s.embedding.model_id, s.embedding.dimensions) == (
        "4",
        "text-embedding-3-large",
        3072,
    )
    assert s.llm.requests_per_minute is None


def test_llm_settings_from_environment_over_toml(tmp_path):
    toml = tmp_path / "ailn.toml"
    toml.write_text("AILN_LLM_MAX_CONCURRENCY = 8\nAILN_EMBEDDING_DIMENSIONS = 1536\nAILN_LLM_STRICT_SCHEMA = true\n")
    s = load_settings(env={"AILN_LLM_MAX_CONCURRENCY": "16", "AILN_LLM_REQUESTS_PER_MINUTE": "300"}, toml_path=toml)
    assert s.llm.max_concurrency == 16 and s.sources["AILN_LLM_MAX_CONCURRENCY"] == "environment"
    assert s.llm.requests_per_minute == 300.0
    assert s.llm.strict_schema is True and s.sources["AILN_LLM_STRICT_SCHEMA"] == "ailn.toml"
    assert s.embedding.dimensions == 1536 and s.sources["AILN_EMBEDDING_DIMENSIONS"] == "ailn.toml"
    rows = {name: (value, source) for name, value, source in s.display()}
    assert rows["AILN_LLM_MAX_CONCURRENCY"] == ("16", "environment")
    assert rows["AILN_EMBEDDING_MODEL_ID"] == ("text-embedding-3-large", "default")


def test_bad_gateway_values_join_the_other_problems(tmp_path):
    toml = tmp_path / "ailn.toml"
    toml.write_text("AILN_EMBEDDING_BATCH_SIZE = 6.5\nAILN_LLM_MODEL_KEYY = 1\n")
    with pytest.raises(SettingsError) as err:
        load_settings(env={"AILN_LLM_TEMPERATURE": "warm", "AILN_PORT": "1"}, toml_path=toml)
    problems = "\n".join(err.value.problems)
    assert "AILN_LLM_TEMPERATURE (environment): expected a number" in problems
    assert "AILN_EMBEDDING_BATCH_SIZE (ailn.toml): expected a whole number" in problems
    assert "unknown setting 'AILN_LLM_MODEL_KEYY'" in problems
    assert "AILN_PORT (environment)" in problems
    assert len(err.value.problems) == 4


def test_blank_optional_number_is_unset():
    assert load_settings(env={"AILN_LLM_REQUESTS_PER_MINUTE": " "}, toml_path=NO_TOML).llm.requests_per_minute is None
