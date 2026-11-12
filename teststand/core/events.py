"""Event bus between the sequencer and its consumers (storage, CLI, WebSocket).

Events are plain JSON-serialisable dicts with a ``type`` key: ``state``, ``step``, ``unit``,
``log`` (from the protocol tap) and later ``telemetry`` and ``batch_progress``.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

Event = dict[str, Any]


class EventBus:
    def __init__(self) -> None:
        self._handlers: list[Callable[[Event], None]] = []
        self._queues: list[asyncio.Queue[Event]] = []

    def subscribe(self, handler: Callable[[Event], None]) -> Callable[[], None]:
        self._handlers.append(handler)

        def unsubscribe() -> None:
            with contextlib.suppress(ValueError):
                self._handlers.remove(handler)

        return unsubscribe

    def queue(self, maxsize: int = 10_000) -> asyncio.Queue[Event]:
        """An async consumer (e.g. a WebSocket). When it falls behind, its oldest events drop."""
        q: asyncio.Queue[Event] = asyncio.Queue(maxsize)
        self._queues.append(q)
        return q

    def remove_queue(self, q: asyncio.Queue[Event]) -> None:
        with contextlib.suppress(ValueError):
            self._queues.remove(q)

    def publish(self, event: Event) -> None:
        for h in list(self._handlers):
            try:
                h(event)
            except Exception:
                log.exception("event handler failed for %s", event.get("type"))
        for q in self._queues:
            if q.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            q.put_nowait(event)
