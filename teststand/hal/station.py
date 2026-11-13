"""Station: the set of HAL devices a sequence runs against, built from configuration.

Two control connections go to the simulator: ``ctrl`` for normal traffic and ``safety`` for the
emergency path, so a stop can be sent while ``ctrl`` is blocked waiting in ``*OPC?``.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from teststand.hal.interfaces import (
    Fixture,
    LinearAxis,
    LoadCell,
    Multimeter,
    PowerSupply,
    ReferenceSensor,
    Robot,
    Scanner,
)
from teststand.hal.scpi_client import ScpiClient
from teststand.hal.sim_driver import (
    SimControl,
    SimFixture,
    SimLinearAxis,
    SimLoadCell,
    SimMultimeter,
    SimPowerSupply,
    SimReferenceSensor,
    SimRobot,
    SimScanner,
)
from teststand.hal.tap import Tap
from teststand.hal.vendor_psu import VendorPowerSupply

log = logging.getLogger(__name__)


@dataclass
class Station:
    tap: Tap
    psu: PowerSupply
    dmm: Multimeter
    axis: LinearAxis
    ref: ReferenceSensor
    load: LoadCell
    robot: Robot
    fixture: Fixture
    scanner: Scanner
    sim: SimControl
    safety: ScpiClient
    clients: list[ScpiClient] = field(default_factory=list)

    async def emergency_stop(self) -> list[str]:
        """Stop the robot, disable the drive, switch the supply off (safety connection).

        Each action is attempted even if an earlier one fails; returns what failed.
        """
        failed: list[str] = []
        for command in ("ROBOT1:ABORT", "DUT:AXIS:ENABLE OFF", "PSU1:OUTP OFF"):
            try:
                await self.safety.write(command)
            except Exception as e:
                log.error("emergency stop: %s failed: %s", command, e)
                failed.append(f"{command}: {e}")
        return failed

    async def wait_idle(self, timeout_s: float = 30.0) -> bool:
        """Wait until no operation is pending (used before retrying an interrupted step)."""
        return await self.sim.c.opc(timeout_s)  # all devices

    async def identify(self) -> dict[str, str]:
        return {
            "PSU": await self.psu.idn(),
            "DMM": await self.dmm.idn(),
            "AXIS": await self.axis.idn(),
            "REF": await self.ref.idn(),
            "LOAD": await self.load.idn(),
            "ROBOT": await self.robot.idn(),
            "FIXTURE": await self.fixture.idn(),
            "SCANNER": await self.scanner.idn(),
        }

    async def close(self) -> None:
        for c in self.clients:
            await c.close()


async def connect_station(
    host: str,
    port: int,
    *,
    tap: Tap | None = None,
    psu: Mapping[str, Any] | None = None,
    timeout: float = 2.0,
) -> Station:
    """Connect to a simulator. ``psu`` selects the power-supply driver:

    ``{"driver": "sim"}`` (default) or ``{"driver": "vendor", "host": ..., "port": ...}``.
    """
    tap = tap or Tap()
    ctrl = ScpiClient(host, port, tap=tap, channel="ctrl", timeout=timeout)
    safety = ScpiClient(host, port, tap=tap, channel="safety", timeout=timeout)
    clients = [ctrl, safety]
    await ctrl.connect()
    await safety.connect()

    psu_cfg = dict(psu or {"driver": "sim"})
    power: PowerSupply
    if psu_cfg.get("driver", "sim") == "sim":
        power = SimPowerSupply(ctrl)
    elif psu_cfg["driver"] == "vendor":
        vendor = ScpiClient(
            psu_cfg.get("host", host),
            int(psu_cfg["port"]),
            tap=tap,
            channel="psu",
            timeout=timeout,
            timestamps=False,
            idn_prefix="ACME,",
            device="PSU1",
        )
        await vendor.connect()
        clients.append(vendor)
        power = VendorPowerSupply(vendor)
    else:
        raise ValueError(f"unknown psu driver {psu_cfg['driver']!r}")

    return Station(
        tap=tap,
        psu=power,
        dmm=SimMultimeter(ctrl),
        axis=SimLinearAxis(ctrl),
        ref=SimReferenceSensor(ctrl),
        load=SimLoadCell(ctrl),
        robot=SimRobot(ctrl),
        fixture=SimFixture(ctrl),
        scanner=SimScanner(ctrl),
        sim=SimControl(ctrl),
        safety=safety,
        clients=clients,
    )
