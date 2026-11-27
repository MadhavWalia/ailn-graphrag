"""``GET /api/v1/health``: liveness, versions, the gateway's configuration, the database, stores."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Request

from ailn_graphrag import __version__

router = APIRouter(tags=["service"])


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    from ailn_graphrag.engine import lightrag_version

    rag = request.app.state.rag
    settings = request.app.state.settings
    database = "ok"
    try:
        stores = len(await rag.stores())
    except Exception as exc:  # noqa: BLE001 - reported, not raised: health answers even when the database doesn't
        database, stores = f"unavailable ({type(exc).__name__})", None
    return {
        "status": "ok" if database == "ok" else "degraded",
        "version": __version__,
        "lightrag_version": lightrag_version(),
        "uptime_sec": round(time.time() - request.app.state.started, 1),
        "database": database,
        "stores": stores,
        "gateway": {
            "chat_model": settings.llm.model_id,
            "embedding_model": settings.embedding.model_id,
            "embedding_dimensions": settings.embedding.dimensions,
            "stream": settings.llm.stream,
        },
    }
