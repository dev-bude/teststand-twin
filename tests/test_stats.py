"""Statistics on synthetic data with known answers."""

from __future__ import annotations

import math

import numpy as np
import pytest

from teststand.analysis.stats import capability, histogram, measurement_stats, pareto, yield_pct


def test_yield() -> None:
    assert yield_pct(["PASS", "PASS", "FAIL", "ERROR"]) == 50.0
    assert yield_pct([]) == 0.0


def test_capability_centred_process() -> None:
    rng = np.random.default_rng(1)
    v = rng.normal(0.0, 1.0, 200_000)
    c = capability(list(v), -3.0, 3.0)
    assert c.cp == pytest.approx(1.0, abs=0.01)
    assert c.cpk == pytest.approx(1.0, abs=0.01)


def test_capability_shifted_process() -> None:
    # mean 1, sigma 1, limits -3..3: Cp = 1, Cpu = 2/3, Cpl = 4/3, Cpk = 2/3
    v = [1.0 + x for x in (-1.0, 1.0)] * 1000  # exact mean 1, sample sigma ~1
    c = capability(v, -3.0, 3.0)
    s = float(np.std(v, ddof=1))
    assert c.cpu == pytest.approx(2.0 / (3 * s))
    assert c.cpl == pytest.approx(4.0 / (3 * s))
    assert c.cpk == c.cpu


def test_capability_one_sided_and_degenerate() -> None:
    c = capability([1.0, 2.0, 3.0], None, 10.0)
    assert c.cp is None and c.cpl is None
    assert c.cpk == c.cpu == pytest.approx((10.0 - 2.0) / 3.0)
    assert capability([5.0, 5.0], 0.0, 10.0).cpk is None  # sigma 0
    assert capability([5.0], 0.0, 10.0).cpk is None


def test_histogram_range_includes_limits() -> None:
    h = histogram([1.0, 1.1, 1.2], 0.0, 10.0, bins=10)
    assert h.edges[0] <= 0.0 and h.edges[-1] >= 10.0
    assert sum(h.counts) == 3
    assert len(h.edges) == 11


def test_pareto_counts_measurements_and_errors() -> None:
    reasons = [
        "position_accuracy: max_error_um, bidirectional_um",
        "position_accuracy: bidirectional_um",
        "loading: ERR 17 robot collision during pick 1",
        "speed_force: timeout after 60.0 s",
        "position_accuracy: InstrumentError: ERR 19 axis not enabled",
        "home: CommError: no valid reply",
        None,
    ]
    assert pareto(reasons) == [
        ("position_accuracy.bidirectional_um", 2),
        ("position_accuracy.max_error_um", 1),
        ("loading: ERR 17", 1),
        ("speed_force: timeout", 1),
        ("position_accuracy: ERR 19", 1),
        ("home: CommError", 1),
    ]


def test_measurement_stats() -> None:
    m = measurement_stats("s", "x", "um", -1.0, 1.0, [0.0, 0.5, -0.5, 2.0])
    assert m.n == 4 and m.fails == 1
    assert m.mean == pytest.approx(0.5)
    assert m.max == 2.0
    assert sum(m.histogram.counts) == 4
    assert math.isfinite(m.std)
