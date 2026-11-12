"""Measurement helpers shared by steps (fixture wiring of the DMM channels)."""

from __future__ import annotations

from teststand.hal.interfaces import Multimeter

SHUNT_OHM = 0.1  # DMM ch2 measures across this shunt in the DUT supply line
TEMP_V_PER_C = 0.01  # DMM ch3: temperature sensor 10 mV/degC

CH_SUPPLY = 1
CH_SHUNT = 2
CH_TEMP = 3


async def supply_current(dmm: Multimeter) -> float:
    return await dmm.measure(CH_SHUNT) / SHUNT_OHM


async def supply_voltage(dmm: Multimeter) -> float:
    return await dmm.measure(CH_SUPPLY)


async def dut_temperature(dmm: Multimeter) -> float:
    return await dmm.measure(CH_TEMP) / TEMP_V_PER_C


class StepFailure(Exception):
    """The DUT or the fixture did not behave; the step cannot produce its measurements."""
