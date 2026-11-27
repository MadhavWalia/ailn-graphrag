"""The server's guard, error format and `serve`, without a database (M2 step 1, LDR-0010, LDR-0043)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from ailn_graphrag.server import errors
from ailn_graphrag.server.security import CSRF_COOKIE, JSON_LIMIT, LocalOnly, check_bind

PORT = 8621
BASE = f"http://127.0.0.1:{PORT}"


class Echo(BaseModel):
    text: str
    n: int


def _app() -> FastAPI:
    app = FastAPI()
    errors.install(app)

    @app.get("/r")
    async def read() -> dict:
        return {"ok": True}

    @app.post("/w")
    async def write(body: Echo) -> dict:
        return {"n": body.n}

    @app.post("/raw")
    async def raw(request: __import__("fastapi").Request) -> dict:
        return {"bytes": len(await request.body())}

    @app.get("/raise/{kind}")
    async def boom(kind: str) -> dict:
        from ailn_graphrag.engine import StoreBusyError, StoreNotFoundError
        from ailn_graphrag.llm import ModelBlockedError, ModelRateLimitedError
        from ailn_graphrag.query import QueryRejectedError

        raise {
            "store": StoreNotFoundError("no store named 'x'"),
            "busy": StoreBusyError("store 'x' is being written to"),
            "query": QueryRejectedError("Your query is too short"),
            "blocked": ModelBlockedError("lightrag.query: output blocked by the content filter"),
            "rate": ModelRateLimitedError("lightrag.query: rate_limited after 4 tries", retry_after_sec=7.2),
            "other": RuntimeError("secret document text"),
        }[kind]

    app.add_middleware(LocalOnly, port=PORT)
    return app


@pytest.fixture
def client():
    return TestClient(_app(), base_url=BASE, raise_server_exceptions=False)


def test_reads_need_nothing_and_writes_need_proof_of_origin(client):
    assert client.get("/r").json() == {"ok": True}
    refused = client.post("/w", json={"text": "a", "n": 1})
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "csrf_required"
    assert client.post("/w", json={"text": "a", "n": 1}, headers={"X-AILN-Client": "cli"}).json() == {"n": 1}
    token = "t0ken"
    client.cookies.set(CSRF_COOKIE, token)
    assert client.post("/w", json={"text": "a", "n": 2}, headers={"X-CSRF-Token": token}).json() == {"n": 2}
    wrong = client.post("/w", json={"text": "a", "n": 3}, headers={"X-CSRF-Token": "other"})
    assert wrong.status_code == 403


def test_other_hosts_and_origins_are_refused(client):
    rebound = client.get("/r", headers={"Host": "evil.example:8621"})
    assert rebound.status_code == 421 and rebound.json()["error"]["code"] == "host_not_allowed"
    assert client.get("/r", headers={"Host": f"localhost:{PORT}"}).status_code == 200
    cross = client.post(
        "/w", json={"text": "a", "n": 1}, headers={"Origin": "https://evil.example", "X-AILN-Client": "x"}
    )
    assert cross.status_code == 403 and cross.json()["error"]["code"] == "cross_origin"
    same = client.post("/w", json={"text": "a", "n": 1}, headers={"Origin": BASE, "X-AILN-Client": "x"})
    assert same.status_code == 200
    assert "access-control-allow-origin" not in {k.lower() for k in same.headers}  # never CORS


def test_bodies_are_capped_even_without_a_content_length(client):
    head = {"X-AILN-Client": "x"}
    big = client.post("/raw", content=b"x" * (JSON_LIMIT + 1), headers=head)
    assert big.status_code == 413 and big.json()["error"]["code"] == "too_large"

    def chunks():
        for _ in range(3):
            yield b"x" * (JSON_LIMIT // 2 + 1)

    streamed = client.post("/raw", content=chunks(), headers=head)
    assert streamed.status_code == 413
    assert client.post("/raw", content=b"x" * 10, headers=head).json() == {"bytes": 10}


@pytest.mark.parametrize(
    "kind, status, code",
    [
        ("store", 404, "store_not_found"),
        ("busy", 409, "store_busy"),
        ("query", 422, "query_rejected"),
        ("blocked", 422, "gateway_blocked"),
        ("rate", 503, "gateway_rate_limited"),
        ("other", 500, "internal_error"),
    ],
)
def test_errors_have_one_shape_and_a_fitting_status(client, kind, status, code):
    response = client.get(f"/raise/{kind}")
    error = response.json()["error"]
    assert response.status_code == status and error["code"] == code and set(error) == {"code", "message", "hint"}
    if kind == "rate":
        assert response.headers["Retry-After"] == "7"
    if kind == "other":
        assert "secret" not in error["message"]  # the type only


def test_validation_errors_name_fields_but_never_echo_the_body(client):
    response = client.post("/w", json={"text": "my secret question", "n": "many"}, headers={"X-AILN-Client": "x"})
    error = response.json()["error"]
    assert response.status_code == 422 and error["code"] == "invalid_request" and "n" in error["hint"]
    assert "secret" not in response.text and "many" not in response.text


def test_the_server_binds_localhost_only():
    for host in ("127.0.0.1", "localhost", "::1"):
        check_bind(host)
    with pytest.raises(ValueError, match="127.0.0.1 only"):
        check_bind("0.0.0.0")


def test_serve_runs_one_worker_on_127_0_0_1_without_an_access_log(monkeypatch, tmp_path, capsys):
    from ailn_graphrag.cli import main

    monkeypatch.chdir(tmp_path)
    seen = {}
    monkeypatch.setattr("uvicorn.run", lambda app, **kw: seen.update(kw, app=app))
    with pytest.raises(SystemExit) as exit_:
        main(["serve", "--port", "9700"])
    assert exit_.value.code == 0
    assert (seen["host"], seen["port"], seen["workers"], seen["access_log"]) == ("127.0.0.1", 9700, 1, False)
    assert "http://127.0.0.1:9700" in capsys.readouterr().err


def test_mapped_errors_are_answered_not_re_raised():
    """A handler on Exception is Starlette's last resort: it answers, then re-raises (a logged
    traceback). AILN's known errors have handlers of their own, so nothing escapes."""
    strict = TestClient(_app(), base_url=BASE)  # raise_server_exceptions=True: anything escaping fails here
    for kind, status in (("store", 404), ("busy", 409), ("query", 422), ("rate", 503)):
        assert strict.get(f"/raise/{kind}").status_code == status
    with pytest.raises(RuntimeError):
        strict.get("/raise/other")  # only the unexpected one is re-raised, after its 500 is sent
