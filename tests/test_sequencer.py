"""Sequencer against a live simulator: verdicts, policies, emergency path, storage, events."""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from typing import Any

import pytest

from teststand.core.events import EventBus
from teststand.core.limits import Verdict
from teststand.core.sequence import load_sequence, parse_sequence
from teststand.core.sequencer import Sequencer, State
from teststand.hal.interfaces import AxisState
from teststand.hal.station import Station
from teststand.storage.db import Database

REPO = Path(__file__).resolve().parents[1]

SHORT = """
name: short
steps:
  - id: power_on
    use: power_on
    limits: {idle_current_a: {lo: 0.3, hi: 0.4}}
    on_fail: abort
  - id: home
    use: home
    limits: {homing_time_s: {hi: 5}}
  - id: accuracy
    use: position_accuracy
    params: {targets_mm: [20, 120], repeats: 2}
    limits: {bidirectional_um: {hi: 10}}
  - id: power_off
    use: power_off
"""


@pytest.fixture
def db() -> Database:
    return Database(":memory:")


def make(station: Station, text: str, db: Database, bus: EventBus | None = None) -> Sequencer:
    return Sequencer(station, parse_sequence(text), db=db, bus=bus)


async def test_full_sequence_passes_and_is_stored(station: Station, db: Database) -> None:
    bus = EventBus()
    events: list[dict[str, Any]] = []
    bus.subscribe(events.append)
    seq = Sequencer(station, load_sequence(REPO / "sequences" / "linear_axis.yaml"), db=db, bus=bus)
    r = await seq.run_unit("SN000417", seed=1)

    assert r.verdict is Verdict.PASS, r.fail_reason
    assert [s.step_id for s in r.steps] == [s.id for s in seq.sequence.steps]
    assert r.notes["instruments"]["PSU"].startswith("TESTSTAND,SIM-PSU1")

    unit = db.unit(r.unit_id or 0)
    assert unit is not None
    assert unit["verdict"] == "PASS" and unit["serial"] == "SN000417"
    assert unit["sequence_hash"] == seq.sequence.source_hash
    names = {row["name"] for row in db.step_results(r.unit_id or 0)}
    assert {"idle_current_a", "bidirectional_um", "temp_rise_c", "off_current_a"} <= names

    log = db.protocol_log(r.unit_id or 0)
    assert len(log) > 100
    assert {row["step_id"] for row in log if row["dir"] == "tx"} >= {"power_on", "thermal_soak"}
    assert all(row["unit_id"] == r.unit_id for row in log)

    states = [e["state"] for e in events if e["type"] == "state"]
    assert states == ["LOADING", "SCANNING", "TESTING", "UNLOADING", "DONE"]
    assert sum(1 for e in events if e["type"] == "step" and e["event"] == "end") == 7
    assert any(e["type"] == "log" and e["dir"] == "rx" for e in events)
    assert seq.state is State.IDLE


async def test_measurement_fail_with_continue(station: Station, db: Database) -> None:
    await station.sim.set_fault("BACKLASH", 25)
    r = await make(station, SHORT, db).run_unit("SN1")
    assert r.verdict is Verdict.FAIL
    assert r.fail_reason == "accuracy: bidirectional_um"
    assert [s.verdict for s in r.steps][-1] is Verdict.PASS  # power_off still ran


async def test_fail_with_abort_skips_rest_and_makes_safe(station: Station, db: Database) -> None:
    text = SHORT.replace("{lo: 0.3, hi: 0.4}", "{lo: 0.5, hi: 0.6}")
    r = await make(station, text, db).run_unit("SN2")
    assert r.verdict is Verdict.FAIL
    assert [s.verdict for s in r.steps] == [Verdict.FAIL] + [Verdict.SKIPPED] * 3
    assert await station.psu.measure_voltage() == 0.0  # emergency path switched the supply off
    rows = db.step_results(r.unit_id or 0)
    assert [row["verdict"] for row in rows][-3:] == ["SKIPPED"] * 3


async def test_error_takes_emergency_path(station: Station, db: Database) -> None:
    # Homing without power: the drive refuses to enable (ERR 19) -> step ERROR -> unit ERROR.
    text = "name: e\nsteps:\n  - {id: home, use: home}\n  - {id: shutdown, use: power_off}\n"
    seq = make(station, text, db)
    r = await seq.run_unit("SN3")
    assert r.verdict is Verdict.ERROR
    assert r.fail_reason is not None and "ERR 19" in r.fail_reason
    assert r.steps[1].verdict is Verdict.SKIPPED
    log = db.protocol_log(r.unit_id or 0)
    assert any("EMERGENCY" in (row["text"] or "") for row in log)
    assert any(row["channel"] == "safety" and row["text"] == "PSU1:OUTP OFF" for row in log)
    assert db.unit(r.unit_id or 0)["verdict"] == "ERROR"  # type: ignore[index]


async def test_step_timeout_and_retries(station: Station, db: Database) -> None:
    text = (
        "name: t\nsteps:\n  - {id: power_on, use: power_on}\n  - {id: home, use: home}\n"
        "  - {id: soak, use: thermal_soak, params: {cycles: 400}, timeout_s: 0.05, retries: 2}\n"
    )
    r = await make(station, text, db).run_unit("SN4")
    assert r.verdict is Verdict.ERROR
    soak = r.steps[2]
    assert soak.attempts == 3
    assert soak.error == "timeout after 0.05 s"


async def test_operator_abort(station: Station, db: Database) -> None:
    await station.sim.realtime(1.0)  # slow enough to abort during homing
    seq = make(station, SHORT, db)
    task = asyncio.create_task(seq.run_unit("SN5"))
    while seq.state is not State.TESTING:
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.5)
    seq.abort()
    r = await task
    assert r.verdict is Verdict.ABORTED
    assert await station.axis.state() is AxisState.DISABLED
    assert db.unit(r.unit_id or 0)["fail_reason"] == "aborted by operator"  # type: ignore[index]


async def test_same_seed_same_measurements(station: Station, db: Database) -> None:
    async def once() -> list[float]:
        await station.sim.reset()
        await station.sim.seed(7)
        r = await make(station, SHORT, db).run_unit("SN6")
        return [m.value for s in r.steps for m in s.measurements]

    assert await once() == await once()


async def test_step_timeout_wins_over_a_swallowed_cancellation() -> None:
    # Python 3.11: a wait_for nested in the step can swallow the cancellation when its future
    # completes in the same loop iteration; the step timeout must still be reported.
    from teststand.core.sequencer import _run_with_timeout

    stopped = False

    async def stubborn() -> int:
        nonlocal stopped
        with contextlib.suppress(asyncio.CancelledError):  # swallowed once, like the 3.11 race
            await asyncio.sleep(10)
        try:
            await asyncio.sleep(10)
        finally:
            stopped = True
        return 1

    with pytest.raises(TimeoutError):
        await _run_with_timeout(stubborn(), 0.02)
    assert stopped
    assert await _run_with_timeout(asyncio.sleep(0, result=7), 1.0) == 7
