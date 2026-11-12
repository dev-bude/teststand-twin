from __future__ import annotations

from teststand.core.registry import register
from teststand.core.step import Reading, Step, StepContext, StepParams


class IdentifyParams(StepParams):
    pass


@register
class Identify(Step[IdentifyParams]):
    """``*IDN?`` of every instrument; versions go to the log and the unit notes."""

    name = "identify"
    Params = IdentifyParams

    async def run(self, ctx: StepContext) -> list[Reading]:
        ids = await ctx.station.identify()
        for device, idn in ids.items():
            ctx.log.info("%s: %s", device, idn)
        ctx.notes["instruments"] = ids
        return [Reading("instruments_found", float(len(ids)), "")]
