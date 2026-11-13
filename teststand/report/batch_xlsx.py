"""Batch report as an Excel workbook: summary, capability, Pareto, SPC and one row per unit."""

from __future__ import annotations

import io
import json
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from teststand.analysis.batch_report import control_chart, summarize
from teststand.storage.db import Database

HEAD = Font(bold=True)
HEAD_FILL = PatternFill("solid", fgColor="DDDDDD")
BAD = Font(color="B00020", bold=True)


def _table(ws: Worksheet, header: list[str], rows: list[list[Any]]) -> None:
    ws.append(header)
    for c in ws[ws.max_row]:
        c.font, c.fill = HEAD, HEAD_FILL
    for r in rows:
        ws.append(r)
    ws.freeze_panes = f"A{ws.max_row - len(rows) + 1}"
    for i, h in enumerate(header, 1):
        width = max([len(str(h))] + [len(f"{r[i - 1]}") for r in rows[:200] if i <= len(r)])
        ws.column_dimensions[get_column_letter(i)].width = min(60, max(8, width + 2))


def _r(v: float | None, d: int = 4) -> float | None:
    return None if v is None else round(v, d)


def batch_workbook(db: Database, batch_id: int) -> bytes:
    batch = db.conn.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
    if batch is None:
        raise KeyError(batch_id)
    s = summarize(db, batch_id)
    wb = Workbook()

    ws = wb.create_sheet("Summary")
    wb.remove(wb.worksheets[0])
    params = json.loads(batch["params_json"] or "{}")
    rows: list[list[Any]] = [
        ["batch", batch_id],
        ["started", batch["started_at"]],
        ["finished", batch["finished_at"]],
        ["sequence", batch["sequence"]],
        ["seed", batch["seed"]],
        *[[k, json.dumps(v) if isinstance(v, dict | list) else v] for k, v in params.items()],
        ["units tested", s.units],
        ["pass", s.passed],
        ["fail", s.failed],
        ["error", s.errors],
        ["first-pass yield [%]", round(s.yield_pct, 2)],
    ]
    _table(ws, ["item", "value"], rows)

    spc: list[list[Any]] = []
    cap_rows: list[list[Any]] = []
    for m in s.measurements:
        c = m.capability
        cap_rows.append(
            [
                m.step_id,
                m.name,
                m.unit,
                m.lo,
                m.hi,
                m.n,
                _r(m.mean),
                _r(m.std),
                _r(m.min),
                _r(m.max),
                m.fails,
                _r(c.cp, 3),
                _r(c.cpk, 3),
            ]
        )
        if m.lo is None and m.hi is None:
            continue
        ch = control_chart(db, batch_id, m.step_id, m.name)
        alarms = ch["alarms"]
        first = alarms[0] if alarms else None
        spc.append(
            [
                m.step_id,
                m.name,
                _r(ch["cl"]),
                _r(ch["ucl"]),
                _r(ch["lcl"]),
                len(alarms),
                ch["serials"][first["index"]] if first else "",
                first["text"] if first else "",
            ]
        )

    ws = wb.create_sheet("Capability")
    _table(
        ws,
        [
            "step",
            "measurement",
            "unit",
            "lo",
            "hi",
            "n",
            "mean",
            "std",
            "min",
            "max",
            "fails",
            "Cp",
            "Cpk",
        ],
        cap_rows,
    )
    for row in ws.iter_rows(min_row=2):
        cpk = row[12].value
        if isinstance(cpk, float) and cpk < 1.0:
            row[12].font = BAD

    ws = wb.create_sheet("Pareto")
    _table(ws, ["failure cause", "units"], [[c, n] for c, n in s.pareto])

    ws = wb.create_sheet("SPC")
    _table(
        ws,
        [
            "step",
            "measurement",
            "CL",
            "UCL",
            "LCL",
            "rule violations",
            "first alarm at",
            "first rule",
        ],
        spc,
    )

    ws = wb.create_sheet("Units")
    keys = [(m.step_id, m.name) for m in s.measurements]
    values: dict[tuple[str, str, str], float] = {}
    for serial, step, name, value in db.conn.execute(
        "SELECT u.serial, s.step_id, s.name, s.value FROM step_results s "
        "JOIN units u ON u.id = s.unit_id WHERE u.batch_id = ? AND s.value IS NOT NULL",
        (batch_id,),
    ):
        values[(serial, step, name)] = value
    units = sorted(db.units(limit=1_000_000, batch_id=batch_id), key=lambda u: u["serial"])
    _table(
        ws,
        ["serial", "verdict", "fail reason"] + [f"{st}.{n}" for st, n in keys],
        [
            [u["serial"], u["verdict"], u["fail_reason"] or ""]
            + [values.get((u["serial"], st, n)) for st, n in keys]
            for u in units
        ],
    )
    for row in ws.iter_rows(min_row=2, max_col=2):
        if row[1].value != "PASS":
            row[1].font = BAD

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
