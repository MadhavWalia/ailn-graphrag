"""P1 — configuration (lld/modules/p1-config).

One frozen ``Settings`` per process, built by ``load_settings()`` in the entry point and passed down.
Nothing here reads ``.env`` (only the CLI does, before calling ``load_settings``), and no other
module reads ``os.environ`` for AILN settings.

Precedence: process environment, then ``ailn.toml`` in the working directory, then defaults. The
TOML file is a flat table of the same variable names (``AILN_PORT = 8621``); an unknown key there is
an error, so a typo can't silently fall back to a default. The gateway client's ``AILN_LLM_*`` and
``AILN_EMBEDDING_*`` variables resolve the same way, into ``Settings.llm`` and
``Settings.embedding`` (P2). LightRAG's own variables
(``LIGHTRAG_PARSER``, ``CHUNK_*``, ...) are read by LightRAG from the environment, not from here.
"""

from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Literal, get_args
from urllib.parse import unquote, urlsplit, urlunsplit

from ailn_graphrag.llm.embeddings import EMBEDDING_VARIABLES, EmbeddingSettings
from ailn_graphrag.llm.settings import LLM_VARIABLES, GatewaySettings, VariableError

HOST = "127.0.0.1"  # localhost only, never configurable (LDR-0010)
TOML_FILE = "ailn.toml"

RedactPolicy = Literal["never", "always", "on-block"]
Source = Literal["default", "ailn.toml", "environment"]

STORE_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")  # also the LightRAG workspace


