"""The current ingest run, carried in a context variable (P2, LDR-0031).

LightRAG runs model calls on worker tasks but copies the caller's context into them (LD-18), so a
run set around an ingest is visible inside every model and embedding call it causes. The run
collects gateway blocks: blocked chat prompts wait in memory until the extraction hook names their
chunk, and blocked embedding texts are kept as SHA-256 only. Nothing here is written to disk; the
ingest (C01) persists ``RunState.blocks`` to ``ailn.block``.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Literal


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Block:
    """One gateway block, as written to ``ailn.block``. Never text: a hash, and ids once known."""

    kind: Literal["chat", "embedding"]
    chunk_sha256: str
    chunk_id: str | None = None
    doc_id: str | None = None


@dataclass
class RunState:
    run_id: str
    blocks: list[Block] = field(default_factory=list)
    # Blocked chat prompts not yet tied to a chunk. Held only for the run, in memory.
    pending_prompts: list[str] = field(default_factory=list)

    def chat_blocked(self, prompt: str) -> None:
        self.pending_prompts.append(prompt)

    def embedding_blocked(self, text: str) -> None:
        self.blocks.append(Block("embedding", sha256_hex(text)))

    def claim_chat_block(self, chunk_key: str, chunk_text: str) -> int:
        """Record a block for this chunk for every blocked prompt of this run that held
        ``chunk_text`` (its first extraction call, a gleaning call), and forget those prompts.
        Called by the extraction hook once per chunk; returns how many were claimed."""
        if not chunk_text:
            return 0
        matched = [prompt for prompt in self.pending_prompts if chunk_text in prompt]
        if not matched:
            return 0
        self.pending_prompts = [prompt for prompt in self.pending_prompts if chunk_text not in prompt]
        doc_id, chunk_hash = doc_id_of_chunk(chunk_key), sha256_hex(chunk_text)
        self.blocks.extend(Block("chat", chunk_hash, chunk_key, doc_id) for _ in matched)
        return len(matched)

    def finish(self) -> list[Block]:
        """At the end of the run: blocked prompts no chunk claimed (a description summary, say)
        become blocks of their own, kept as a hash only; the prompts are forgotten."""
        self.blocks.extend(Block("chat", sha256_hex(prompt)) for prompt in self.pending_prompts)
        self.pending_prompts.clear()
        return self.blocks


def doc_id_of_chunk(chunk_key: str) -> str | None:
    """LightRAG's chunk ids are ``<doc id>-chunk-NNN`` (seen in the M1 spike)."""
    doc_id, sep, _ = chunk_key.rpartition("-chunk-")
    return doc_id if sep else None


CURRENT_RUN: ContextVar[RunState | None] = ContextVar("ailn_current_run", default=None)


def current_run() -> RunState | None:
    return CURRENT_RUN.get()


@contextmanager
def run_scope(run_id: str) -> Iterator[RunState]:
    """Make ``run_id`` the current run for everything awaited inside the block."""
    state = RunState(run_id)
    token = CURRENT_RUN.set(state)
    try:
        yield state
    finally:
        CURRENT_RUN.reset(token)
