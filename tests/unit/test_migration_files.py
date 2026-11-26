"""The packaged migration files, checked without a database (LDR-0023)."""

from __future__ import annotations

import re

import pytest

from ailn_graphrag.db import migrate
from ailn_graphrag.db.migrate import SchemaOutOfDateError, available_migrations


def test_migrations_are_numbered_from_0001_without_gaps():
    versions = [m.version for m in available_migrations()]
    assert versions[0] == "0001"
    assert versions == [f"{n:04d}" for n in range(1, len(versions) + 1)]
    assert available_migrations()[0].name == "core"


def test_every_file_says_what_it_adds_and_that_it_is_frozen():
    for m in available_migrations():
        first = m.sql.lstrip().splitlines()[0]
        assert first.startswith(f"-- {m.version} "), (m.version, first)
        assert "frozen" in m.sql.split("\n\n", 1)[0], m.version


def test_every_table_and_index_lives_in_the_ailn_schema():
    for m in available_migrations():
        sql = re.sub(r"--[^\n]*", "", m.sql)  # comments don't count
        for kind, target in re.findall(r"CREATE (TABLE|INDEX \w+ ON) ([\w.]+)", sql):
            assert target.startswith("ailn."), (m.version, kind, target)
        for target in re.findall(r"REFERENCES ([\w.]+)", sql):
            assert target.startswith("ailn."), (m.version, target)


def test_misnamed_or_duplicate_files_are_refused(tmp_path, monkeypatch):
    folder = tmp_path / "migrations"
    folder.mkdir()
    monkeypatch.setattr(migrate.resources, "files", lambda _pkg: tmp_path)

    (folder / "0001_core.sql").write_text("-- 0001 x\n")
    (folder / "README.txt").write_text("ignored: not .sql")
    assert [m.name for m in available_migrations()] == ["core"]

    (folder / "2_bad.sql").write_text("")
    with pytest.raises(ValueError, match="NNNN_lowercase_name"):
        available_migrations()
    (folder / "2_bad.sql").unlink()

    (folder / "0001_again.sql").write_text("")
    with pytest.raises(ValueError, match="share version 0001"):
        available_migrations()


def test_schema_out_of_date_says_what_to_run():
    err = SchemaOutOfDateError(["0002", "0003"])
    assert str(err) == "pending migrations: 0002, 0003; run `ailn-graphrag db migrate`"
    assert err.pending == ["0002", "0003"]
