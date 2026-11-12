from __future__ import annotations

from pydantic import Field

from teststand.core.registry import register
from teststand.core.step import Reading, Step, StepContext, StepParams
from teststand.steps.common import StepFailure


class HomeParams(StepParams):
    timeout_s: float = Field(20.0, gt=0)
    settle_s: float = Field(0.2, ge=0)


@register
class Home(Step[HomeParams]):
    """Enable the drive, run homing, report homing time and the position after settling."""

    name = "home"
    Params = HomeParams

    async def run(self, ctx: StepContext) -> list[Reading]:
        st, p = ctx.station, self.params
        await st.axis.enable(True)
        t0 = await ctx.sim_now()
        await st.axis.home()
        if not await st.axis.wait(p.timeout_s):
            raise StepFailure(f"homing did not finish within {p.timeout_s} s")
        t1 = await ctx.sim_now()
        await st.sim.wait(p.settle_s)
        return [
            Reading("homing_time_s", t1 - t0, "s"),
            Reading("home_position_um", await st.axis.position() * 1e6, "um"),
        ]
