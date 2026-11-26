from __future__ import annotations

import subprocess
import sys

import pytest

from ailn_graphrag import __version__
from ailn_graphrag.cli import main


def run(argv, capsys):
    with pytest.raises(SystemExit) as exit_:
        main(argv)
    out = capsys.readouterr()
    return exit_.value.code, out.out, out.err


def test_version(capsys):
    code, out, _ = run(["--version"], capsys)
    assert code == 0 and out.strip() == f"ailn-graphrag {__version__}"


def test_no_command_prints_help(capsys):
    code, out, _ = run([], capsys)
    assert code == 0 and "settings" in out


def test_settings_masks_secrets_and_shows_sources(capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for name in ("AILN_PORT", "AILN_DATABASE_URL", "AILN_DEFAULT_STORE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AILN_PORT", "9700")
    (tmp_path / ".env").write_text("AILN_DATABASE_URL=postgresql://me:s3cret@localhost:5433/kb\nAILN_PORT=9999\n")
    code, out, _ = run(["settings"], capsys)
    assert code == 0
    assert "s3cret" not in out
    assert "postgresql://me:***@localhost:5433/kb" in out
    port = next(line for line in out.splitlines() if line.startswith("AILN_PORT"))
    assert "9700" in port and port.endswith("environment")  # .env never overrides the process env
    assert "127.0.0.1" in out


def test_invalid_settings_exit_2_with_every_problem(capsys, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AILN_PORT", "1")
    monkeypatch.setenv("AILN_REDACT", "sometimes")
    code, _, err = run(["settings"], capsys)
    assert code == 2
    assert "AILN_PORT" in err and "AILN_REDACT" in err


def test_importing_the_package_reads_no_dotenv(tmp_path):
    """.env is read by the CLI only (PF-12): a bare import must not pick it up."""
    (tmp_path / ".env").write_text("AILN_DEFAULT_STORE=from-dotenv\n")
    code = (
        "import os, ailn_graphrag, ailn_graphrag.config as c; "
        "print(os.environ.get('AILN_DEFAULT_STORE', ''), c.load_settings().default_store)"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": "", "HOME": str(tmp_path)},
    ).stdout.split()
    assert out == ["default"]


# --- db commands without a database ------------------------------------------------------


def test_db_commands_explain_a_refused_connection(capsys, monkeypatch, tmp_path):
    import asyncpg

    async def refuse(*_a, **_k):
        raise ConnectionRefusedError(111, "Connect call failed")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AILN_DATABASE_URL", "postgresql://me:s3cret@localhost:5433/kb")
    monkeypatch.setattr(asyncpg, "connect", refuse)
    for command in ("migrate", "status"):
        code, _, err = run(["db", command], capsys)
        assert code == 1
        assert "cannot connect to Postgres at postgresql://me:***@localhost:5433/kb" in err
        assert "docker compose up -d" in err and "s3cret" not in err


def test_a_failing_migration_is_not_reported_as_a_connection_problem(capsys, monkeypatch, tmp_path):
    import asyncpg

    import ailn_graphrag.db

    class Conn:
        async def close(self):
            pass

    async def connect(*_a, **_k):
        return Conn()

    async def broken(_conn):
        raise asyncpg.exceptions.SyntaxOrAccessError("syntax error at or near FOO")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(asyncpg, "connect", connect)
    monkeypatch.setattr(ailn_graphrag.db, "run_migrations", broken)
    code, _, err = run(["db", "migrate"], capsys)
    assert code == 1
    assert "database error at postgresql://ailn:***@localhost:5433/ailn_graphrag" in err
    assert "SyntaxOrAccessError: syntax error at or near FOO" in err
    assert "docker compose" not in err


def test_db_needs_a_subcommand(capsys):
    code, _, err = run(["db"], capsys)
    assert code == 2 and "db-command" in err
