"""M2 — the localhost HTTP API over the Python API (P6)."""

from __future__ import annotations

from .app import API, create_app

__all__ = ["API", "create_app"]
