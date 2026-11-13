"""Low-level line client for SCPI-like instruments over TCP.

Retry policy (SPEC 14.3):

* **Queries** have no side effects. On a timeout or a malformed reply the client resynchronises
  the connection and sends the query again, up to ``retries`` times.
* **Setting and motion commands** are never re-sent blindly: re-sending ``MOVE`` or ``PICK`` after a
  lost reply could execute it twice. The client resynchronises and raises :class:`CommError` with
  ``maybe_executed=True``; the caller checks the device state before deciding what to do.

Resynchronisation sends ``*IDN?`` and discards lines until the identification reply arrives, so a
late reply to the failed command can never be mistaken for the answer to the next one.

Every transmitted and received line goes through the :class:`~teststand.hal.tap.Tap`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypeVar

from teststand.hal.tap import Level, Tap, device_of

log = logging.getLogger(__name__)

T = TypeVar("T")

TIMEOUT_CODE = 30


class InstrumentError(Exception):
    """The instrument answered ``ERR <code> <message>``."""

    def __init__(self, code: int, message: str, command: str) -> None:
        super().__init__(f"ERR {code} {message} (after '{command}')")
        self.code = code
        self.message = message
        self.command = command


class CommError(Exception):
    """No usable reply: timeout, malformed line or lost connection."""

    def __init__(self, message: str, command: str, *, maybe_executed: bool = False) -> None:
        super().__init__(f"{message} (after '{command}')")
        self.code = TIMEOUT_CODE
        self.command = command
        self.maybe_executed = maybe_executed


class MalformedReply(Exception):
    pass


@dataclass(frozen=True)
class Reply:
    text: str
    sim_t: float | None
    latency_ms: float


def parse_float(text: str) -> float:
    try:
        return float(text)
    except ValueError as e:
        raise MalformedReply(f"not a number: {text!r}") from e


class ScpiClient:
    def __init__(
        self,
        host: str,
        port: int,
        *,
        tap: Tap,
        channel: str = "ctrl",
        timeout: float = 2.0,
        retries: int = 2,
        timestamps: bool = True,
        idn_prefix: str = "TESTSTAND,",
        device: str | None = None,
    ) -> None:
        self.host = host
        self.device = device
        self.port = port
        self.tap = tap
        self.channel = channel
        self.timeout = timeout
        self.retries = retries
        self.timestamps = timestamps
        self.idn_prefix = idn_prefix
        self.last_sim_t: float | None = None
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()
        self._dirty = False

    # ---- connection -------------------------------------------------------------------------

    async def connect(self) -> None:
        self._reader, self._writer = await asyncio.open_connection(self.host, self.port)
        self._event(f"connected to {self.host}:{self.port}")
        if self.timestamps:
            await self.write("SYST:TSTAMP ON", idempotent=True)

    async def close(self) -> None:
        if self._writer is not None:
            self._writer.close()
            with contextlib.suppress(ConnectionError, OSError):
                await self._writer.wait_closed()
            self._writer = None
            self._reader = None

    async def __aenter__(self) -> ScpiClient:
        await self.connect()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.close()

    # ---- public API ---------------------------------------------------------------------------

    async def write(
        self, command: str, timeout: float | None = None, *, idempotent: bool = False
    ) -> None:
        """Send a setting/motion command and expect ``OK``.

        ``idempotent=True`` marks an absolute setting (``VOLT 24``, ``OUTP ON``) that leaves the
        same state however often it is executed; it is resent after a resync like a query.
        Anything else (motion, handling) is never resent: the caller gets ``CommError`` with
        ``maybe_executed=True`` and must check the device state.
        """
        async with self._lock:
            attempts = self.retries + 1 if idempotent else 1
            for attempt in range(1, attempts + 1):
                try:
                    reply = await self._transact(command, timeout)
                    text = reply.text
                    if text == "OK":
                        return
                    self._raise_if_error(text, command)
                    raise MalformedReply(f"expected OK, got {text!r}")
                except (TimeoutError, MalformedReply) as e:
                    last = attempt == attempts
                    what = (
                        "not idempotent, not resent"
                        if not idempotent
                        else (
                            "giving up" if last else f"idempotent, resend {attempt}/{self.retries}"
                        )
                    )
                    self._event(
                        f"{type(e).__name__}: {e or 'timeout'}; {what}",
                        level="error" if last else "warn",
                        cmd=command,
                    )
                    await self._resync()
                    if last:
                        raise CommError(str(e) or "timeout", command, maybe_executed=True) from e

    async def exchange(self, command: str, timeout: float | None = None) -> Reply:
        """One raw line out, one line back, nothing interpreted (operator console).

        ``ERR`` replies are returned as text, not raised. A timeout resynchronises the
        connection and is raised as ``CommError``.
        """
        async with self._lock:
            try:
                return await self._transact(command, timeout)
            except (TimeoutError, MalformedReply) as e:
                await self._resync()
                raise CommError(str(e) or "timeout", command, maybe_executed=True) from e

    async def send(self, command: str) -> None:
        """Send a line that produces no reply (dialects with silent setters)."""
        async with self._lock:
            if self._writer is None:
                raise CommError("not connected", command)
            self.tap.emit(
                "tx",
                command,
                device=self._dev(command),
                sim_t=self.last_sim_t,
                channel=self.channel,
            )
            self._writer.write((command + "\n").encode("ascii"))
            await self._writer.drain()

    async def query(
        self,
        command: str,
        parse: Callable[[str], T],
        timeout: float | None = None,
    ) -> T:
        """Send a query and parse the reply; retried after resync on timeout or garbage."""
        async with self._lock:
            last: Exception | None = None
            for attempt in range(self.retries + 1):
                try:
                    reply = await self._transact(command, timeout)
                    self._raise_if_error(reply.text, command)
                    return parse(reply.text)
                except (TimeoutError, MalformedReply) as e:
                    last = e
                    self._event(
                        f"{type(e).__name__}: {e or 'timeout'}; retry {attempt + 1}/{self.retries}",
                        level="warn",
                        cmd=command,
                    )
                    await self._resync()
            raise CommError(f"no valid reply after {self.retries + 1} attempts: {last}", command)

    async def query_text(self, command: str, timeout: float | None = None) -> str:
        return await self.query(command, str, timeout)

    async def query_float(self, command: str, timeout: float | None = None) -> float:
        return await self.query(command, parse_float, timeout)

    async def opc(
        self, timeout_s: float, wall_timeout: float | None = None, device: str | None = None
    ) -> bool:
        """``*OPC? <timeout>`` (all operations) or ``<device>:OPC? <timeout>`` (that device only):
        True when finished within ``timeout_s`` simulation time."""

        def parse(text: str) -> bool:
            if text not in ("0", "1"):
                raise MalformedReply(f"expected 0|1, got {text!r}")
            return text == "1"

        wall = wall_timeout if wall_timeout is not None else timeout_s + self.timeout
        head = f"{device}:OPC?" if device else "*OPC?"
        return await self.query(f"{head} {timeout_s:g}", parse, wall)

    # ---- internals ----------------------------------------------------------------------------

    async def _transact(self, command: str, timeout: float | None) -> Reply:
        if self._reader is None or self._writer is None:
            raise CommError("not connected", command)
        if self._dirty:
            # A previous exchange was cancelled after sending; its reply may still be in flight.
            self._event("previous exchange interrupted, resync", level="warn", cmd=command)
            await self._resync()
        device = self._dev(command)
        self.tap.emit("tx", command, device=device, sim_t=self.last_sim_t, channel=self.channel)
        t0 = time.perf_counter()
        try:
            self._dirty = True
            self._writer.write((command + "\n").encode("ascii"))
            await self._writer.drain()
            raw = await asyncio.wait_for(self._reader.readline(), timeout or self.timeout)
            self._dirty = False
        except TimeoutError:
            self._event("timeout", level="error", cmd=command)
            raise
        except (ConnectionError, OSError) as e:
            raise CommError(f"connection lost: {e}", command, maybe_executed=True) from e
        if not raw:
            raise CommError("connection closed by instrument", command, maybe_executed=True)
        latency = (time.perf_counter() - t0) * 1000.0
        line = raw.decode("ascii", errors="replace").rstrip("\r\n")
        try:
            text, sim_t = self._split_timestamp(line)
        except MalformedReply:
            self.tap.emit(
                "rx",
                line,
                device=device,
                sim_t=self.last_sim_t,
                latency_ms=latency,
                level="error",
                channel=self.channel,
            )
            raise
        if sim_t is not None:
            self.last_sim_t = sim_t
        level: Level = "error" if text.startswith("ERR") else "info"
        self.tap.emit(
            "rx",
            text,
            device=device,
            sim_t=sim_t,
            latency_ms=latency,
            level=level,
            channel=self.channel,
        )
        return Reply(text, sim_t, latency)

    def _split_timestamp(self, line: str) -> tuple[str, float | None]:
        if not self.timestamps or not line.startswith("@"):
            if self.timestamps and not line.startswith("@"):
                # Timestamps are on: a line without one is not a valid reply.
                raise MalformedReply(f"missing timestamp: {line!r}")
            return line, None
        stamp, _, text = line[1:].partition(" ")
        try:
            return text, float(stamp)
        except ValueError as e:
            raise MalformedReply(f"bad timestamp: {line!r}") from e

    @staticmethod
    def _raise_if_error(text: str, command: str) -> None:
        # "ERR <code> ..." only: a value such as the robot state "ERROR" is not an error reply.
        if not text.startswith("ERR "):
            return
        parts = text.split(" ", 2)
        try:
            code = int(parts[1])
        except (IndexError, ValueError) as e:
            raise MalformedReply(f"bad error line: {text!r}") from e
        raise InstrumentError(code, parts[2] if len(parts) > 2 else "", command)

    async def _resync(self) -> None:
        """Discard stale lines until the reply to a fresh ``*IDN?`` shows up."""
        assert self._reader is not None and self._writer is not None
        self._dirty = True  # stays set if the resync itself is interrupted
        self._writer.write(b"*IDN?\n")
        await self._writer.drain()
        self.tap.emit(
            "tx", "*IDN?", device=self._dev("*IDN?"), sim_t=self.last_sim_t, channel=self.channel
        )
        deadline = time.perf_counter() + 4 * self.timeout
        while time.perf_counter() < deadline:
            try:
                raw = await asyncio.wait_for(
                    self._reader.readline(), max(0.01, deadline - time.perf_counter())
                )
            except TimeoutError:
                break
            if not raw:
                break
            line = raw.decode("ascii", errors="replace").rstrip("\r\n")
            text = line.split(" ", 1)[1] if line.startswith("@") and " " in line else line
            if text.startswith(self.idn_prefix):
                self.tap.emit("rx", text, device=self._dev("*IDN?"), channel=self.channel)
                self._event("resynchronised")
                self._dirty = False
                return
            self.tap.emit("rx", line, device=self._dev("*IDN?"), level="warn", channel=self.channel)
            self._event(f"discarded stale line {line!r}", level="warn")
        self._event("resync failed", level="error")
        raise CommError("resync failed", "*IDN?")

    def _dev(self, command: str) -> str:
        """Device a line belongs to: fixed per client, or derived from the command header."""
        return self.device or device_of(command)

    def _event(self, text: str, *, level: Level = "info", cmd: str | None = None) -> None:
        self.tap.emit(
            "evt",
            text,
            device=self._dev(cmd) if cmd else (self.device or "CLIENT"),
            sim_t=self.last_sim_t,
            level=level,
            channel=self.channel,
        )
        log.debug("%s: %s", self.channel, text)
