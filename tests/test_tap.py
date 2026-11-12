from __future__ import annotations

import asyncio

from teststand.hal.tap import ProtocolEvent, Tap, device_of


def test_device_of() -> None:
    assert device_of("PSU1:VOLT 24") == "PSU1"
    assert device_of("dut:axis:pos?") == "DUT"
    assert device_of("PSU1:*IDN?") == "PSU1"
    assert device_of("*OPC? 5") == "SIM"
    assert device_of("SYST:ERR?") == "SIM"
    assert device_of("FAULT:SET X") == "SIM"


def test_context_tags_events_and_restores() -> None:
    tap = Tap()
    got: list[ProtocolEvent] = []
    tap.subscribe(got.append)
    tap.emit("tx", "a", device="X")
    with tap.context(unit_id=7, step_id="power_on"):
        tap.emit("tx", "b", device="X")
        with tap.context(step_id="home"):
            tap.emit("tx", "c", device="X")
        tap.emit("tx", "d", device="X")
    tap.emit("tx", "e", device="X")
    assert [(e.text, e.unit_id, e.step_id) for e in got] == [
        ("a", None, None),
        ("b", 7, "power_on"),
        ("c", 7, "home"),
        ("d", 7, "power_on"),
        ("e", None, None),
    ]


async def test_context_is_per_task() -> None:
    tap = Tap()
    got: list[ProtocolEvent] = []
    tap.subscribe(got.append)

    async def worker(unit: int) -> None:
        with tap.context(unit_id=unit):
            await asyncio.sleep(0.01)
            tap.emit("tx", str(unit), device="X")

    await asyncio.gather(worker(1), worker(2))
    assert {(e.text, e.unit_id) for e in got} == {("1", 1), ("2", 2)}


def test_broken_subscriber_does_not_break_others() -> None:
    tap = Tap()
    got: list[ProtocolEvent] = []

    def broken(_: ProtocolEvent) -> None:
        raise RuntimeError("boom")

    tap.subscribe(broken)
    unsubscribe = tap.subscribe(got.append)
    tap.emit("rx", "OK", device="PSU1")
    assert len(got) == 1
    unsubscribe()
    tap.emit("rx", "OK", device="PSU1")
    assert len(got) == 1
