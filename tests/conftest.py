from __future__ import annotations

import socket

import pytest

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


@pytest.fixture(autouse=True)
def no_network(request, monkeypatch):
    """Block outbound connections in unit tests (as cfr_v2's conftest).

    ``gateway`` tests are unrestricted; ``postgres`` tests may reach localhost only.
    """
    if "gateway" in request.keywords:
        return
    allow_local = "postgres" in request.keywords
    real_connect = socket.socket.connect
    real_create_connection = socket.create_connection

    def _is_local(address) -> bool:
        if isinstance(address, tuple) and address:
            return str(address[0]) in _LOCAL_HOSTS
        return isinstance(address, (str, bytes))  # unix sockets

    def _connect(self, address, *args, **kwargs):
        if allow_local and _is_local(address):
            return real_connect(self, address, *args, **kwargs)
        raise RuntimeError("network access is not allowed in unit tests")

    def _create_connection(address, *args, **kwargs):
        if allow_local and _is_local(address):
            return real_create_connection(address, *args, **kwargs)
        raise RuntimeError("network access is not allowed in unit tests")

    # Patch connect (not socket creation) so asyncio's self-pipe still works.
    monkeypatch.setattr(socket.socket, "connect", _connect)
    monkeypatch.setattr(socket, "create_connection", _create_connection)
