"""Driver for a power supply with a different, non-SCPI dialect.

Proves the HAL claim: the station swaps this in through configuration, and nothing above the
:class:`~teststand.hal.interfaces.PowerSupply` interface changes.

Dialect (modelled on common bench supplies):

=============  ===========================================
``VSET <v>``   set voltage, **no reply**
``ISET <a>``   set current limit, **no reply**
``OUT 1|0``    output on/off, **no reply**
``VOUT?``      measured voltage, e.g. ``23.98``
``IOUT?``      measured current
``ERR?``       ``0`` or the code of the last rejected command
``*IDN?``      identification
=============  ===========================================

Because setters are silent, the driver confirms every setting with ``ERR?``.
"""

from __future__ import annotations

from teststand.hal.interfaces import PowerSupply
from teststand.hal.scpi_client import InstrumentError, ScpiClient, parse_float


class VendorPowerSupply(PowerSupply):
    def __init__(self, client: ScpiClient) -> None:
        self.c = client

    async def _set(self, command: str) -> None:
        await self.c.send(command)
        code = int(await self.c.query("ERR?", parse_float))
        if code != 0:
            raise InstrumentError(code, "command rejected", command)

    async def idn(self) -> str:
        return await self.c.query_text("*IDN?")

    async def set_voltage(self, volts: float) -> None:
        await self._set(f"VSET {volts:.2f}")

    async def set_current_limit(self, amps: float) -> None:
        await self._set(f"ISET {amps:.3f}")

    async def output(self, on: bool) -> None:
        await self._set(f"OUT {1 if on else 0}")

    async def measure_voltage(self) -> float:
        return await self.c.query_float("VOUT?")

    async def measure_current(self) -> float:
        return await self.c.query_float("IOUT?")
