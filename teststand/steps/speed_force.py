from __future__ import annotations

from pydantic import Field

from teststand.core.registry import register
from teststand.core.step import Reading, Step, StepContext, StepParams
from teststand.hal.interfaces import AxisState
from teststand.steps.common import StepFailure, supply_current


class SpeedForceParams(StepParams):
    start_mm: float = Field(10.0, ge=0)
    end_mm: float = Field(190.0, ge=0)
    speed_mm_s: float = Field(200.0, gt=0)
    sample_s: float = Field(0.01, gt=0)
    timeout_s: float = Field(10.0, gt=0)


@register
class SpeedForce(Step[SpeedForceParams]):
    """Full stroke at rated speed; sample supply current and load-cell force during the move.

    Sampling uses ``SIM:WAIT`` slices, so it works in LOCKSTEP (where time only advances on
    request) as well as in REALTIME.
    """

    name = "speed_force"
    Params = SpeedForceParams

    async def run(self, ctx: StepContext) -> list[Reading]:
        st, p = ctx.station, self.params
        await st.axis.move_abs(p.start_mm * 1e-3)
        if not await st.axis.wait(p.timeout_s):
            raise StepFailure("move to start did not finish")
        await st.sim.wait(0.2)
        idle = await supply_current(st.dmm)

        await st.axis.set_velocity(p.speed_mm_s * 1e-3)
        t0 = await ctx.sim_now()
        await st.axis.move_abs(p.end_mm * 1e-3)
        peak_i, peak_f = idle, 0.0
        while await st.axis.state() is AxisState.MOVING:
            if await ctx.sim_now() - t0 > p.timeout_s:
                raise StepFailure("move at rated speed did not finish")
            await st.sim.wait(p.sample_s)
            peak_i = max(peak_i, await supply_current(st.dmm))
            peak_f = max(peak_f, abs(await st.load.force()))
        move_time = await ctx.sim_now() - t0
        if await st.axis.state() is not AxisState.IDLE:
            raise StepFailure(f"axis ended in state {(await st.axis.state()).value}")
        return [
            Reading("move_time_s", move_time, "s"),
            Reading("peak_drive_current_a", peak_i - idle, "A"),
            Reading("peak_force_n", peak_f, "N"),
        ]
