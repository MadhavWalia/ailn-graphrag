"""Blocking wrappers over the Python API, for notebooks and scripts.

LightRAG's storages and AILN's gateway clients belong to the event loop that opened them, and a
notebook already runs a loop of its own, so ``GraphRAG`` here runs one private loop in a daemon
thread and hands every call to it. Methods mirror the async API one to one; ``answer_stream``
becomes a plain generator.

    from ailn_graphrag.sync import GraphRAG

    with GraphRAG.from_env() as rag:
        store = rag.store("chc", create=True)
        run = store.ingest_paths(["./docs"])
        print(store.answer("how do I dispute a charge?").text)
"""

from __future__ import annotations

import asyncio
import inspect
import threading
from collections.abc import Coroutine, Iterator
from typing import Any, Self

from . import api
from .config import Settings, load_settings


class _Loop:
    """One event loop in a daemon thread; ``run`` blocks until a coroutine is done there."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self.loop.run_forever, name="ailn-graphrag-loop", daemon=True)
        self._thread.start()

    def run(self, coro: Coroutine[Any, Any, Any]) -> Any:
        if self.loop.is_closed():
            coro.close()
            raise RuntimeError("this GraphRAG is closed; open a new one")
        if threading.current_thread() is self._thread:
            coro.close()  # never started: close it so nothing is left un-awaited
            raise RuntimeError("a sync call from inside the AILN loop would deadlock; use the async API there")
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result()

    def iterate(self, agen: Any) -> Iterator[Any]:
        try:
            while True:
                try:
                    yield self.run(agen.__anext__())
                except StopAsyncIteration:
                    return
        finally:
            self.run(agen.aclose())

    def close(self) -> None:
        if self.loop.is_closed():
            return
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout=10)
        self.loop.close()


class _Sync:
    """Mirrors an async object: coroutine methods block, async generators become generators, and
    ``Store`` and its ``documents``, ``graph``, ``aliases``, ``resolution`` and ``legend`` come back
    wrapped too."""

    def __init__(self, target: Any, loop: _Loop) -> None:
        self._target = target
        self._loop = loop

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._target, name)
        if inspect.iscoroutinefunction(value):

            def call(*args: Any, **kwargs: Any) -> Any:
                return _wrap(self._loop.run(value(*args, **kwargs)), self._loop)

            call.__doc__ = value.__doc__
            return call
        if inspect.isasyncgenfunction(value):

            def stream(*args: Any, **kwargs: Any) -> Iterator[Any]:
                return self._loop.iterate(value(*args, **kwargs))

            stream.__doc__ = value.__doc__
            return stream
        return _wrap(value, self._loop)

    def __repr__(self) -> str:
        return f"sync {self._target!r}"


def _wrap(value: Any, loop: _Loop) -> Any:
    if isinstance(
        value,
        api.Store | api.StoreDocuments | api.StoreGraph | api.StoreAliases | api.StoreResolution | api.StoreLegend,
    ):
        return _Sync(value, loop)
    return value


class GraphRAG(_Sync):
    """Blocking ``ailn_graphrag.GraphRAG``. Use as ``with``, or call ``close()``."""

    def __init__(self, settings: Settings, **kwargs: Any) -> None:
        super().__init__(api.GraphRAG(settings, **kwargs), _Loop())

    @classmethod
    def from_env(cls, **kwargs: Any) -> GraphRAG:
        """Settings from the environment, ``ailn.toml`` and the defaults."""
        return cls(load_settings(), **kwargs)

    def open(self) -> GraphRAG:
        """Connect and start the services. ``with`` calls it."""
        self._loop.run(self._target.open())
        return self

    def close(self) -> None:
        """Finish every store and stop the event loop."""
        try:
            self._loop.run(self._target.close())
        finally:
            self._loop.close()

    def __enter__(self) -> Self:
        return self.open()

    def __exit__(self, *exc: object) -> None:
        self.close()


__all__ = ["GraphRAG"]
