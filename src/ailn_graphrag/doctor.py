"""``ailn-graphrag doctor``: is this machine ready to run AILN GraphRAG? (P1, P4, LDR-0024).

Read-only and offline apart from the database: it makes no model calls (that is ``gateway-check``).
It checks the enterprise packages, the ee-config file the gateway and telemetry read, the
installed LightRAG and FastAPI against what AILN was built for, and the database: reachable,
pgvector new enough for 3072-dimension embeddings (LD-09), pg_trgm available, migrations current.
Store records join in M1, when stores exist.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import sys
from typing import Any

from packaging.version import InvalidVersion, Version

from ailn_graphrag.checks import Check
from ailn_graphrag.config import Settings, mask_url

ENTERPRISE_PACKAGES = (  # (import name, distribution name), LDR-0024
    ("safechain", "safechain"),
    ("ee_config", "ee-config"),
    ("ee_utils", "ee-utils"),
    ("ee_logging", "ee-logging"),
)
LIGHTRAG_TESTED = "1.5.8"  # LDR-0007: >=1.5.7,<1.6, tested on 1.5.8
PGVECTOR_MIN = Version("0.7.0")  # HNSW_HALFVEC (LD-09)


def check_python() -> Check:
    version = ".".join(map(str, sys.version_info[:3]))
    ok = sys.version_info[:2] == (3, 12)
    return Check("python", "PASS" if ok else "FAIL", version + ("" if ok else " (AILN needs 3.12, LDR-0008)"))


def check_enterprise_packages() -> list[Check]:
    checks = []
    for module, dist in ENTERPRISE_PACKAGES:
        if importlib.util.find_spec(module) is None:
            checks.append(
                Check(f"package {dist}", "FAIL", "not installed: uv pip install -e '.[enterprise]' (LDR-0024)")
            )
            continue
        try:
            checks.append(Check(f"package {dist}", "PASS", importlib.metadata.version(dist)))
        except importlib.metadata.PackageNotFoundError:
            checks.append(Check(f"package {dist}", "PASS", "importable (version unknown)"))
    return checks


def check_libraries() -> list[Check]:
    checks = []
    lightrag = _version("lightrag-hku")
    if lightrag is None:
        checks.append(Check("lightrag-hku", "FAIL", "not installed"))
    elif not Version("1.5.7") <= lightrag < Version("1.6"):
        checks.append(Check("lightrag-hku", "FAIL", f"{lightrag}; AILN needs >=1.5.7,<1.6 (LDR-0007)"))
    else:
        tested = "" if str(lightrag) == LIGHTRAG_TESTED else f" (tested on {LIGHTRAG_TESTED})"
        checks.append(Check("lightrag-hku", "PASS", f"{lightrag}{tested}"))

    fastapi = _version("fastapi")
    if fastapi is not None and fastapi >= Version("0.142"):
        checks.append(Check("fastapi", "FAIL", f"{fastapi}; needs <0.142 with the OTel pins (LDR-0029)"))
    elif fastapi is not None:
        checks.append(Check("fastapi", "PASS", str(fastapi)))

    if importlib.util.find_spec("langchain_experimental") is not None:
        checks.append(
            Check("langchain-experimental", "INFO", "installed; AILN still doesn't offer chunker V (LDR-0028)", False)
        )
    return checks


def check_config_file(settings: Settings) -> list[Check]:
    """The ee-config file (``CONFIG_PATH``): present, valid YAML, and holding what AILN reads."""
    path = settings.config_path
    if path is None:
        return [
            Check("CONFIG_PATH", "FAIL", "not set: point it at your ee-config file (config/config_gpt.example.yml)")
        ]
    if not path.is_file():
        return [Check("CONFIG_PATH", "FAIL", f"{path} does not exist")]
    try:
        import yaml

        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - any parse failure is the finding
        return [Check("CONFIG_PATH", "FAIL", f"{path} is not valid YAML ({type(exc).__name__})")]
    if not isinstance(data, dict):
        return [Check("CONFIG_PATH", "FAIL", f"{path} is not a YAML mapping")]

    checks = [Check("CONFIG_PATH", "PASS", str(path))]
    checks.append(_section(data, "idaas", "the gateway's IDaaS token settings"))
    models = data.get("models") if isinstance(data.get("models"), dict) else {}
    for role, key in (("chat", settings.llm.model_key), ("embedding", settings.embedding.model_key)):
        checks.append(_model(models, role, key))
    if settings.redact != "never":
        checks.append(_section(data, "redaction", f"ee-utils' redaction policy (AILN_REDACT={settings.redact})"))
    if settings.telemetry:
        checks.append(_section(data, "elf", "ee-logging telemetry (AILN_TELEMETRY=true)"))
    return checks


def _section(data: dict, name: str, why: str) -> Check:
    present = isinstance(data.get(name), dict)
    return Check(f"config: {name}", "PASS" if present else "FAIL", "" if present else f"missing; needed for {why}")


def _model(models: dict, role: str, key: str) -> Check:
    name = f"config: models.{key} ({role})"
    entry = models.get(key, models.get(int(key)) if key.isdigit() else None)  # YAML may read "3" or 3
    if not isinstance(entry, dict):
        return Check(name, "FAIL", f"missing; AILN_{'LLM' if role == 'chat' else 'EMBEDDING'}_MODEL_KEY={key}")
    mode = (entry.get("redaction") or {}).get("mode") if isinstance(entry.get("redaction"), dict) else None
    if mode != "disabled":
        return Check(
            name, "FAIL", f"safechain redaction is {mode or 'not set'}; set `redaction: mode: disabled` (AILN redacts)"
        )
    return Check(name, "PASS", str(entry.get("deployment_name") or entry.get("model_name") or ""))


async def check_database(settings: Settings) -> list[Check]:
    import asyncpg

    from ailn_graphrag.db import migration_status

    url = mask_url(settings.database_url)
    try:
        conn = await asyncpg.connect(settings.database_url, timeout=10)
    except (OSError, TimeoutError, asyncpg.PostgresError) as exc:
        return [
            Check(
                "database",
                "FAIL",
                f"cannot connect to {url} ({type(exc).__name__}); start it with `docker compose up -d`",
            )
        ]
    try:
        checks = [Check("database", "PASS", f"{url}, PostgreSQL {conn.get_server_version().major}")]
        checks.append(await _extension(conn, "vector", PGVECTOR_MIN, "pgvector"))
        checks.append(await _vector_schema(conn))
        checks.append(await _extension(conn, "pg_trgm", None, "pg_trgm"))
        rows = await migration_status(conn)
        pending = [m.version for m, applied_at in rows if applied_at is None]
        checks.append(
            Check("migrations", "FAIL", f"pending {', '.join(pending)}: run `ailn-graphrag db migrate`")
            if pending
            else Check("migrations", "PASS", f"{len(rows)} applied, up to date")
        )
        return checks
    finally:
        await conn.close()


async def _extension(conn: Any, name: str, minimum: Version | None, label: str) -> Check:
    row = await conn.fetchrow(
        "SELECT installed_version, default_version FROM pg_available_extensions WHERE name = $1", name
    )
    if row is None:
        return Check(label, "FAIL", "not available on this server (use the pgvector image in docker-compose.yml)")
    version = row["installed_version"] or row["default_version"]
    state = "installed" if row["installed_version"] else "available, created on first use"
    try:
        too_old = minimum is not None and Version(version) < minimum
    except InvalidVersion:
        too_old = False
    if too_old:
        return Check(label, "FAIL", f"{version}; needs >= {minimum} for 3072-dimension embeddings (LD-09)")
    return Check(label, "PASS", f"{version} ({state})")


async def _vector_schema(conn: Any) -> Check:
    """LightRAG looks for pgvector's type in ``public`` (LD-21)."""
    schema = await conn.fetchval(
        "SELECT n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = 'vector'"
    )
    if schema is None or schema == "public":
        return Check("pgvector schema", "PASS", schema or "not created yet; migration 0002 creates it in public")
    return Check(
        "pgvector schema",
        "FAIL",
        f"installed in {schema!r}; LightRAG needs it in public: DROP EXTENSION vector (if nothing uses it yet), "
        "then `ailn-graphrag db migrate` (LD-21)",
    )


def _version(dist: str) -> Version | None:
    try:
        return Version(importlib.metadata.version(dist))
    except importlib.metadata.PackageNotFoundError:
        return None


async def run_doctor(settings: Settings) -> list[Check]:
    return [
        check_python(),
        *check_enterprise_packages(),
        *check_libraries(),
        *check_config_file(settings),
        *await check_database(settings),
    ]
