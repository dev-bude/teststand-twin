"""Reader for the simulator telemetry stream (JSON lines)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

log = logging.getLogger(__name__)

Frame = dict[str, Any]


class TelemetryReader:
    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None

    async def connect(self) -> None:
        self._reader, self._writer = await asyncio.open_connection(self.host, self.port)

    async def close(self) -> None:
        if self._writer is not None:
            self._writer.close()
            with contextlib.suppress(ConnectionError, OSError):
                await self._writer.wait_closed()
            self._writer = self._reader = None

    async def frames(self) -> AsyncIterator[Frame]:
        if self._reader is None:
            await self.connect()
        assert self._reader is not None
        while True:
            line = await self._reader.readline()
            if not line:
                return
            try:
                frame = json.loads(line)
            except json.JSONDecodeError:
                log.warning("bad telemetry line: %r", line[:80])
                continue
            if isinstance(frame, dict):
                yield frame
