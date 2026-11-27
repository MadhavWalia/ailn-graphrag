"""AILN GraphRAG: LightRAG knowledge graphs as a Python package and a localhost web console."""

import os

__version__ = "0.1.0"

# Behind a TLS-inspecting proxy, AILN_TRUSTSTORE=1 makes every client verify against the OS trust
# store. It must run before any HTTP library builds an SSL context, so it lives in the package
# __init__, the earliest hook for both `ailn-graphrag` and `import ailn_graphrag` (as cfr_v2 does).
if os.environ.get("AILN_TRUSTSTORE", "").strip().lower() in ("1", "true", "yes"):
    import truststore

    truststore.inject_into_ssl()


def __getattr__(name: str):
    """``GraphRAG`` and ``Store`` load on first use, so ``import ailn_graphrag`` stays light (and
    imports nothing that reads ``.env``, LD-20)."""
    if name in ("GraphRAG", "Store"):
        from . import api

        return getattr(api, name)
    raise AttributeError(f"module 'ailn_graphrag' has no attribute {name!r}")


__all__ = ["GraphRAG", "Store", "__version__"]
