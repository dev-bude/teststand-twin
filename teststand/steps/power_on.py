from __future__ import annotations

from pydantic import Field

from teststand.core.registry import register
from teststand.core.step import Reading, Step, StepContext, StepParams
from teststand.steps.common import supply_current, supply_voltage


class PowerOnParams(StepParams):
    voltage: float = Field(24.0, gt=0, le=60)
    current_limit: float = Field(2.0, gt=0, le=10)
    settle_s: float = Field(0.2, ge=0)


@register
class PowerOn(Step[PowerOnParams]):
    """Supply the DUT and check idle current and supply voltage at the DUT terminals."""

    name = "power_on"
    Params = PowerOnParams

    async def run(self, ctx: StepContext) -> list[Reading]:
        st, p = ctx.station, self.params
        await st.psu.set_voltage(p.voltage)
        await st.psu.set_current_limit(p.current_limit)
        await st.psu.output(True)
        await st.sim.wait(p.settle_s)
        return [
            Reading("idle_current_a", await supply_current(st.dmm), "A"),
            Reading("supply_voltage_v", await supply_voltage(st.dmm), "V"),
        ]
