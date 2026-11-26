# Test stubs for private enterprise packages

`ee_logging` and `ee_config` come from the internal Artifactory. These minimal
stand-ins exist only so tests can `monkeypatch` their attributes without the real
packages installed. `tests/conftest.py` appends this directory to `sys.path`
*after* site-packages, so the real packages win when present. Setup entry points
(`configure_telemetry`, `load_config`) raise, so code under test behaves as if
the package were unconfigured unless a test patches them; helpers such as
`get_logger` fall back to the stdlib.

There are no stubs for `safechain` or `ee_utils` (yet): the gateway clients take a model factory,
so tests inject scripted models and never import safechain, and nothing imports `ee_utils` until
redaction arrives with ingest (M1). Add a stub here when a test first needs one.
