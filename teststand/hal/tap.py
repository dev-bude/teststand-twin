"""Protocol tap: the single point every control-connection line passes through.

The tap turns each transmitted line, received line and client-side incident (timeout, retry,
resync) into a :class:`ProtocolEvent` and fans it out to subscribers (storage, WebSocket, logs).
The sequencer sets the current unit and step through :meth:`Tap.context`, so every event can be
traced back to the step that caused it.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

Direction = Literal["tx", "rx", "evt"]
Level = Literal["info", "warn", "error"]

log = logging.getLogger(__name__)

_unit_id: ContextVar[int | None] = ContextVar("unit_id", default=None)
_step_id: ContextVar[str | None] = ContextVar("step_id", default=None)


@dataclass(frozen=True)
class ProtocolEvent:
    ts: datetime
    sim_t: float | None
    dir: Direction
    device: str
    text: str
    latency_ms: float | None = None
    level: Level = "info"
    channel: str = "ctrl"
    unit_id: int | None = None
    step_id: str | None = None


Subscriber = Callable[[ProtocolEvent], None]


@dataclass
class Tap:
    _subscribers: list[Subscriber] = field(default_factory=list)

    def subscribe(self, cb: Subscriber) -> Callable[[], None]:
        self._subscribers.append(cb)

        def unsubscribe() -> None:
            with contextlib.suppress(ValueError):
                self._subscribers.remove(cb)

        return unsubscribe

    @staticmethod
    @contextlib.contextmanager
    def context(*, unit_id: int | None = None, step_id: str | None = None) -> Iterator[None]:
        """Tag all events emitted inside this block (per asyncio task) with unit and step."""
        t_unit = _unit_id.set(unit_id if unit_id is not None else _unit_id.get())
        t_step = _step_id.set(step_id if step_id is not None else _step_id.get())
        try:
            yield
        finally:
            _step_id.reset(t_step)
            _unit_id.reset(t_unit)

    def emit(
        self,
        dir: Direction,
        text: str,
        *,
        device: str,
        sim_t: float | None = None,
        latency_ms: float | None = None,
        level: Level = "info",
        channel: str = "ctrl",
    ) -> ProtocolEvent:
        ev = ProtocolEvent(
            ts=datetime.now(),
            sim_t=sim_t,
            dir=dir,
            device=device,
            text=text,
            latency_ms=latency_ms,
            level=level,
            channel=channel,
            unit_id=_unit_id.get(),
            step_id=_step_id.get(),
        )
        for cb in list(self._subscribers):
            try:
                cb(ev)
            except Exception:
                # A broken subscriber must never break instrument communication.
                log.exception("tap subscriber failed")
        return ev


def device_of(command: str) -> str:
    """Device name for a command line: the header prefix, or SIM for cell-level commands."""
    header = command.strip().split(" ", 1)[0].upper()
    prefix = header.split(":", 1)[0] if ":" in header else ""
    if prefix in ("", "SIM", "SYST", "TELE", "FAULT") or prefix.startswith("*"):
        return "SIM"
    return prefix