class SettingsError(ValueError):
    """The configuration is invalid; ``problems`` lists every problem found, not just the first."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("invalid configuration:\n  - " + "\n  - ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Settings:
    home: Path = field(metadata={"env": "AILN_HOME", "help": "Staged inputs and prompt profiles"})
    default_store: str = field(metadata={"env": "AILN_DEFAULT_STORE", "help": "Store used when none is named"})
    database_url: str = field(
        metadata={"env": "AILN_DATABASE_URL", "secret": True, "help": "Postgres for AILN and LightRAG"}
    )
    port: int = field(metadata={"env": "AILN_PORT", "help": f"Console and API port on {HOST}"})
    config_path: Path | None = field(
        metadata={"env": "CONFIG_PATH", "help": "ee-config file read by safechain and ee-logging"}
    )
    telemetry: bool = field(metadata={"env": "AILN_TELEMETRY", "help": "Export telemetry through ee-logging"})
    otlp_endpoint: str | None = field(
        metadata={"env": "AILN_OTLP_ENDPOINT", "help": "Dev-only OTLP collector when ee-logging is absent"}
    )
    redact: RedactPolicy = field(metadata={"env": "AILN_REDACT", "help": "Redaction policy at ingest"})
    truststore: bool = field(metadata={"env": "AILN_TRUSTSTORE", "help": "Verify TLS against the OS trust store"})
    llm: GatewaySettings = field(default_factory=GatewaySettings)
    embedding: EmbeddingSettings = field(default_factory=EmbeddingSettings)
    # Where each value came from, keyed by field name (P1 settings) or variable name (P2 settings).
    sources: Mapping[str, Source] = field(default_factory=dict, compare=False, repr=False)

    @property
    def host(self) -> str:
        return HOST

    def display(self) -> list[tuple[str, str, Source]]:
        """``(variable, value, source)`` rows with secrets masked, for ``settings`` and ``doctor``."""
        rows = []
        for f in _setting_fields():
            value = getattr(self, f.name)
            shown = "" if value is None else str(value)
            if f.metadata.get("secret") and shown:
                shown = mask_url(shown)
            rows.append((f.metadata["env"], shown, self.sources.get(f.name, "default")))
        for prefix_settings, variables in ((self.llm, LLM_VARIABLES), (self.embedding, EMBEDDING_VARIABLES)):
            for variable, name in variables.items():
                value = getattr(prefix_settings, name)
                rows.append((variable, "" if value is None else str(value), self.sources.get(variable, "default")))
        return rows


DEFAULTS: dict[str, Any] = {
    "home": "~/.ailn-graphrag",
    "default_store": "default",
    # Matches docker-compose.yml (LDR-0011): port 5433 so it can run beside another Postgres on 5432.
    "database_url": "postgresql://ailn:ailn@localhost:5433/ailn_graphrag",
    "port": "8621",  # not 9621, LightRAG's own server; not the common 8765 (LDR-0045)
    "config_path": None,
    "telemetry": "false",
    "otlp_endpoint": None,
    "redact": "on-block",
    "truststore": "false",
}


def _setting_fields():
    return [f for f in fields(Settings) if "env" in f.metadata]


def load_settings(env: Mapping[str, str] | None = None, toml_path: Path | None = None) -> Settings:
    """Resolve settings from ``env`` (default: ``os.environ``) over ``ailn.toml`` over the defaults."""
    env = os.environ if env is None else env
    toml_path = Path(TOML_FILE) if toml_path is None else toml_path
    problems: list[str] = []

    from_toml: dict[str, Any] = {}
    if toml_path.is_file():
        try:
            from_toml = tomllib.loads(toml_path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise SettingsError([f"{toml_path}: not valid TOML ({exc})"]) from None
        known = {f.metadata["env"] for f in _setting_fields()} | set(LLM_VARIABLES) | set(EMBEDDING_VARIABLES)
        problems += [f"{toml_path}: unknown setting {key!r}" for key in sorted(set(from_toml) - known)]

    raw: dict[str, Any] = {}
    sources: dict[str, Source] = {}
    for f in _setting_fields():
        name = f.metadata["env"]
        if env.get(name, "").strip():
            raw[f.name], sources[f.name] = env[name].strip(), "environment"
        elif name in from_toml:
            raw[f.name], sources[f.name] = from_toml[name], "ailn.toml"
        else:
            raw[f.name], sources[f.name] = DEFAULTS[f.name], "default"

    values: dict[str, Any] = {}
    for f in _setting_fields():
        try:
            values[f.name] = _PARSERS[f.name](raw[f.name])
        except ValueError as exc:
            problems.append(f"{f.metadata['env']} ({sources[f.name]}): {exc}")
    gateway_values: dict[str, Any] = {}
    for variable in (*LLM_VARIABLES, *EMBEDDING_VARIABLES):
        if env.get(variable, "").strip():
            gateway_values[variable], sources[variable] = env[variable].strip(), "environment"
        elif variable in from_toml:
            gateway_values[variable], sources[variable] = from_toml[variable], "ailn.toml"
    for key, build in (("llm", GatewaySettings.from_env), ("embedding", EmbeddingSettings.from_env)):
        try:
            values[key] = build(gateway_values)
        except VariableError as exc:
            for problem in exc.problems:  # "AILN_LLM_X: expected ..." → "AILN_LLM_X (source): expected ..."
                variable, message = problem.split(": ", 1)
                problems.append(f"{variable} ({sources[variable]}): {message}")

    if problems:
        raise SettingsError(problems)
    return Settings(**values, sources=sources)


def lightrag_environment(settings: Settings) -> dict[str, str]:
    """The variables LightRAG's Postgres storages read, derived from ``AILN_DATABASE_URL`` (P4).

    3072-dimension embeddings need ``HNSW_HALFVEC``: plain HNSW and IVFFLAT stop at 2000 (LD-09).
    ``search_path=public`` keeps LightRAG's tables in ``public``: Postgres's default path starts
    with ``"$user"``, so a role named like AILN's schema (``ailn``) would put them there (LD-21).
    """
    parts = urlsplit(settings.database_url)
    return {
        "POSTGRES_HOST": parts.hostname or "localhost",
        "POSTGRES_PORT": str(parts.port or 5432),
        "POSTGRES_USER": unquote(parts.username or ""),
        "POSTGRES_PASSWORD": unquote(parts.password or ""),
        "POSTGRES_DATABASE": parts.path.lstrip("/"),
        "POSTGRES_VECTOR_INDEX_TYPE": "HNSW_HALFVEC",
        "POSTGRES_SERVER_SETTINGS": "search_path=public",
    }


def library_environment(settings: Settings) -> dict[str, str]:
    """Variables that libraries read from the environment themselves: safechain and ee-config find
    the ee-config file through ``CONFIG_PATH``. Exported by the CLI before calling them, so a
    ``CONFIG_PATH`` set in ``ailn.toml`` works too."""
    return {"CONFIG_PATH": str(settings.config_path)} if settings.config_path else {}


def mask_url(url: str) -> str:
    parts = urlsplit(url)
    if parts.password is None:
        return url
    netloc = f"{parts.username}:***@{parts.hostname}" + (f":{parts.port}" if parts.port else "")
    return urlunsplit(parts._replace(netloc=netloc))


# --- parsers: each takes the raw value (str from env, any TOML type) and returns the typed value ---


def _text(value: Any) -> str:
    if not isinstance(value, str):
        # A wrong TOML type is a configuration mistake, collected with the others by load_settings.
        raise ValueError(f"expected text, got {value!r}")  # noqa: TRY004
    return value.strip()


def _bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = _text(value).lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    raise ValueError(f"expected true or false, got {value!r}")


def _port(value: Any) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"expected a port number, got {value!r}") from None
    if not 1024 <= port <= 65535:
        raise ValueError(f"port must be between 1024 and 65535, got {port}")
    return port


def _home(value: Any) -> Path:
    return Path(_text(value)).expanduser()


def _store(value: Any) -> str:
    name = _text(value)
    if not STORE_NAME.fullmatch(name):
        raise ValueError(f"store names are 1–63 of a-z, 0-9 and '-', not starting or ending with '-'; got {name!r}")
    return name


def _database_url(value: Any) -> str:
    url = _text(value)
    parts = urlsplit(url)
    if parts.scheme not in ("postgresql", "postgres") or not parts.hostname or not parts.path.strip("/"):
        raise ValueError("expected postgresql://user:password@host:port/database")
    return url


def _optional_path(value: Any) -> Path | None:
    return None if value is None or not _text(value) else Path(_text(value)).expanduser()


def _optional_text(value: Any) -> str | None:
    return None if value is None or not _text(value) else _text(value)


def _redact(value: Any) -> RedactPolicy:
    text = _text(value)
    allowed = get_args(RedactPolicy)
    if text not in allowed:
        raise ValueError(f"expected one of {', '.join(allowed)}, got {text!r}")
    return text  # type: ignore[return-value]


_PARSERS = {
    "home": _home,
    "default_store": _store,
    "database_url": _database_url,
    "port": _port,
    "config_path": _optional_path,
    "telemetry": _bool,
    "otlp_endpoint": _optional_text,
    "redact": _redact,
    "truststore": _bool,
}
