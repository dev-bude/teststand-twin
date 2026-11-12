"""HAL implementations backed by the teststand-sim control protocol.

The simulator speaks mm and mm/s on the wire; these drivers convert to SI at the boundary.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from teststand.hal.interfaces import (
    AxisState,
    LinearAxis,
    LoadCell,
    Multimeter,
    PowerSupply,
    ReferenceSensor,
)
from teststand.hal.scpi_client import MalformedReply, ScpiClient, parse_float


class SimPowerSupply(PowerSupply):
    def __init__(self, client: ScpiClient, name: str = "PSU1") -> None:
        self.c = client
        self.name = name

    async def idn(self) -> str:
        return await self.c.query_text(f"{self.name}:*IDN?")

    async def set_voltage(self, volts: float) -> None:
        await self.c.write(f"{self.name}:VOLT {volts:.3f}")

    async def set_current_limit(self, amps: float) -> None:
        await self.c.write(f"{self.name}:CURR:LIM {amps:.3f}")

    async def output(self, on: bool) -> None:
        await self.c.write(f"{self.name}:OUTP {'ON' if on else 'OFF'}")

    async def measure_voltage(self) -> float:
        return await self.c.query_float(f"{self.name}:MEAS:VOLT?")

    async def measure_current(self) -> float:
        return await self.c.query_float(f"{self.name}:MEAS:CURR?")


class SimMultimeter(Multimeter):
    def __init__(self, client: ScpiClient, name: str = "DMM1") -> None:
        self.c = client
        self.name = name

    async def idn(self) -> str:
        return await self.c.query_text(f"{self.name}:*IDN?")

    async def measure(self, channel: int) -> float:
        await self.c.write(f"{self.name}:CONF:CHAN {channel}")
        return await self.c.query_float(f"{self.name}:MEAS?")


def _parse_axis_state(text: str) -> AxisState:
    try:
        return AxisState(text)
    except ValueError as e:
        raise MalformedReply(f"unknown axis state {text!r}") from e


class SimLinearAxis(LinearAxis):
    def __init__(self, client: ScpiClient, name: str = "DUT:AXIS") -> None:
        self.c = client
        self.name = name

    async def idn(self) -> str:
        return await self.c.query_text(f"{self.name.split(':')[0]}:*IDN?")

    async def enable(self, on: bool) -> None:
        await self.c.write(f"{self.name}:ENABLE {'ON' if on else 'OFF'}")

    async def reset_fault(self) -> None:
        await self.c.write(f"{self.name}:RESET")

    async def home(self) -> None:
        await self.c.write(f"{self.name}:HOME")

    async def move_abs(self, position_m: float) -> None:
        await self.c.write(f"{self.name}:MOVE:ABS {position_m * 1e3:.4f}")

    async def set_velocity(self, m_per_s: float) -> None:
        await self.c.write(f"{self.name}:VEL {m_per_s * 1e3:.3f}")

    async def position(self) -> float:
        return await self.c.query_float(f"{self.name}:POS?") * 1e-3

    async def state(self) -> AxisState:
        return await self.c.query(f"{self.name}:STATE?", _parse_axis_state)

    async def wait(self, timeout_s: float) -> bool:
        return await self.c.opc(timeout_s)


class SimReferenceSensor(ReferenceSensor):
    def __init__(self, client: ScpiClient, name: str = "REF1") -> None:
        self.c = client
        self.name = name

    async def idn(self) -> str:
        return await self.c.query_text(f"{self.name}:*IDN?")

    async def position(self) -> float:
        return await self.c.query_float(f"{self.name}:POS?") * 1e-3


class SimLoadCell(LoadCell):
    def __init__(self, client: ScpiClient, name: str = "LOAD1") -> None:
        self.c = client
        self.name = name

    async def idn(self) -> str:
        return await self.c.query_text(f"{self.name}:*IDN?")

    async def force(self) -> float:
        return await self.c.query_float(f"{self.name}:FORCE?")


@dataclass
class SimControl:
    """Cell-level simulator commands: clock, seed, faults, error queue."""

    c: ScpiClient

    async def reset(self) -> None:
        await self.c.write("*RST")

    async def lockstep(self) -> None:
        await self.c.write("SIM:MODE LOCKSTEP")

    async def realtime(self, speed: float = 1.0) -> None:
        await self.c.write(f"SIM:MODE REALTIME {speed:g}")

    async def seed(self, seed: int) -> None:
        await self.c.write(f"SIM:SEED {seed}")

    async def time(self) -> float:
        return await self.c.query_float("SIM:TIME?")

    async def wait(self, seconds: float) -> None:
        await self.c.write(f"SIM:WAIT {seconds:g}", timeout=seconds + self.c.timeout)

    async def set_fault(self, name: str, value: float | None = None) -> None:
        await self.c.write(f"FAULT:SET {name}" + ("" if value is None else f" {value:g}"))

    async def clear_faults(self, names: Sequence[str] = ()) -> None:
        if not names:
            await self.c.write("FAULT:CLEAR")
        for n in names:
            await self.c.write(f"FAULT:CLEAR {n}")

    async def faults(self) -> list[str]:
        text = await self.c.query_text("FAULT:LIST?")
        return [] if text == "NONE" else text.split(",")

    async def errors(self) -> list[tuple[int, str]]:
        """Drain the error queue."""
        out: list[tuple[int, str]] = []
        for _ in range(64):
            text = await self.c.query_text("SYST:ERR?")
            code_s, _, msg = text.partition(",")
            code = int(parse_float(code_s))
            if code == 0:
                break
            out.append((code, msg.strip('"')))
        return out
