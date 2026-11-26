from __future__ import annotations

import os
import socket
import sys
from pathlib import Path

import pytest
from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

# Stand-ins for the private enterprise packages (ee-config, ee-logging) so tests run without the
# internal Artifactory (LDR-0024). Appended after site-packages: the real packages win when present.
_STUBS = Path(__file__).parent / "_stubs"
if str(_STUBS) not in sys.path:
    sys.path.append(str(_STUBS))

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


@pytest.fixture(autouse=True)
def restore_environ():
    """Undo environment changes monkeypatch can't see: the CLI's load_dotenv writes .env values
    straight into os.environ, which would otherwise leak into later tests."""
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


@pytest.fixture(autouse=True)
def isolate_env(monkeypatch):
    """Scrub OTEL_* env so header-capture defaults are deterministic per test."""
    for key in list(os.environ):
        if key.startswith("OTEL_"):
            monkeypatch.delenv(key, raising=False)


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


@pytest.fixture
def tmp_logs(tmp_path):
    """A throwaway log directory."""
    d = tmp_path / "logs"
    d.mkdir()
    return d


# -- telemetry capture -----------------------------------------------------------
# OTel allows its global providers to be set once per process, so one in-memory
# provider of each kind serves the whole session; tests clear them for isolation.


@pytest.fixture(scope="session")
def _span_exporter():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    return exporter


@pytest.fixture
def spans(_span_exporter):
    """Finished spans captured during the test; cleared for isolation."""
    _span_exporter.clear()
    yield _span_exporter
    _span_exporter.clear()


@pytest.fixture(scope="session")
def _metric_reader():
    reader = InMemoryMetricReader()
    metrics.set_meter_provider(MeterProvider(metric_readers=[reader]))
    return reader


@pytest.fixture
def metric_points(_metric_reader):
    """Call to collect ``{metric name: [(attributes, value), ...]}`` recorded so far.

    Cumulative over the session, so compare deltas or filter on test-specific labels.
    """

    def collect() -> dict[str, list[tuple[dict, object]]]:
        out: dict[str, list[tuple[dict, object]]] = {}
        data = _metric_reader.get_metrics_data()
        for rm in data.resource_metrics if data else ():
            for sm in rm.scope_metrics:
                for metric in sm.metrics:
                    for point in metric.data.data_points:
                        value = getattr(point, "value", None)
                        if value is None:
                            value = getattr(point, "count", None)
                        out.setdefault(metric.name, []).append((dict(point.attributes), value))
        return out

    return collect
