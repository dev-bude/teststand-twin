"""ScpiClient against a live simulator: tap coverage, timestamps, errors, retry policy."""

from __future__ import annotations

import asyncio

import pytest

from teststand.hal.scpi_client import CommError, InstrumentError, ScpiClient
from teststand.hal.sim_process import SimProcess
from teststand.hal.tap import ProtocolEvent, Tap


@pytest.fixture
async def client(sim: SimProcess, tap_events: tuple[Tap, list[ProtocolEvent]]) -> ScpiClient:
    c = ScpiClient(sim.host, sim.control_port, tap=tap_events[0], timeout=0.5)
    await c.connect()
    return c


async def test_every_line_passes_the_tap(
    client: ScpiClient, tap_events: tuple[Tap, list[ProtocolEvent]]
) -> None:
    _, events = tap_events
    events.clear()
    await client.write("PSU1:VOLT 24")
    v = await client.query_float("PSU1:VOLT?")
    assert v == 24.0
    with pytest.raises(InstrumentError):
        await client.write("PSU1:VOLT 99")
    lines = [(e.dir, e.device, e.text, e.level) for e in events]
    assert lines == [
        ("tx", "PSU1", "PSU1:VOLT 24", "info"),
        ("rx", "PSU1", "OK", "info"),
        ("tx", "PSU1", "PSU1:VOLT?", "info"),
        ("rx", "PSU1", "24.000", "info"),
        ("tx", "PSU1", "PSU1:VOLT 99", "info"),
        ("rx", "PSU1", "ERR 3 voltage out of range", "error"),
    ]
    rx = [e for e in events if e.dir == "rx"]
    assert all(e.latency_ms is not None and e.latency_ms >= 0 for e in rx)
    assert all(e.sim_t == 0.0 for e in rx)


async def test_sim_time_comes_from_response_timestamps(client: ScpiClient) -> None:
    await client.write("SIM:WAIT 1.25")
    assert client.last_sim_t == pytest.approx(1.25)
    assert await client.query_float("SIM:TIME?") == pytest.approx(1.25)


async def test_instrument_error_carries_code(client: ScpiClient) -> None:
    with pytest.raises(InstrumentError) as e:
        await client.write("DUT:AXIS:ENABLE ON")
    assert e.value.code == 19


async def test_query_retried_after_garbage(
    client: ScpiClient, tap_events: tuple[Tap, list[ProtocolEvent]]
) -> None:
    _, events = tap_events
    await client.write("FAULT:SET COMM_GARBAGE")
    events.clear()
    assert await client.query_float("SIM:TIME?") == 0.0
    assert any(e.dir == "evt" and "retry 1" in e.text for e in events)
    assert any(e.dir == "evt" and e.text == "resynchronised" for e in events)


async def test_query_retried_after_timeout(client: ScpiClient) -> None:
    await client.write("FAULT:SET COMM_TIMEOUT")
    assert (await client.query_text("*IDN?")).startswith("TESTSTAND,SIM-CELL")


async def test_setting_is_not_retried_blindly(client: ScpiClient) -> None:
    await client.write("FAULT:SET COMM_TIMEOUT")
    with pytest.raises(CommError) as e:
        await client.write("PSU1:VOLT 12")
    assert e.value.maybe_executed
    # It did execute; the caller verifies by querying, and the connection is in sync again.
    assert await client.query_float("PSU1:VOLT?") == 12.0


async def test_late_reply_is_discarded_by_resync(client: ScpiClient) -> None:
    # Reply arrives after the client timeout; it must not be taken as the next answer.
    await client.write("FAULT:SET COMM_DELAY 700", timeout=1.5)  # delays its own reply too
    with pytest.raises(CommError):
        await client.write("PSU1:VOLT 5")
    await client.write("FAULT:CLEAR COMM_DELAY", timeout=1.5)
    assert await client.query_float("PSU1:VOLT?") == 5.0
    assert (await client.query_text("SIM:MODE?")) == "LOCKSTEP"


async def test_cancelled_exchange_is_resynced(
    client: ScpiClient, tap_events: tuple[Tap, list[ProtocolEvent]]
) -> None:
    # A step timeout cancels a query after it was sent; its reply arrives later.
    await client.write("FAULT:SET COMM_DELAY 300", timeout=1.5)
    task = asyncio.create_task(client.query_text("PSU1:VOLT?"))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await client.write("FAULT:CLEAR COMM_DELAY", timeout=3.0)
    assert await client.query_text("SIM:MODE?") == "LOCKSTEP"
    assert any("interrupted" in e.text for e in tap_events[1] if e.dir == "evt")


async def test_query_gives_up_after_retries(sim: SimProcess) -> None:
    c = ScpiClient(sim.host, sim.control_port, tap=Tap(), timeout=0.2, retries=1)
    await c.connect()
    await c.write("FAULT:SET COMM_DELAY 2000", timeout=3.0)
    with pytest.raises(CommError):
        await c.query_text("SIM:TIME?")
    await c.close()
