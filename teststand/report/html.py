"""Self-contained HTML report for one unit (B8): verdict, measurements as limit bars, log excerpt.

No external assets, so the file can be archived or mailed as is.
"""

from __future__ import annotations

import html
import json
from typing import Any

from teststand.storage.db import Database

_CSS = """
:root { --bg:#fff; --fg:#1d2330; --muted:#667085; --line:#e4e7ec; --pass:#12805c;
        --fail:#c4320a; --info:#475467; --bar:#eef1f5; --band:#d1fadf; --mark:#1d2330; }
@media (prefers-color-scheme: dark) {
  :root { --bg:#0f1218; --fg:#e6e9ef; --muted:#98a2b3; --line:#283041; --pass:#3ccb7f;
          --fail:#f97066; --info:#98a2b3; --bar:#1b2130; --band:#14432f; --mark:#e6e9ef; }
}
* { box-sizing:border-box }
body { margin:0; padding:24px 16px; background:var(--bg); color:var(--fg);
       font:14px/1.45 system-ui, -apple-system, Segoe UI, sans-serif }
main { max-width:960px; margin:0 auto }
h1 { font-size:22px; margin:0 0 4px } h2 { font-size:16px; margin:28px 0 8px }
.meta { color:var(--muted) } .meta span { margin-right:16px; white-space:nowrap }
.verdict { display:inline-block; padding:2px 10px; border-radius:4px; font-weight:600;
           color:#fff; margin-left:8px; font-size:14px; vertical-align:middle }
.PASS { background:var(--pass) } .FAIL, .ERROR, .ABORTED { background:var(--fail) }
.INFO, .SKIPPED { background:var(--info) }
table { width:100%; border-collapse:collapse } th, td { padding:6px 8px; text-align:left;
  border-bottom:1px solid var(--line); vertical-align:middle } th { color:var(--muted);
  font-weight:500 } td.num { font-variant-numeric:tabular-nums; text-align:right; white-space:nowrap }
.tag { font-size:12px; padding:1px 6px; border-radius:3px; color:#fff }
.bar { position:relative; height:10px; min-width:140px; background:var(--bar); border-radius:5px }
.band { position:absolute; top:0; bottom:0; background:var(--band); border-radius:5px }
.mark { position:absolute; top:-3px; width:3px; height:16px; background:var(--mark); border-radius:1px }
.mark.FAIL { background:var(--fail) }
.wrap { overflow-x:auto }
pre { font:12px/1.4 ui-monospace, Consolas, monospace; background:var(--bar); padding:12px;
      border-radius:6px; overflow-x:auto }
.tx { color:var(--muted) } .err { color:var(--fail) }
"""


def _bar(value: float, lo: float | None, hi: float | None, verdict: str) -> str:
    """Limit bar: green band = [lo, hi], marker = value. One-sided limits get a 0 bound."""
    if lo is None and hi is None:
        return ""
    a = lo if lo is not None else min(0.0, value)
    b = hi if hi is not None else max(0.0, value)
    span = (b - a) or 1.0
    vmin, vmax = min(a, value) - 0.15 * span, max(b, value) + 0.15 * span

    def pct(x: float) -> float:
        return 100.0 * (x - vmin) / (vmax - vmin)

    return (
        f'<div class="bar"><div class="band" style="left:{pct(a):.1f}%;'
        f'width:{pct(b) - pct(a):.1f}%"></div><div class="mark {verdict}" '
        f'style="left:calc({pct(value):.1f}% - 1px)"></div></div>'
    )


def _fmt(x: float | None) -> str:
    if x is None:
        return ""
    return f"{x:.4g}" if abs(x) < 1e4 else f"{x:.3e}"


def render_unit_report(db: Database, unit_id: int, log_lines: int = 400) -> str:
    unit = db.unit(unit_id)
    if unit is None:
        raise KeyError(f"unit {unit_id} not found")
    steps = db.step_results(unit_id)
    log = db.protocol_log(unit_id)
    notes: dict[str, Any] = json.loads(unit["notes_json"] or "{}")
    e = html.escape

    rows = []
    for r in steps:
        name = r["name"] or "—"
        bar = _bar(r["value"], r["lo"], r["hi"], r["verdict"]) if r["value"] is not None else ""
        rows.append(
            f"<tr><td>{e(r['step_id'])}</td><td>{e(name)}</td>"
            f"<td class=num>{_fmt(r['value'])} {e(r['unit'] or '')}</td>"
            f"<td class=num>{_fmt(r['lo'])}</td><td class=num>{_fmt(r['hi'])}</td>"
            f"<td>{bar}</td><td><span class='tag {r['verdict']}'>{r['verdict']}</span>"
            f"{' ' + e(r['error']) if r['error'] else ''}</td></tr>"
        )

    instruments = "".join(
        f"<tr><td>{e(k)}</td><td>{e(v)}</td></tr>" for k, v in notes.get("instruments", {}).items()
    )

    excerpt = []
    shown = log if len(log) <= log_lines else log[: log_lines // 2] + log[-log_lines // 2 :]
    for i, ev in enumerate(shown):
        if len(log) > log_lines and i == log_lines // 2:
            excerpt.append(f"… {len(log) - log_lines} lines omitted …")
        arrow = {"tx": "→", "rx": "←"}.get(ev["dir"], "•")
        cls = "err" if ev["level"] == "error" else ("tx" if ev["dir"] == "tx" else "")
        sim_t = f"{ev['sim_t']:9.3f}" if ev["sim_t"] is not None else " " * 9
        excerpt.append(
            f"<span class='{cls}'>{sim_t}  {arrow} {e(ev['device'] or ''):6s} "
            f"{e(ev['text'] or '')}</span>"
        )

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Unit {e(unit["serial"])}</title><style>{_CSS}</style></head>
<body><main>
<h1>Unit {e(unit["serial"])} <span class="verdict {unit["verdict"]}">{unit["verdict"]}</span></h1>
<div class="meta"><span>Unit #{unit_id}</span><span>Sequence {e(unit["sequence"] or "")}
 ({e(unit["sequence_hash"] or "")})</span><span>Started {e(unit["started_at"])}</span>
<span>Finished {e(unit["finished_at"] or "")}</span>
{f"<span>Seed {unit['seed']}</span>" if unit["seed"] is not None else ""}</div>
{f"<p><b>Reason:</b> {e(unit['fail_reason'])}</p>" if unit["fail_reason"] else ""}
<h2>Measurements</h2>
<div class="wrap"><table><thead><tr><th>Step</th><th>Measurement</th><th>Value</th>
<th>Lo</th><th>Hi</th><th>Limits</th><th>Verdict</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div>
{f"<h2>Instruments</h2><div class='wrap'><table>{instruments}</table></div>" if instruments else ""}
<h2>Protocol log ({len(log)} lines)</h2>
<pre>{chr(10).join(excerpt)}</pre>
</main></body></html>
"""
