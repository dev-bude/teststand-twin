from __future__ import annotations

import asyncio
import time

from teststand.hal.sim_process import SimProcess
from teststand.hal.station import Station
from teststand.hal.telemetry import TelemetryReader


async def test_frames_follow_the_motion(sim: SimProcess, station: Station) -> None:
    await station.psu.set_voltage(24.0)
    await station.psu.output(True)
    await station.axis.enable(True)
    await station.sim.realtime(1.0)
    await station.axis.home()

    reader = TelemetryReader(sim.host, sim.telemetry_port)
    frames = []
    t0 = time.perf_counter()

    async def collect() -> None:
        async for f in reader.frames():
            frames.append(f)
            if len(frames) == 25:
                return

    await asyncio.wait_for(collect(), 5.0)
    elapsed = time.perf_counter() - t0
    await reader.close()

    assert 25 / elapsed > 30  # ~50 Hz
    last = frames[-1]
    assert set(last) >= {"t", "axis", "psu", "faults"}
    assert last["axis"]["state"] == "HOMING"
    assert last["psu"]["out"] is True
    # Homing moves towards the switch: the encoder decreases.
    assert frames[-1]["axis"]["pos"] < frames[0]["axis"]["pos"]
    assert frames[-1]["t"] > frames[0]["t"]
