"""HAL drivers through a Station against a live simulator."""

from __future__ import annotations

import asyncio

import pytest

from teststand.hal.interfaces import AxisState
from teststand.hal.station import Station
from teststand.hal.tap import ProtocolEvent, Tap


async def power_and_home(st: Station) -> None:
    await st.psu.set_voltage(24.0)
    await st.psu.set_current_limit(2.0)
    await st.psu.output(True)
    await st.axis.enable(True)
    await st.axis.home()
    assert await st.axis.wait(10.0)


async def test_identify(station: Station) -> None:
    ids = await station.identify()
    assert ids["PSU"].startswith("TESTSTAND,SIM-PSU1,")
    assert ids["LOAD"].startswith("TESTSTAND,SIM-LOAD1,")


async def test_si_units_at_the_boundary(station: Station) -> None:
    await power_and_home(station)
    assert await station.psu.measure_current() == pytest.approx(0.35, abs=0.01)
    assert await station.dmm.measure(2) == pytest.approx(0.035, abs=0.001)
    assert await station.dmm.measure(3) == pytest.approx(0.25, abs=0.02)  # 10 mV/degC
    await station.axis.move_abs(0.120)
    assert await station.axis.wait(5.0)
    await station.sim.wait(0.3)
    assert await station.axis.position() == pytest.approx(0.120, abs=5e-6)
    assert await station.ref.position() == pytest.approx(0.120, abs=15e-6)
    assert await station.axis.state() is AxisState.IDLE


async def test_fault_injection_and_error_queue(station: Station) -> None:
    await power_and_home(station)
    await station.sim.set_fault("PSU_DROPOUT")
    await station.sim.wait(0.3)
    assert await station.axis.state() is AxisState.DISABLED
    assert (22, "DUT supply undervoltage, drive disabled") in await station.sim.errors()
    assert await station.sim.faults() == []


async def test_emergency_stop_on_safety_connection_while_ctrl_waits(station: Station) -> None:
    await power_and_home(station)
    await station.sim.realtime(1.0)
    await station.axis.move_abs(0.190)

    async def stop_soon() -> list[str]:
        await asyncio.sleep(0.2)
        return await station.emergency_stop()

    done, failed = await asyncio.gather(station.axis.wait(30.0), stop_soon())
    assert done  # *OPC? returns as soon as the drive stops
    assert failed == []
    assert await station.axis.state() is AxisState.DISABLED
    assert await station.psu.measure_voltage() == 0.0


async def test_events_carry_unit_and_step(
    station: Station, tap_events: tuple[Tap, list[ProtocolEvent]]
) -> None:
    tap, events = tap_events
    events.clear()
    with tap.context(unit_id=417, step_id="identify"):
        await station.psu.idn()
    assert {(e.unit_id, e.step_id) for e in events} == {(417, "identify")}
    assert {e.channel for e in events} == {"ctrl"}
