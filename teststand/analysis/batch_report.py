"""Batch summary from the database: yield, failure Pareto, per-measurement statistics."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict
from typing import Any

from teststand.analysis.stats import (
    WE_RULES,
    BatchSummary,
    imr_chart,
    measurement_stats,
    pareto,
    yield_pct,
)
from teststand.storage.db import Database


def summarize(db: Database, batch_id: int, bins: int = 30) -> BatchSummary:
    units = db.units(limit=1_000_000, batch_id=batch_id)
    verdicts = [u["verdict"] for u in units if u["verdict"]]
    rows = db.conn.execute(
        "SELECT s.step_id, s.name, s.unit, s.lo, s.hi, s.value FROM step_results s "
        "JOIN units u ON u.id = s.unit_id "
        "WHERE u.batch_id = ? AND s.name IS NOT NULL AND s.value IS NOT NULL "
        "ORDER BY s.id",
        (batch_id,),
    ).fetchall()
    groups: dict[tuple[str, str], dict[str, Any]] = defaultdict(lambda: {"values": []})
    order: list[tuple[str, str]] = []
    for step_id, name, unit, lo, hi, value in rows:
        key = (step_id, name)
        if key not in groups:
            order.append(key)
        g = groups[key]
        g.update(unit=unit or "", lo=lo, hi=hi)
        g["values"].append(value)
    stats = [
        measurement_stats(
            k[0],
            k[1],
            groups[k]["unit"],
            groups[k]["lo"],
            groups[k]["hi"],
            groups[k]["values"],
            bins,
        )
        for k in order
    ]
    return BatchSummary(
        units=len(verdicts),
        passed=sum(v == "PASS" for v in verdicts),
        failed=sum(v == "FAIL" for v in verdicts),
        errors=sum(v not in ("PASS", "FAIL") for v in verdicts),
        yield_pct=yield_pct(verdicts),
        pareto=pareto(u["fail_reason"] for u in units if u["verdict"] != "PASS"),
        measurements=stats,
    )


def control_chart(
    db: Database, batch_id: int, step_id: str, name: str, baseline_n: int = 25
) -> dict[str, Any]:
    """I-MR chart of one measurement in production order (unit index from the batch serial)."""
    rows = db.conn.execute(
        "SELECT u.serial, s.value, s.unit, s.lo, s.hi FROM step_results s "
        "JOIN units u ON u.id = s.unit_id "
        "WHERE u.batch_id = ? AND s.step_id = ? AND s.name = ? AND s.value IS NOT NULL",
        (batch_id, step_id, name),
    ).fetchall()
    rows = sorted(rows, key=lambda r: r[0])  # MC<seed>-<index>: lexical = production order
    chart = imr_chart([r[1] for r in rows], baseline_n)
    out = asdict(chart)
    out.update(
        step_id=step_id,
        name=name,
        unit=rows[0][2] if rows else "",
        lo=rows[0][3] if rows else None,
        hi=rows[0][4] if rows else None,
        serials=[r[0] for r in rows],
        alarms=[{"index": i, "rule": r, "text": WE_RULES[r]} for i, r in chart.alarms],
    )
    return out


def to_dict(summary: BatchSummary) -> dict[str, Any]:
    d = asdict(summary)
    d["pareto"] = [{"cause": c, "count": n} for c, n in summary.pareto]
    return d


def format_text(summary: BatchSummary) -> str:
    lines = [
        f"units {summary.units}   pass {summary.passed}   fail {summary.failed}   "
        f"error {summary.errors}   yield {summary.yield_pct:.1f} %",
        "",
        "failure Pareto:",
        *(f"  {n:5d}  {cause}" for cause, n in summary.pareto),
        "" if summary.pareto else "  (none)",
        f"{'measurement':40s} {'n':>5s} {'mean':>10s} {'std':>9s} {'lo':>8s} {'hi':>8s} "
        f"{'Cp':>6s} {'Cpk':>6s} {'fails':>5s}",
    ]

    def f(v: float | None, w: int, d: int = 3) -> str:
        return f"{'':>{w}s}" if v is None else f"{v:>{w}.{d}f}"

    for m in summary.measurements:
        cap = m.capability
        lines.append(
            f"{m.step_id + '.' + m.name:40s} {m.n:5d} {f(m.mean, 10)} {f(m.std, 9)} "
            f"{f(m.lo, 8, 2)} {f(m.hi, 8, 2)} {f(cap.cp, 6, 2)} {f(cap.cpk, 6, 2)} {m.fails:5d}"
        )
    return "\n".join(lines)
