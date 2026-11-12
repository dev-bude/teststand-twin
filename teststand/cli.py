"""Command-line entry point: ``python -m teststand``.

``run`` tests one unit and prints the verdict; by default it starts its own simulator in
LOCKSTEP mode, so a full run takes well under a second of wall time.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from teststand import __version__
from teststand.core.limits import Verdict
from teststand.core.sequence import load_sequence
from teststand.core.sequencer import Sequencer, UnitResult
from teststand.hal.sim_process import REPO_ROOT, SimProcess
from teststand.hal.station import connect_station
from teststand.report.html import render_unit_report
from teststand.storage.db import Database

DEFAULT_SEQUENCE = REPO_ROOT / "sequences" / "linear_axis.yaml"


def _parse_fault(text: str) -> tuple[str, float | None]:
    name, _, value = text.partition("=")
    return name.upper(), float(value) if value else None


async def _run(args: argparse.Namespace) -> int:
    sequence = load_sequence(args.sequence)
    db = Database(args.db)
    proc: SimProcess | None = None
    if args.sim is None:
        proc = SimProcess(mode="lockstep", seed=args.seed).start()
        host, port = proc.host, proc.control_port
    else:
        host, _, p = args.sim.partition(":")
        port = int(p or 5025)
    station = await connect_station(host, port)
    seq = Sequencer(station, sequence, db=db)
    try:
        if args.sim is None:
            await station.sim.seed(args.seed)
        for f in args.fault:
            await station.sim.set_fault(*_parse_fault(f))
        result = await seq.run_unit(args.serial, seed=args.seed)
    finally:
        seq.close()
        await station.close()
        if proc is not None:
            proc.stop()

    _print_result(result)
    if args.report and result.unit_id is not None:
        Path(args.report).write_text(render_unit_report(db, result.unit_id), encoding="utf-8")
        print(f"report: {args.report}")
    db.close()
    return 0 if result.verdict is Verdict.PASS else 1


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

    run = sub.add_parser("run", help="test one unit")
    run.add_argument("--serial", default="SN000001")
    run.add_argument("--sequence", type=Path, default=DEFAULT_SEQUENCE)
    run.add_argument("--db", default="teststand.db")
    run.add_argument("--seed", type=int, default=1)
    run.add_argument("--sim", help="host:port of a running simulator (default: start one)")
    run.add_argument(
        "--fault",
        action="append",
        default=[],
        metavar="NAME[=VALUE]",
        help="inject a simulator fault before the run (repeatable)",
    )
    run.add_argument("--report", help="write an HTML unit report to this file")

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    if args.command == "run":
        return asyncio.run(_run(args))
    parser.print_help(sys.stderr)
    return 2
