from __future__ import annotations

from pydantic import Field

from teststand.core.registry import register
from teststand.core.step import Reading, Step, StepContext, StepParams
from teststand.steps.common import supply_current


class PowerOffParams(StepParams):
    settle_s: float = Field(0.1, ge=0)


@register
class PowerOff(Step[PowerOffParams]):
    """Orderly shutdown: drive off, then supply off; check that no current flows."""

    name = "power_off"
    Params = PowerOffParams

    async def run(self, ctx: StepContext) -> list[Reading]:
        st = ctx.station
        await st.axis.enable(False)
        await st.psu.output(False)
        await st.sim.wait(self.params.settle_s)
        return [Reading("off_current_a", await supply_current(st.dmm), "A")]
