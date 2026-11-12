"""Hardware abstraction layer: what the sequencer and the steps are allowed to know.

All values are SI (V, A, m, m/s, N, s, degC); unit conversion happens inside the drivers.
A real instrument needs only a new implementation of one of these classes, never a change in the
sequencer or a step.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import Enum


class Instrument(ABC):
    @abstractmethod
    async def idn(self) -> str:
        """Identification string (manufacturer, model, serial, firmware)."""


class PowerSupply(Instrument):
    @abstractmethod
    async def set_voltage(self, volts: float) -> None: ...

    @abstractmethod
    async def set_current_limit(self, amps: float) -> None: ...

    @abstractmethod
    async def output(self, on: bool) -> None: ...

    @abstractmethod
    async def measure_voltage(self) -> float: ...

    @abstractmethod
    async def measure_current(self) -> float: ...


class Multimeter(Instrument):
    @abstractmethod
    async def measure(self, channel: int) -> float:
        """Configure ``channel`` and return one reading in volts."""


class AxisState(Enum):
    DISABLED = "DISABLED"
    NOT_HOMED = "NOT_HOMED"
    HOMING = "HOMING"
    MOVING = "MOVING"
    IDLE = "IDLE"
    FAULT = "FAULT"


class LinearAxis(Instrument):
    @abstractmethod
    async def enable(self, on: bool) -> None: ...

    @abstractmethod
    async def reset_fault(self) -> None: ...

    @abstractmethod
    async def home(self) -> None:
        """Start the homing run; use :meth:`wait` to wait for it."""

    @abstractmethod
    async def move_abs(self, position_m: float) -> None:
        """Start a profiled move; use :meth:`wait` to wait for it."""

    @abstractmethod
    async def set_velocity(self, m_per_s: float) -> None: ...

    @abstractmethod
    async def position(self) -> float:
        """Encoder position in m."""

    @abstractmethod
    async def state(self) -> AxisState: ...

    @abstractmethod
    async def wait(self, timeout_s: float) -> bool:
        """Wait until all motion is finished. False on timeout."""


class ReferenceSensor(Instrument):
    @abstractmethod
    async def position(self) -> float:
        """Ground-truth position in m."""


class LoadCell(Instrument):
    @abstractmethod
    async def force(self) -> float:
        """Force in N."""


class RobotState(Enum):
    IDLE = "IDLE"
    MOVING = "MOVING"
    ERROR = "ERROR"


class Robot(Instrument):
    """Handling robot with named stations: tray slots ``1..n``, ``FIXTURE``, ``BIN_PASS``,
    ``BIN_FAIL``. Motion commands start the motion; :meth:`wait` waits for it."""

    @abstractmethod
    async def home(self) -> None: ...

    @abstractmethod
    async def pick(self, source: str) -> None: ...

    @abstractmethod
    async def place(self, target: str) -> None: ...

    @abstractmethod
    async def abort(self) -> None: ...

    @abstractmethod
    async def reset(self) -> None: ...

    @abstractmethod
    async def state(self) -> RobotState: ...

    @abstractmethod
    async def holding(self) -> str | None:
        """Serial of the unit in the gripper, if any."""

    @abstractmethod
    async def wait(self, timeout_s: float) -> bool: ...


class FixtureState(Enum):
    OPEN = "OPEN"
    MOVING = "MOVING"
    CLAMPED = "CLAMPED"
    FAULT = "FAULT"


class Fixture(Instrument):
    @abstractmethod
    async def clamp(self) -> None: ...

    @abstractmethod
    async def unclamp(self) -> None: ...

    @abstractmethod
    async def reset(self) -> None: ...

    @abstractmethod
    async def state(self) -> FixtureState: ...

    @abstractmethod
    async def wait(self, timeout_s: float) -> bool: ...


class Scanner(Instrument):
    @abstractmethod
    async def read(self) -> str:
        """Serial number of the unit in the fixture."""
