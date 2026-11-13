"""Material flow of the cell: tray → fixture → scanner → (test) → PASS/FAIL bin.

Plugs into :meth:`Sequencer.run_unit` as the ``load`` / ``scan`` / ``unload`` hooks. Every
motion is followed by a state check, so a collision or a clamp fault becomes a
:class:`HandlingError` with the device's error code, which the sequencer turns into an ERROR
verdict and the emergency path.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from teststand.core.limits import Verdict
from teststand.hal.interfaces import FixtureState, RobotState
from teststand.hal.scpi_client import InstrumentError
from teststand.hal.station import Station

log = logging.getLogger(__name__)


class HandlingError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"ERR {code} {message}")
        self.code = code


@dataclass
class CellHandling:
    station: Station
    slot: int = 1
    motion_timeout_s: float = 30.0
    scan_retries: int = 2

    async def _robot(self, action: str, where: str = "") -> None:
        robot = self.station.robot
        if action == "home":
            await robot.home()
        else:
            await (robot.pick(where) if action == "pick" else robot.place(where))
        if not await robot.wait(self.motion_timeout_s):
            raise HandlingError(30, f"robot {action} {where} did not finish")
        if await robot.state() is RobotState.ERROR:
            raise HandlingError(17, f"robot collision during {action} {where}")

    async def _fixture(self, clamp: bool, *, start_only: bool = False) -> None:
        fixture = self.station.fixture
        await (fixture.clamp() if clamp else fixture.unclamp())
        if start_only:
            return
        await fixture.wait(self.motion_timeout_s)
        state = await fixture.state()
        if state is FixtureState.FAULT:
            raise HandlingError(18, "clamp fault")
        expected = FixtureState.CLAMPED if clamp else FixtureState.OPEN
        if state is not expected:
            raise HandlingError(18, f"fixture {state.value}, expected {expected.value}")

    async def load(self) -> str | None:
        await self._robot("pick", str(self.slot))
        await self._robot("place", "FIXTURE")
        # The robot retracts to its home position while the fixture clamps; the interlock
        # allows the clamp as soon as the gripper is out of the fixture.
        await self.station.robot.home()
        await self._fixture(clamp=True, start_only=True)
        await self._settle_both()
        return None

    async def _settle_both(self) -> None:
        """Wait for robot and fixture (``*OPC?`` covers all pending motion), then check both."""
        if not await self.station.robot.wait(self.motion_timeout_s):
            raise HandlingError(30, "robot did not finish")
        if not await self.station.fixture.wait(self.motion_timeout_s):
            raise HandlingError(30, "fixture did not finish")
        if await self.station.robot.state() is RobotState.ERROR:
            raise HandlingError(17, "robot collision while retracting")
        state = await self.station.fixture.state()
        if state is FixtureState.FAULT:
            raise HandlingError(18, "clamp fault")
        if state is not FixtureState.CLAMPED:
            raise HandlingError(18, f"fixture {state.value}, expected CLAMPED")

    async def scan(self) -> str | None:
        last: InstrumentError | None = None
        for attempt in range(1, self.scan_retries + 2):
            try:
                return await self.station.scanner.read()
            except InstrumentError as e:
                last = e
                log.warning("scan attempt %d failed: %s", attempt, e)
        assert last is not None
        raise HandlingError(last.code, f"scanner: {last.message}")

    async def unload(self, verdict: Verdict) -> None:
        await self._fixture(clamp=False)
        await self._robot("pick", "FIXTURE")
        await self._robot("place", "BIN_PASS" if verdict is Verdict.PASS else "BIN_FAIL")
        await self._robot("home")

    async def recover(self) -> None:
        """Bring the cell back to a defined state after an ERROR: reset robot and fixture,
        and move any unit left in the gripper or the fixture to the FAIL bin."""
        st = self.station
        await st.robot.reset()
        await st.fixture.reset()
        await st.axis.enable(False)
        if await st.robot.holding() is None and await st.fixture.state() is not FixtureState.OPEN:
            await self._fixture(clamp=False)
        if await st.robot.holding() is None:
            try:
                await self._robot("pick", "FIXTURE")
            except InstrumentError as e:
                if e.code != 12:  # 12: fixture already empty
                    raise
                await self._robot("home")
                return
        await self._robot("place", "BIN_FAIL")
        await self._robot("home")
