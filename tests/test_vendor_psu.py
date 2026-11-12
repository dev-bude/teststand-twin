"""B9: a second PSU driver behind the same interface, selected by station configuration."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest

from teststand.hal.fake_vendor_psu import FakeVendorPsu
from teststand.hal.interfaces import PowerSupply
from teststand.hal.scpi_client import InstrumentError
from teststand.hal.sim_process import SimProcess
from teststand.hal.station import connect_station
from teststand.hal.tap import ProtocolEvent, Tap


@pytest.fixture
async def vendor_port() -> AsyncIterator[int]:
    server = await FakeVendorPsu(load_ohm=68.0).serve()
    port = server.sockets[0].getsockname()[1]
    yield int(port)
    server.close()
    await server.wait_closed()


async def check_supply(psu: PowerSupply, volts: float) -> tuple[float, float]:
    """Driver-agnostic logic, as a test step would use it."""
    await psu.set_voltage(volts)
    await psu.set_current_limit(2.0)
    await psu.output(True)
    v, i = await psu.measure_voltage(), await psu.measure_current()
    await psu.output(False)
    return v, i


@pytest.mark.parametrize("driver", ["sim", "vendor"])
async def test_same_logic_with_either_driver(
    sim: SimProcess,
    vendor_port: int,
    tap_events: tuple[Tap, list[ProtocolEvent]],
    driver: str,
) -> None:
    tap, events = tap_events
    cfg = {"driver": driver, "port": vendor_port}
    st = await connect_station(sim.host, sim.control_port, tap=tap, psu=cfg)
    try:
        v, i = await check_supply(st.psu, 24.0)
        assert v == pytest.approx(24.0, abs=0.1)
        assert i > 0.3
        psu_lines = [e.text for e in events if e.device == "PSU1" and e.dir == "tx"]
        if driver == "vendor":
            assert (await st.psu.idn()).startswith("ACME,")
            assert "VSET 24.00" in psu_lines and "VOUT?" in psu_lines
        else:
            assert "PSU1:VOLT 24.000" in psu_lines
    finally:
        await st.close()


async def test_vendor_rejection_is_reported(sim: SimProcess, vendor_port: int) -> None:
    st = await connect_station(
        sim.host, sim.control_port, psu={"driver": "vendor", "port": vendor_port}
    )
    try:
        with pytest.raises(InstrumentError) as e:
            await st.psu.set_voltage(48.0)  # above the 30 V range of this model
        assert e.value.code == 3
    finally:
        await st.close()


def test_unknown_driver_is_rejected(sim: SimProcess) -> None:
    with pytest.raises(ValueError):
        asyncio.run(connect_station(sim.host, sim.control_port, psu={"driver": "gpib"}))
