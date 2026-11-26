"""AILN GraphRAG: LightRAG knowledge graphs as a Python package and a localhost web console."""

import os

__version__ = "0.1.0"

# Behind a TLS-inspecting proxy, AILN_TRUSTSTORE=1 makes every client verify against the OS trust
# store. It must run before any HTTP library builds an SSL context, so it lives in the package
# __init__, the earliest hook for both `ailn-graphrag` and `import ailn_graphrag` (as cfr_v2 does).
if os.environ.get("AILN_TRUSTSTORE", "").strip().lower() in ("1", "true", "yes"):
    import truststore

    truststore.inject_into_ssl()
