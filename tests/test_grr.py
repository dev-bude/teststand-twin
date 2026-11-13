"""Gage R&R (ANOVA) on synthetic studies with known variance components."""

from __future__ import annotations

import numpy as np
import pytest

from teststand.analysis.grr import gage_rr


def study(
    p: int, o: int, r: int, sd_part: float, sd_appr: float, sd_rep: float, seed: int = 1
) -> list:
    rng = np.random.default_rng(seed)
    parts = rng.normal(0, sd_part, p)
    appr = rng.normal(0, sd_appr, o)
    return [
        [[parts[i] + appr[j] + rng.normal(0, sd_rep) for _ in range(r)] for j in range(o)]
        for i in range(p)
    ]


def test_recovers_variance_components() -> None:
    g = gage_rr(study(p=40, o=5, r=10, sd_part=3.0, sd_appr=0.0, sd_rep=0.5))
    assert g.var_repeatability == pytest.approx(0.25, rel=0.1)
    assert g.var_part == pytest.approx(9.0, rel=0.35)  # 40 parts: sampling spread of the variance
    assert g.var_reproducibility < 0.05


def test_good_gauge_is_acceptable() -> None:
    g = gage_rr(study(10, 3, 3, sd_part=5.0, sd_appr=0.05, sd_rep=0.1))
    assert g.pct_grr < 10 and g.verdict == "acceptable"
    assert g.ndc >= 5


def test_bad_gauge_is_not_acceptable() -> None:
    g = gage_rr(study(10, 3, 3, sd_part=0.5, sd_appr=0.5, sd_rep=0.5))
    assert g.pct_grr > 30 and g.verdict == "not acceptable"
    assert g.ndc < 2


def test_exact_small_case() -> None:
    # 2 parts x 2 appraisers x 2 trials, hand-checked ANOVA
    data = [[[1.0, 1.2], [1.4, 1.6]], [[3.0, 3.2], [3.4, 3.6]]]
    g = gage_rr(data)
    assert g.var_repeatability == pytest.approx(0.02)  # MS_error = 0.08 / 4
    assert g.var_interaction == 0.0
    assert g.var_reproducibility == pytest.approx((0.32 - 0.0) / 4)  # MS_appr 0.32, MS_inter 0
    assert g.var_part == pytest.approx((8.0 - 0.0) / 4)  # MS_part 8.0
    assert g.var_total == pytest.approx(g.var_grr + g.var_part)


def test_rejects_single_trial() -> None:
    with pytest.raises(ValueError):
        gage_rr([[[1.0]], [[2.0]]])
