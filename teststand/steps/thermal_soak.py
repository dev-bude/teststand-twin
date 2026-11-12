from __future__ import annotations

from pydantic import Field

from teststand.core.registry import register
from teststand.core.step import Reading, Step, StepContext, StepParams
from teststand.hal.interfaces import AxisState
from teststand.steps.common import StepFailure, dut_temperature


class ThermalSoakParams(StepParams):
    cycles: int = Field(20, ge=1)
    a_mm: float = Field(20.0, ge=0)
    b_mm: float = Field(180.0, ge=0)
    move_timeout_s: float = Field(10.0, gt=0)


@register
class ThermalSoak(Step[ThermalSoakParams]):
    """Shuttle the axis and record the DUT temperature rise (DMM ch3)."""

    name = "thermal_soak"
    Params = ThermalSoakParams

    async def run(self, ctx: StepContext) -> list[Reading]:
        st, p = ctx.station, self.params
        t_start = await dut_temperature(st.dmm)
        t0 = await ctx.sim_now()
        for k in range(p.cycles):
            await st.axis.move_abs((p.b_mm if k % 2 == 0 else p.a_mm) * 1e-3)
            await st.axis.wait(p.move_timeout_s)
            state = await st.axis.state()
            if state is AxisState.FAULT:
                errors = await st.sim.errors()
                raise StepFailure(f"drive tripped during soak: {errors}")
            if state is not AxisState.IDLE:
                raise StepFailure(f"axis in state {state.value} during soak")
        t_end = await dut_temperature(st.dmm)
        return [
            Reading("soak_time_s", await ctx.sim_now() - t0, "s"),
            Reading("temp_rise_c", t_end - t_start, "C"),
            Reading("final_temp_c", t_end, "C"),
        ]
