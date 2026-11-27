"""The CLI through a running server (M2 step 6, LDR-0045): a real uvicorn server with the fake
models on a free port, and the CLI as a user runs it (server detection on)."""

from __future__ import annotations

import json
import socket
import threading
import time
import uuid
from pathlib import Path

import pytest

from ailn_graphrag.cli import main
from ailn_graphrag.client import server_url
from ailn_graphrag.config import load_settings
from tests.db.test_lightrag_import import build_store


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _run_uvicorn(app, port: int):
    import uvicorn

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            return server, thread
        time.sleep(0.05)
    raise RuntimeError("server did not start")


@pytest.fixture(scope="module")
def live(lightrag_db, tmp_path_factory):
    """A real server on a free port, with fake models; yields (port, app)."""
    from tests.db.conftest import make_server

    port = _free_port()
    client, _ = make_server(lightrag_db, tmp_path_factory.mktemp("live") / "home", env={"AILN_PORT": str(port)})
    app = client.app
    server, thread = _run_uvicorn(app, port)
    yield port, app
    server.should_exit = True
    thread.join(timeout=20)


@pytest.fixture
def cli(live, lightrag_db, tmp_path, monkeypatch, capsys):
    port, _ = live
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AILN_DATABASE_URL", lightrag_db)
    monkeypatch.setenv("AILN_HOME", str(tmp_path / "cli-home"))  # not the server's: the CLI opens nothing
    monkeypatch.setenv("AILN_PORT", str(port))

    def run(*argv):
        with pytest.raises(SystemExit) as exit_:
            main(list(argv))
        out = capsys.readouterr()
        return exit_.value.code, out.out, out.err

    return run


def test_server_detection(live, monkeypatch, lightrag_db):
    port, _ = live
    settings = load_settings(env={"AILN_PORT": str(port)}, toml_path=Path("/nonexistent"))
    assert server_url(settings) == f"http://127.0.0.1:{port}"
    assert server_url(load_settings(env={"AILN_PORT": str(_free_port())}, toml_path=Path("/nonexistent"))) is None

    from fastapi import FastAPI

    other = FastAPI()  # something else on a port (LightRAG's server, say): not AILN, not used

    @other.get("/api/v1/health")
    async def health():
        return {"status": "healthy"}

    other_port = _free_port()
    server, thread = _run_uvicorn(other, other_port)
    try:
        assert server_url(load_settings(env={"AILN_PORT": str(other_port)}, toml_path=Path("/nonexistent"))) is None
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_the_cli_ingests_and_queries_through_the_server(cli, live, tmp_path):
    _, app = live
    name = f"s-{uuid.uuid4().hex[:10]}"
    root = tmp_path / "docs"
    root.mkdir()
    (root / "disputes.md").write_text("# Disputes\n\nThe CHC handles every Chargeback for the Merchant.\n")
    (root / "cards.md").write_text("# Cards\n\nA Card Dispute starts with the Merchant and the Chargeback.\n")
    (root / "long.md").write_text("TOOLONG the Merchant.\n")

    code, out, err = cli("stores", "create", name, "--label", "via HTTP")
    assert code == 0 and "(through the server at" in err
    assert name in cli("stores", "list")[1]

    code, out, err = cli("ingest", str(root), "--store", name, "--plan")
    assert code == 0 and "3 new" in out and "nothing changed" in out
    code, out, err = cli("ingest", str(root), "--store", name)
    assert code == 1 and "3 documents: 1 failed, 2 processed" in out and "(through the server" in err
    assert "Chargeback" not in out
    assert name in app.state.rag.registry.open_names  # the server opened the store, not the CLI

    code, out, _ = cli("documents", "list", "--store", name, "--status", "failed")
    assert code == 0 and "lightrag.extract: rejected (HTTP 400" in out
    failed_name = next(line.split()[-1] for line in out.splitlines() if line.startswith("failed"))
    code, out, _ = cli("documents", "show", failed_name, "--store", name)
    assert code == 0 and "status   failed" in out
    code, out, _ = cli("documents", "list", "--store", name, "--json")
    assert code == 0 and len(json.loads(out)) == 3

    (root / "long.md").unlink()
    code, out, _ = cli("ingest", str(root), "--store", name, "--prune", "--json")
    report = json.loads(out)
    assert code == 0 and sorted(d["outcome"] for d in report["documents"]) == ["removed", "unchanged", "unchanged"]

    code, out, _ = cli("query", "how is a chargeback handled?", "--store", name)
    assert code == 0 and out.startswith("An answer from the fake model.") and "] disputes" in out
    code, out, _ = cli("query", "how is a chargeback handled?", "--store", name, "--retrieve")
    assert code == 0 and "keywords: high card disputes; low chargeback" in out
    code, out, _ = cli("query", "how is a chargeback handled?", "--store", name, "--context")
    assert code == 0 and "Chargeback" in out
    code, out, _ = cli("query", "how is a chargeback handled?", "--store", name, "--json")
    assert code == 0 and json.loads(out)["text"]
    code, _, err = cli("query", "hi", "--store", name)
    assert code == 2 and "too short" in err

    code, out, _ = cli("stores", "repair", "--store", name)
    assert code == 0 and "every document's anchors are complete" in out
    code, out, _ = cli("ingest", "--store", name, "--retry-failed")
    assert code == 0 and "0 documents" in out

    code, _, err = cli("ingest", str(root), "--store", f"m-{uuid.uuid4().hex[:8]}")
    assert code == 2 and "--create" in err  # the same hint as without a server
    code, _, err = cli("stores", "delete", name)
    assert code == 2 and "add --yes" in err
    code, out, _ = cli("stores", "delete", name, "--yes")
    assert code == 0 and "deleted" in out


def test_the_cli_imports_through_the_server(cli, tmp_path):
    folder = build_store(tmp_path / "rag", docs=2)
    name = f"m-{uuid.uuid4().hex[:10]}"
    code, out, _ = cli("stores", "import", str(folder), "--store", name, "--create", "--plan")
    assert code == 0 and "2 documents (2 processed)" in out
    code, out, err = cli("stores", "import", str(folder), "--store", name)
    assert code == 0 and "succeeded" in out and "0 embedded" in out
    assert any(line.startswith("[10/10] verify") for line in err.splitlines())
    code, _, err = cli("stores", "import", str(folder), "--store", name)
    assert code == 2 and "already holds this import" in err
