from __future__ import annotations

from collections.abc import AsyncIterator, Iterator

import pytest

from teststand.hal.sim_process import SimProcess, find_simulator
from teststand.hal.station import Station, connect_station
from teststand.hal.tap import ProtocolEvent, Tap


def _simulator_available() -> bool:
    try:
        find_simulator()
    except FileNotFoundError:
        return False
    return True


requires_sim = pytest.mark.skipif(not _simulator_available(), reason="teststand-sim not built")


@pytest.fixture
def sim() -> Iterator[SimProcess]:
    """A fresh simulator process in LOCKSTEP mode on free ports."""
    if not _simulator_available():
        pytest.skip("teststand-sim not built")
    with SimProcess(mode="lockstep") as proc:
        yield proc


@pytest.fixture
def tap_events() -> tuple[Tap, list[ProtocolEvent]]:
    tap = Tap()
    events: list[ProtocolEvent] = []
    tap.subscribe(events.append)
    return tap, events


@pytest.fixture
async def station(
    sim: SimProcess, tap_events: tuple[Tap, list[ProtocolEvent]]
) -> AsyncIterator[Station]:
    st = await connect_station(sim.host, sim.control_port, tap=tap_events[0], timeout=1.0)
    yield st
    await st.close()
