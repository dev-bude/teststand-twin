from __future__ import annotations

from pydantic import Field, field_validator

from teststand.core.registry import register
from teststand.core.step import Reading, Step, StepContext, StepParams
from teststand.steps.common import StepFailure


class PositionAccuracyParams(StepParams):
    targets_mm: list[float] = Field(default_factory=lambda: [10.0, 50.0, 100.0, 150.0, 190.0])
    repeats: int = Field(3, ge=1, le=20)
    settle_s: float = Field(0.5, ge=0)
    move_timeout_s: float = Field(10.0, gt=0)
    # Each target is reached via a point this far before it in the approach direction, so the
    # direction is always defined (ISO 230-2 overrun) — also for the first target of a pass.
    approach_mm: float = Field(0.5, gt=0)

    @field_validator("targets_mm")
    @classmethod
    def _sorted_unique(cls, v: list[float]) -> list[float]:
        if len(v) < 2 or sorted(set(v)) != v:
            raise ValueError("targets_mm must be at least two ascending, unique positions")
        return v


@register
class PositionAccuracy(Step[PositionAccuracyParams]):
    """Encoder vs reference (REF1) at each target, approached from both directions.

    Simplified unidirectional/bidirectional evaluation in the spirit of ISO 230-2:

    * ``max_error_um`` — signed encoder - reference deviation with the largest magnitude;
    * ``repeatability_um`` — largest spread of REF1 readings at one target, same direction;
    * ``bidirectional_um`` — largest difference between mean REF1 approached from below and
      from above at one target (reveals backlash).
    """

    name = "position_accuracy"
    Params = PositionAccuracyParams

    async def run(self, ctx: StepContext) -> list[Reading]:
        st, p = ctx.station, self.params
        up: dict[float, list[float]] = {t: [] for t in p.targets_mm}
        down: dict[float, list[float]] = {t: [] for t in p.targets_mm}
        errors: list[float] = []
        positions: list[float] = []

        async def move(mm: float) -> None:
            await st.axis.move_abs(mm * 1e-3)
            if not await st.axis.wait(p.move_timeout_s):
                raise StepFailure(f"move to {mm} mm did not finish")

        async def visit(target: float, direction: int, bucket: dict[float, list[float]]) -> None:
            await move(target - direction * p.approach_mm)
            await move(target)
            await st.sim.wait(p.settle_s)
            enc = await st.axis.position()
            ref = await st.ref.position()
            bucket[target].append(ref)
            errors.append((enc - ref) * 1e6)
            positions.append(ref)

        for _ in range(p.repeats):
            for t in p.targets_mm:
                await visit(t, +1, up)
            for t in reversed(p.targets_mm):
                await visit(t, -1, down)

        max_error = max(errors, key=abs)
        spreads = [(max(v) - min(v)) * 1e6 for d in (up, down) for v in d.values()]
        repeat = max(spreads) if p.repeats > 1 else 0.0
        bidir = max(
            abs(sum(down[t]) / len(down[t]) - sum(up[t]) / len(up[t])) * 1e6 for t in p.targets_mm
        )
        ctx.log.info("position errors (um): %s", ", ".join(f"{e:.2f}" for e in errors))
        return [
            Reading("max_error_um", max_error, "um"),
            Reading("repeatability_um", repeat, "um"),
            Reading("bidirectional_um", bidir, "um"),
            Reading("scale_error_ppm", scale_error_ppm(positions, errors), "ppm"),
        ]


def scale_error_ppm(positions_m: list[float], errors_um: list[float]) -> float:
    """Slope of a least-squares line through (position, encoder - reference): the linear
    (scale) part of the positioning error, in ppm. Averages over every point measured, so it is
    far less noisy than a single maximum."""
    n = len(positions_m)
    if n < 2:
        return 0.0
    mx = sum(positions_m) / n
    my = sum(errors_um) / n
    sxx = sum((x - mx) ** 2 for x in positions_m)
    if sxx == 0:
        return 0.0
    sxy = sum((x - mx) * (y - my) for x, y in zip(positions_m, errors_um, strict=True))
    return sxy / sxx  # um per m = ppm
