"""Batch statistics: pure functions on query results (no database, no I/O).

Process capability follows the usual definitions with the overall (sample) standard deviation:

    Cp  = (USL - LSL) / (6 sigma)
    Cpk = min(Cpu, Cpl),  Cpu = (USL - mean) / (3 sigma),  Cpl = (mean - LSL) / (3 sigma)

With a one-sided limit only the matching index exists (Cpu or Cpl) and Cp is undefined.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True)
class Capability:
    cp: float | None
    cpk: float | None
    cpu: float | None
    cpl: float | None


@dataclass(frozen=True)
class Histogram:
    edges: list[float]
    counts: list[int]


@dataclass(frozen=True)
class MeasurementStats:
    step_id: str
    name: str
    unit: str
    lo: float | None
    hi: float | None
    n: int
    mean: float
    std: float
    min: float
    max: float
    fails: int
    capability: Capability
    histogram: Histogram


@dataclass(frozen=True)
class BatchSummary:
    units: int
    passed: int
    failed: int
    errors: int
    yield_pct: float
    pareto: list[tuple[str, int]]
    measurements: list[MeasurementStats] = field(default_factory=list)


def yield_pct(verdicts: Iterable[str]) -> float:
    """First-pass yield in percent; ERROR and ABORTED count as not passed."""
    v = list(verdicts)
    return 100.0 * sum(x == "PASS" for x in v) / len(v) if v else 0.0


def capability(values: Sequence[float], lo: float | None, hi: float | None) -> Capability:
    if len(values) < 2:
        return Capability(None, None, None, None)
    mu = float(np.mean(values))
    sigma = float(np.std(values, ddof=1))
    if sigma == 0.0 or not math.isfinite(sigma):
        return Capability(None, None, None, None)
    cpu = (hi - mu) / (3 * sigma) if hi is not None else None
    cpl = (mu - lo) / (3 * sigma) if lo is not None else None
    cp = (hi - lo) / (6 * sigma) if hi is not None and lo is not None else None
    sides = [c for c in (cpu, cpl) if c is not None]
    return Capability(cp, min(sides) if sides else None, cpu, cpl)


def histogram(
    values: Sequence[float], lo: float | None, hi: float | None, bins: int = 30
) -> Histogram:
    """Histogram whose range always includes the limits, so they can be drawn on it."""
    if not values:
        return Histogram([], [])
    pts = [float(v) for v in values] + [x for x in (lo, hi) if x is not None]
    a, b = min(pts), max(pts)
    if a == b:
        a, b = a - 0.5, b + 0.5
    pad = 0.05 * (b - a)
    counts, edges = np.histogram(values, bins=bins, range=(a - pad, b + pad))
    return Histogram([float(e) for e in edges], [int(c) for c in counts])


def pareto(fail_reasons: Iterable[str | None]) -> list[tuple[str, int]]:
    """Failure Pareto by cause, most frequent first.

    A reason looks like ``"position_accuracy: max_error_um, bidirectional_um"`` (FAIL) or
    ``"loading: ERR 17 ..."`` (ERROR). Each failed measurement counts once; for errors the
    stage/step and the error code are the cause.
    """
    counter: Counter[str] = Counter()
    for reason in fail_reasons:
        if not reason:
            continue
        where, _, what = reason.partition(": ")
        code = re.search(r"\bERR (\d+)", what)
        if code:
            counter[f"{where}: ERR {code.group(1)}"] += 1
        elif "timeout" in what:
            counter[f"{where}: timeout"] += 1
        elif re.match(r"^\w+(Error|Failure|Exception):", what):
            counter[f"{where}: {what.split(':', 1)[0]}"] += 1
        else:
            for name in (n.strip() for n in what.split(",")):
                if name:
                    counter[f"{where}.{name}"] += 1
    return counter.most_common()


def measurement_stats(
    step_id: str,
    name: str,
    unit: str,
    lo: float | None,
    hi: float | None,
    values: Sequence[float],
    bins: int = 30,
) -> MeasurementStats:
    arr = np.asarray(values, dtype=float)
    fails = int(
        np.sum((arr < lo) if lo is not None else 0) + np.sum((arr > hi) if hi is not None else 0)
    )
    return MeasurementStats(
        step_id=step_id,
        name=name,
        unit=unit,
        lo=lo,
        hi=hi,
        n=len(arr),
        mean=float(arr.mean()) if len(arr) else math.nan,
        std=float(arr.std(ddof=1)) if len(arr) > 1 else math.nan,
        min=float(arr.min()) if len(arr) else math.nan,
        max=float(arr.max()) if len(arr) else math.nan,
        fails=fails,
        capability=capability(list(arr), lo, hi),
        histogram=histogram(list(arr), lo, hi, bins),
    )


# ---- statistical process control (individuals / moving range) ---------------------------------

D2 = 1.128  # d2 for moving ranges of span 2
D4 = 3.267  # D4 for the MR chart upper limit

WE_RULES = {
    1: "1 point beyond 3 sigma",
    2: "2 of 3 points beyond 2 sigma, same side",
    3: "4 of 5 points beyond 1 sigma, same side",
    4: "8 points in a row on one side of the centre line",
}


@dataclass(frozen=True)
class ControlChart:
    values: list[float]
    moving_ranges: list[float | None]
    baseline_n: int
    cl: float
    sigma: float
    ucl: float
    lcl: float
    mr_bar: float
    mr_ucl: float
    alarms: list[tuple[int, int]]  # (index, Western Electric rule)


def imr_chart(values: Sequence[float], baseline_n: int = 25) -> ControlChart:
    """I-MR chart with limits from the first ``baseline_n`` points (phase I), Western Electric
    rules evaluated on all points (phase II). sigma = MR-bar / d2."""
    v = [float(x) for x in values]
    mr: list[float | None] = [None] + [abs(v[i] - v[i - 1]) for i in range(1, len(v))]
    base = v[: max(2, min(baseline_n, len(v)))]
    base_mr = [abs(base[i] - base[i - 1]) for i in range(1, len(base))]
    cl = float(np.mean(base)) if base else math.nan
    mr_bar = float(np.mean(base_mr)) if base_mr else 0.0
    sigma = mr_bar / D2
    return ControlChart(
        values=v,
        moving_ranges=mr,
        baseline_n=len(base),
        cl=cl,
        sigma=sigma,
        ucl=cl + 3 * sigma,
        lcl=cl - 3 * sigma,
        mr_bar=mr_bar,
        mr_ucl=D4 * mr_bar,
        alarms=western_electric(v, cl, sigma),
    )


def western_electric(v: Sequence[float], cl: float, sigma: float) -> list[tuple[int, int]]:
    """Indices that complete a Western Electric rule (each index reported once, lowest rule)."""
    if sigma <= 0 or not math.isfinite(sigma):
        return []
    z = [(x - cl) / sigma for x in v]
    hits: dict[int, int] = {}

    def mark(i: int, rule: int) -> None:
        if i not in hits or rule < hits[i]:
            hits[i] = rule

    for i, zi in enumerate(z):
        if abs(zi) > 3:
            mark(i, 1)
        for side in (1, -1):
            w3 = z[max(0, i - 2) : i + 1]
            if len(w3) == 3 and sum(side * x > 2 for x in w3) >= 2 and side * zi > 2:
                mark(i, 2)
            w5 = z[max(0, i - 4) : i + 1]
            if len(w5) == 5 and sum(side * x > 1 for x in w5) >= 4 and side * zi > 1:
                mark(i, 3)
            w8 = z[max(0, i - 7) : i + 1]
            if len(w8) == 8 and all(side * x > 0 for x in w8):
                mark(i, 4)
    return sorted(hits.items())
