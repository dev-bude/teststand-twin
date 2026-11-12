"""Every demo scenario is an integration test (B1): full cell, live simulator, expected outcome."""

from __future__ import annotations

from pathlib import Path

import pytest

from teststand.core.events import EventBus
from teststand.core.handling import CellHandling
from teststand.core.limits import Verdict
from teststand.core.sequence import load_sequence, parse_sequence
from teststand.core.sequencer import Sequencer
from teststand.hal.station import Station
from teststand.scenarios import load_scenario, run_scenario, scenario_files
from teststand.storage.db import Database

REPO = Path(__file__).resolve().parents[1]
FILES = scenario_files()


def test_scenarios_exist_and_validate() -> None:
    names = [load_scenario(f).name for f in FILES]
    assert len(names) >= 9
    assert len(set(names)) == len(names)


@pytest.mark.parametrize("path", FILES, ids=[f.stem for f in FILES])
async def test_scenario(station: Station, path: Path) -> None:
    sc = load_scenario(path)
    bus = EventBus()
    events: list[dict[str, object]] = []
    bus.subscribe(events.append)
    res = await run_scenario(
        sc,
        station,
        load_sequence(REPO / "sequences" / "linear_axis.yaml"),
        db=Database(":memory:"),
        bus=bus,
    )
    assert res.passed, res.failures
    kinds = [(e["type"], e.get("event")) for e in events if e["type"] == "scenario"]
    assert kinds[0] == ("scenario", "start") and kinds[-1] == ("scenario", "end")


SHORT = """
name: short
steps:
  - {id: power_on, use: power_on}
  - {id: home, use: home}
  - {id: power_off, use: power_off}
"""


async def test_cell_flow_moves_unit_and_records_serial_from_scanner(station: Station) -> None:
    db = Database(":memory:")
    await station.sim.bench(False)
    await station.sim.load_tray(2, "SN777", {"backlash_m": 6e-6})
    handling = CellHandling(station, slot=2)
    seq = Sequencer(station, parse_sequence(SHORT), db=db)
    r = await seq.run_unit(
        "unknown", load=handling.load, scan=handling.scan, unload=handling.unload
    )
    assert r.verdict is Verdict.PASS
    assert r.serial == "SN777"  # from the scanner, not the caller
    assert await station.sim.bins() == (1, 0)
    assert await station.sim.tray() == [None] * 8
    # The robot parks at HOME after the unit, not over the bin it dropped it in.
    assert await station.robot.c.query_text("ROBOT1:POS?") == "300.0,200.0,UP"  # type: ignore[attr-defined]
    tx = [row["text"] for row in db.protocol_log(r.unit_id or 0) if row["dir"] == "tx"]
    order = [
        next(i for i, t in enumerate(tx) if t.startswith(p))
        for p in (
            "ROBOT1:PICK 2",
            "FIXTURE1:CLAMP",
            "SCAN1:READ?",
            "PSU1:VOLT",
            "FIXTURE1:UNCLAMP",
            "ROBOT1:PLACE BIN_PASS",
        )
    ]
    assert order == sorted(order)


async def test_handling_error_records_state_and_stops_robot(station: Station) -> None:
    await station.sim.bench(False)
    await station.sim.load_tray(1, "SN1")
    await station.sim.set_fault("CLAMP_FAIL")
    handling = CellHandling(station)
    db = Database(":memory:")
    r = await Sequencer(station, parse_sequence(SHORT), db=db).run_unit(
        "SN1", load=handling.load, scan=handling.scan, unload=handling.unload
    )
    assert r.verdict is Verdict.ERROR
    assert r.fail_reason == "loading: ERR 18 clamp fault"
    assert all(s.verdict is Verdict.SKIPPED for s in r.steps)
    log = db.protocol_log(r.unit_id or 0)
    safety = [row["text"] for row in log if row["channel"] == "safety" and row["dir"] == "tx"]
    assert safety[:3] == ["ROBOT1:ABORT", "DUT:AXIS:ENABLE OFF", "PSU1:OUTP OFF"]
    # Recovery clears the cell: the unclamped unit goes to the FAIL bin.
    await handling.recover()
    assert await station.sim.bins() == (0, 1)
