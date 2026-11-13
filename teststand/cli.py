"""Command-line entry point: ``python -m teststand``.

``run`` tests one unit and prints the verdict; ``scenario`` plays the demo scenarios. By default
both start their own simulator in LOCKSTEP mode, so a run takes about a second of wall time.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import logging
import sys
from collections.abc import AsyncIterator
from pathlib import Path

from teststand import __version__
from teststand.core.handling import CellHandling
from teststand.core.limits import Verdict
from teststand.core.sequence import load_sequence
from teststand.core.sequencer import Sequencer, UnitResult
from teststand.hal.sim_process import REPO_ROOT, SimProcess
from teststand.hal.station import Station, connect_station
from teststand.report.html import render_unit_report
from teststand.scenarios import load_scenario, run_scenario, scenario_files
from teststand.storage.db import Database

DEFAULT_SEQUENCE = REPO_ROOT / "sequences" / "linear_axis.yaml"


def _parse_fault(text: str) -> tuple[str, float | None]:
    name, _, value = text.partition("=")
    return name.upper(), float(value) if value else None


@contextlib.asynccontextmanager
async def _station(sim: str | None, seed: int) -> AsyncIterator[Station]:
    """Connect to ``host:port`` or start a private LOCKSTEP simulator."""
    proc: SimProcess | None = None
    if sim is None:
        proc = SimProcess(mode="lockstep", seed=seed).start()
        host, port = proc.host, proc.control_port
    else:
        host, _, p = sim.partition(":")
        port = int(p or 5025)
    station = await connect_station(host, port)
    try:
        yield station
    finally:
        await station.close()
        if proc is not None:
            proc.stop()


async def _run(args: argparse.Namespace) -> int:
    sequence = load_sequence(args.sequence)
    db = Database(args.db)
    async with _station(args.sim, args.seed) as station:
        seq = Sequencer(station, sequence, db=db)
        try:
            await station.sim.seed(args.seed)
            params = json.loads(args.params) if args.params else None
            handling = CellHandling(station, slot=args.slot) if args.cell else None
            if handling is not None:
                await station.sim.bench(False)
                await station.sim.load_tray(args.slot, args.serial, params)
            for f in args.fault:
                await station.sim.set_fault(*_parse_fault(f))
            result = await seq.run_unit(
                args.serial,
                seed=args.seed,
                unit_params=params,
                load=handling.load if handling else None,
                scan=handling.scan if handling else None,
                unload=handling.unload if handling else None,
            )
        finally:
            seq.close()

    _print_result(result)
    if args.report and result.unit_id is not None:
        Path(args.report).write_text(render_unit_report(db, result.unit_id), encoding="utf-8")
        print(f"report: {args.report}")
    db.close()
    return 0 if result.verdict is Verdict.PASS else 1


async def _scenario(args: argparse.Namespace) -> int:
    files = scenario_files()
    if args.list or not args.name:
        for f in files:
            sc = load_scenario(f)
            print(f"  {sc.name:24s} {sc.title}")
        return 0
    chosen = (
        files if args.name == "all" else [f for f in files if load_scenario(f).name == args.name]
    )
    if not chosen:
        print(f"unknown scenario {args.name!r}", file=sys.stderr)
        return 2
    sequence = load_sequence(args.sequence)
    db = Database(args.db)
    failed = 0
    async with _station(args.sim, 1) as station:
        for f in chosen:
            sc = load_scenario(f)
            print(f"== {sc.title}")
            for line in sc.narration:
                print(f"   {line}")
            res = await run_scenario(sc, station, sequence, db=db)
            for r in res.results:
                print(
                    f"   unit {r.unit_id} {r.serial}: {r.verdict.value}"
                    + (f" ({r.fail_reason})" if r.fail_reason else "")
                )
            print(f"   {'OK' if res.passed else 'UNEXPECTED: ' + '; '.join(res.failures)}")
            failed += not res.passed
    db.close()
    return 1 if failed else 0


async def _batch(args: argparse.Namespace) -> int:
    import time

    from teststand.analysis.batch_report import control_chart, format_text, summarize
    from teststand.batch.runner import BatchConfig, BatchProgress, BatchRunner

    db = Database(args.db)
    cfg = BatchConfig(
        units=args.units,
        seed=args.seed,
        workers=args.workers,
        sequence=args.sequence,
        store_log=not args.no_log,
        drift=args.drift,
    )
    t0 = time.monotonic()

    def progress(p: BatchProgress) -> None:
        if p.done % max(1, p.total // 20) == 0 or p.done == p.total:
            rate = p.done / (time.monotonic() - t0)
            print(
                f"  {p.done:5d}/{p.total}  pass {p.passed}  fail {p.failed}  error {p.errors}"
                f"  ({rate:.1f} units/s)",
                flush=True,
            )

    batch_id = await BatchRunner(cfg, db).run(on_unit=progress)
    print(f"batch {batch_id} finished in {time.monotonic() - t0:.1f} s\n")
    summary = summarize(db, batch_id)
    print(format_text(summary))
    print("\nSPC (I-MR, limits from the first 25 units, Western Electric rules):")
    for m in summary.measurements:
        if m.lo is None and m.hi is None:
            continue
        chart = control_chart(db, batch_id, m.step_id, m.name)
        if chart["alarms"]:
            first = chart["alarms"][0]
            print(
                f"  {m.step_id}.{m.name}: {len(chart['alarms'])} alarm(s), first at unit "
                f"{first['index'] + 1}: rule {first['rule']} ({first['text']})"
            )
    print("  (no other alarms)")
    if args.xlsx:
        from teststand.report.batch_xlsx import batch_workbook

        Path(args.xlsx).write_bytes(batch_workbook(db, batch_id))
        print(f"\nworkbook: {args.xlsx}")
    db.close()
    return 0


async def _cycle(args: argparse.Namespace) -> int:
    from teststand.batch.cycle import compare

    r = await compare(args.units)
    for mode in ("sequential", "pipelined"):
        d = r[mode]
        util = ", ".join(f"{k} {100 * v:.0f} %" for k, v in d["utilisation"].items())
        print(
            f"{mode:11s} cycle {d['cycle_time_s']:6.2f} s   total {d['total_s']:6.1f} s   "
            f"utilisation: {util}"
        )
    print(f"pipelining: cycle time {r['cycle_time_gain_pct']:+.1f} % shorter")
    return 0


async def _grr(args: argparse.Namespace) -> int:
    from teststand.batch.grr_study import GrrConfig, run_grr

    cfg = GrrConfig(
        parts=args.parts,
        appraisers=args.appraisers,
        trials=args.trials,
        misalignment_ppm=args.misalignment_ppm,
        seed=args.seed,
    )
    r = (await run_grr(cfg))["result"]
    print(
        f"Gage R&R ({r['parts']} parts x {r['appraisers']} appraisers x {r['trials']} trials, "
        f"{cfg.step}.{cfg.measurement})"
    )
    print(f"  repeatability (EV)   {r['pct_repeatability']:6.1f} % of study variation")
    print(f"  reproducibility (AV) {r['pct_reproducibility']:6.1f} %")
    print(f"  part variation (PV)  {r['pct_part']:6.1f} %")
    print(f"  %GRR {r['pct_grr']:.1f} %   ndc {r['ndc']}   -> {r['verdict']}")
    return 0


def _print_result(r: UnitResult) -> None:
    for s in r.steps:
        print(
            f"  {s.step_id:20s} {s.verdict.value:8s} {s.duration_ms:6d} ms"
            + (f"  {s.error}" if s.error else "")
        )
        for m in s.measurements:
            lo = "" if m.lo is None else f"{m.lo:g}"
            hi = "" if m.hi is None else f"{m.hi:g}"
            lim = f"[{lo} .. {hi}]"
            print(f"      {m.name:24s} {m.value:12.4f} {m.unit:3s} {lim:18s} {m.verdict.value}")
    print(
        f"unit {r.unit_id} serial {r.serial}: {r.verdict.value}"
        + (f" ({r.fail_reason})" if r.fail_reason else "")
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="teststand")
    parser.add_argument("--version", action="version", version=f"teststand {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command")

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--sequence", type=Path, default=DEFAULT_SEQUENCE)
    common.add_argument("--db", default="teststand.db")
    common.add_argument("--sim", help="host:port of a running simulator (default: start one)")

    run = sub.add_parser("run", parents=[common], help="test one unit")
    run.add_argument("--serial", default="SN000001")
    run.add_argument("--seed", type=int, default=1)
    run.add_argument(
        "--cell",
        action="store_true",
        help="full cell cycle: tray -> robot -> fixture -> scanner -> bin",
    )
    run.add_argument("--slot", type=int, default=1, help="tray slot for --cell")
    run.add_argument("--params", help="part parameters as JSON, e.g. '{\"backlash_m\": 1.5e-5}'")
    run.add_argument(
        "--fault",
        action="append",
        default=[],
        metavar="NAME[=VALUE]",
        help="inject a simulator fault before the run (repeatable)",
    )
    run.add_argument("--report", help="write an HTML unit report to this file")

    serve = sub.add_parser("serve", help="start the web UI (and a simulator)")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--sim", help="host:port of a running simulator (default: start one)")
    serve.add_argument("--speed", type=float, default=2.0, help="simulation speed factor")
    serve.add_argument("--db", default="teststand.db")
    serve.add_argument("--sequence", type=Path, default=DEFAULT_SEQUENCE)

    batch = sub.add_parser("batch", help="Monte Carlo batch: many units in parallel simulators")
    batch.add_argument("--units", type=int, default=100)
    batch.add_argument("--seed", type=int, default=1)
    batch.add_argument("--workers", type=int, default=4)
    batch.add_argument("--xlsx", help="write the batch report as an Excel workbook")
    batch.add_argument(
        "--speed", default="max", help="accepted for compatibility; batches run LOCKSTEP"
    )
    batch.add_argument("--db", default="teststand.db")
    batch.add_argument("--sequence", type=Path, default=DEFAULT_SEQUENCE)
    batch.add_argument("--no-log", action="store_true", help="do not store the protocol log")
    batch.add_argument(
        "--drift",
        default="none",
        choices=["none", "backlash_wear", "encoder_drift", "guide_wear"],
        help="slow process drift over the batch (for SPC demos)",
    )

    cyc = sub.add_parser("cycle", help="cycle-time study: sequential vs pipelined handling")
    cyc.add_argument("--units", type=int, default=5)

    grr = sub.add_parser("grr", help="Gage R&R study of the positioning measurement")
    grr.add_argument("--parts", type=int, default=10)
    grr.add_argument("--appraisers", type=int, default=3)
    grr.add_argument("--trials", type=int, default=2)
    grr.add_argument(
        "--misalignment-ppm",
        type=float,
        default=0.0,
        help="reference sensor misalignment between stations",
    )
    grr.add_argument("--seed", type=int, default=1)

    scen = sub.add_parser("scenario", parents=[common], help="play demo scenarios")
    scen.add_argument("name", nargs="?", help="scenario name or 'all'")
    scen.add_argument("--list", action="store_true")

    args = parser.parse_args(argv)
    # Windows consoles default to a legacy code page; narration and units use UTF-8.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    if args.command == "run":
        if args.params and not args.cell:
            parser.error("--params needs --cell (part parameters travel with the unit)")
        return asyncio.run(_run(args))
    if args.command == "scenario":
        return asyncio.run(_scenario(args))
    if args.command == "cycle":
        return asyncio.run(_cycle(args))
    if args.command == "grr":
        return asyncio.run(_grr(args))
    if args.command == "batch":
        return asyncio.run(_batch(args))
    if args.command == "serve":
        import uvicorn

        from teststand.api.app import create_app
        from teststand.api.runtime import RuntimeConfig

        cfg = RuntimeConfig(sim=args.sim, speed=args.speed, db_path=args.db, sequence=args.sequence)
        print(f"teststand UI: http://{args.host}:{args.port}/")
        uvicorn.run(create_app(cfg), host=args.host, port=args.port, log_level="warning")
        return 0
    parser.print_help(sys.stderr)
    return 2
