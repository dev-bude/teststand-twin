"""A tiny TCP fake of a bench power supply speaking the vendor dialect (see vendor_psu.py).

Used by tests and the demo to show a second driver behind the same HAL interface. It models a
resistive load so measurements react to the settings.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

IDN = "ACME,BENCH-PSU-3005,A1234,2.1"


@dataclass
class FakeVendorPsu:
    load_ohm: float = 68.0
    v_set: float = 0.0
    i_set: float = 1.0
    out: bool = False
    err: int = 0

    def _current(self) -> float:
        if not self.out:
            return 0.0
        return min(self.v_set / self.load_ohm, self.i_set)

    def _voltage(self) -> float:
        if not self.out:
            return 0.0
        return self._current() * self.load_ohm

    def handle(self, line: str) -> str | None:
        parts = line.strip().split()
        if not parts:
            return None
        cmd, args = parts[0].upper(), parts[1:]
        try:
            if cmd == "*IDN?":
                return IDN
            if cmd == "ERR?":
                code, self.err = self.err, 0
                return str(code)
            if cmd == "VOUT?":
                return f"{self._voltage():.2f}"
            if cmd == "IOUT?":
                return f"{self._current():.3f}"
            if cmd == "VSET" and len(args) == 1:
                v = float(args[0])
                if not 0.0 <= v <= 30.0:
                    self.err = 3
                else:
                    self.v_set = v
                return None
            if cmd == "ISET" and len(args) == 1:
                a = float(args[0])
                if not 0.0 <= a <= 5.0:
                    self.err = 3
                else:
                    self.i_set = a
                return None
            if cmd == "OUT" and args in (["0"], ["1"]):
                self.out = args[0] == "1"
                return None
        except ValueError:
            pass
        self.err = 1
        return None

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while line := await reader.readline():
                reply = self.handle(line.decode("ascii", errors="replace"))
                if reply is not None:
                    writer.write((reply + "\n").encode("ascii"))
                    await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            writer.close()

    async def serve(self, host: str = "127.0.0.1", port: int = 0) -> asyncio.Server:
        return await asyncio.start_server(self._client, host, port)
