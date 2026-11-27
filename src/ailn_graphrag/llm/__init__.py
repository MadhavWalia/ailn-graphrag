"""P2 — model gateway client (lld/modules/p2-llm-gateway), ported from cfr_v2 (LDR-0003, LDR-0027)."""

from __future__ import annotations

from .client import (
    ChatTurn,
    ModelBlockedError,
    ModelClient,
    ModelConfigError,
    ModelError,
    ModelOutputInvalidError,
    ModelRateLimitedError,
    ModelRequest,
    ModelResponse,
    ModelStreamInterruptedError,
    ModelTimeoutError,
    ModelUsage,
    PermanentModelError,
    RetryableModelError,
    canonical_hash,
)
from .embeddings import (
    EmbeddingClient,
    EmbeddingSettings,
    GatewayEmbeddingClient,
    embed_allowing_blocks,
)
from .fake import FAKE_MODEL_ID, FakeEmbeddingClient, FakeModelClient
from .gateway import Classified, Failure, GatewayModelClient, classify, safechain_model
from .limiter import RateGate
from .settings import GatewaySettings

__all__ = [
    "FAKE_MODEL_ID",
    "ChatTurn",
    "Classified",
    "EmbeddingClient",
    "EmbeddingSettings",
    "Failure",
    "FakeEmbeddingClient",
    "FakeModelClient",
    "GatewayEmbeddingClient",
    "GatewayModelClient",
    "GatewaySettings",
    "ModelBlockedError",
    "ModelClient",
    "ModelConfigError",
    "ModelError",
    "ModelOutputInvalidError",
    "ModelRateLimitedError",
    "ModelRequest",
    "ModelResponse",
    "ModelStreamInterruptedError",
    "ModelTimeoutError",
    "ModelUsage",
    "PermanentModelError",
    "RateGate",
    "RetryableModelError",
    "canonical_hash",
    "classify",
    "embed_allowing_blocks",
    "safechain_model",
]
