"""Gage R&R, ANOVA method (AIAG MSA, crossed design: every appraiser measures every part r times).

Variance components from a two-way ANOVA with interaction:

    repeatability (EV)      = MS_error
    interaction             = max(0, (MS_part*appr - MS_error) / r)
    reproducibility (AV)    = max(0, (MS_appr - MS_part*appr) / (p r)) + interaction
    part variation (PV)     = max(0, (MS_part - MS_part*appr) / (o r))
    GRR = EV + AV,  TV = GRR + PV                    (all as variances)

    %GRR (study variation) = 100 * sqrt(GRR / TV)
    ndc (distinct categories) = floor(1.41 * sqrt(PV / GRR))

Acceptance (AIAG): %GRR < 10 % acceptable, 10-30 % conditionally acceptable, > 30 % not.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class GrrResult:
    parts: int
    appraisers: int
    trials: int
    var_repeatability: float
    var_reproducibility: float
    var_interaction: float
    var_part: float
    var_grr: float
    var_total: float
    pct_grr: float
    pct_repeatability: float
    pct_reproducibility: float
    pct_part: float
    ndc: int
    verdict: str


def gage_rr(data: Sequence[Sequence[Sequence[float]]]) -> GrrResult:
    """``data[part][appraiser][trial]``: a full crossed study."""
    x = np.asarray(data, dtype=float)
    if x.ndim != 3 or min(x.shape) < 1 or x.shape[2] < 2:
        raise ValueError("need data[part][appraiser][trial] with at least 2 trials")
    p, o, r = x.shape
    grand = x.mean()
    part_means = x.mean(axis=(1, 2))
    appr_means = x.mean(axis=(0, 2))
    cell_means = x.mean(axis=2)

    ss_part = o * r * float(((part_means - grand) ** 2).sum())
    ss_appr = p * r * float(((appr_means - grand) ** 2).sum())
    ss_cells = r * float(((cell_means - grand) ** 2).sum())
    ss_inter = ss_cells - ss_part - ss_appr
    ss_error = float(((x - cell_means[:, :, None]) ** 2).sum())

    ms_part = ss_part / (p - 1) if p > 1 else 0.0
    ms_appr = ss_appr / (o - 1) if o > 1 else 0.0
    ms_inter = ss_inter / ((p - 1) * (o - 1)) if p > 1 and o > 1 else 0.0
    ms_error = ss_error / (p * o * (r - 1))

    v_rep = ms_error
    v_inter = max(0.0, (ms_inter - ms_error) / r)
    v_appr = max(0.0, (ms_appr - ms_inter) / (p * r)) if o > 1 else 0.0
    v_part = max(0.0, (ms_part - ms_inter) / (o * r))
    v_repro = v_appr + v_inter
    v_grr = v_rep + v_repro
    v_total = v_grr + v_part

    def pct(v: float) -> float:
        return 100.0 * math.sqrt(v / v_total) if v_total > 0 else 0.0

    pct_grr = pct(v_grr)
    ndc = math.floor(1.41 * math.sqrt(v_part / v_grr)) if v_grr > 0 else 0
    verdict = (
        "acceptable"
        if pct_grr < 10
        else "conditionally acceptable"
        if pct_grr <= 30
        else "not acceptable"
    )
    return GrrResult(
        parts=p,
        appraisers=o,
        trials=r,
        var_repeatability=v_rep,
        var_reproducibility=v_repro,
        var_interaction=v_inter,
        var_part=v_part,
        var_grr=v_grr,
        var_total=v_total,
        pct_grr=pct_grr,
        pct_repeatability=pct(v_rep),
        pct_reproducibility=pct(v_repro),
        pct_part=pct(v_part),
        ndc=ndc,
        verdict=verdict,
    )
