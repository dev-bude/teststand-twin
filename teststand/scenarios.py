"""Demo scenarios (B1): scripted runs with narration, fault timing and expected outcome.

A scenario file (``scenarios/*.yaml``) says which unit to test (with part parameters), when to
inject which simulator fault, and what must happen. The same runner serves the CLI, the UI and
pytest, so every scenario is also an integration test.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from teststand.core.events import EventBus
from teststand.core.handling import CellHandling
from teststand.core.limits import Verdict
from teststand.core.sequence import Sequence
from teststand.core.sequencer import Sequencer, UnitResult
from teststand.hal.station import Station
from teststand.storage.db import Database

SCENARIO_DIR = Path(__file__).resolve().parents[1] / "scenarios"


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class UnitSpec(_Model):
    serial: str = "SN000001"
    slot: int = Field(default=1, ge=1, le=8)
    params: dict[str, float] = Field(default_factory=dict)


class FaultSpec(_Model):
    at: str = Field(default="start", pattern=r"^(start|step:[a-z][a-z0-9_]*)$")
    set: str
    value: float | None = None


class Expect(_Model):
    verdict: Verdict
    reason_contains: str | None = None
    log_contains: str | None = None
    bins: tuple[int, int] | None = None  # (pass, fail) after the run


class Retest(_Model):
    expect: Expect


class Scenario(_Model):
    name: str
    title: str
    narration: list[str] = Field(default_factory=list)
    seed: int = 1
    cell: bool = True
    unit: UnitSpec = Field(default_factory=lambda: UnitSpec())
    faults: list[FaultSpec] = Field(default_factory=list)
    expect: Expect
    recover_and_retest: Retest | None = None


def load_scenario(path: str | Path) -> Scenario:
    return Scenario.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


def scenario_files(directory: Path = SCENARIO_DIR) -> list[Path]:
    return sorted(directory.glob("*.yaml"))


@dataclass
class ScenarioResult:
    scenario: Scenario
    results: list[UnitResult] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.failures


async def run_scenario(
    sc: Scenario,
    station: Station,
    sequence: Sequence,
    *,
    db: Database | None = None,
    bus: EventBus | None = None,
    sequencer: Sequencer | None = None,
    pause_before_recovery_s: float = 0.0,
) -> ScenarioResult:
    """Run one scenario. Pass the caller's ``sequencer`` when one already exists for this
    station: a second sequencer would subscribe to the same tap and log every line twice."""
    bus = bus or EventBus()
    log_lines: list[str] = []
    unsubscribe = station.tap.subscribe(lambda ev: log_lines.append(ev.text))
    own_sequencer = sequencer is None
    if sequencer is None:
        sequencer = Sequencer(station, sequence, db=db, bus=bus)
    handling = CellHandling(station, slot=sc.unit.slot)
    out = ScenarioResult(sc)
    bus.publish(
        {
            "type": "scenario",
            "event": "start",
            "name": sc.name,
            "title": sc.title,
            "narration": sc.narration,
        }
    )
    try:
        await station.sim.reset()
        await station.sim.seed(sc.seed)
        await station.sim.bench(not sc.cell)

        async def inject(at: str) -> None:
            for f in sc.faults:
                if f.at == at:
                    await station.sim.set_fault(f.set, f.value)
                    bus.publish({"type": "scenario", "event": "fault", "name": f.set, "at": at})

        async def run_once() -> UnitResult:
            if sc.cell:
                await station.sim.clear_tray()
                await station.sim.load_tray(sc.unit.slot, sc.unit.serial, sc.unit.params)
            return await sequencer.run_unit(
                sc.unit.serial,
                seed=sc.seed,
                unit_params=sc.unit.params or None,
                load=handling.load if sc.cell else None,
                scan=handling.scan if sc.cell else None,
                unload=handling.unload if sc.cell else None,
                before_step=lambda step_id: inject(f"step:{step_id}"),
            )

        await inject("start")
        first = await run_once()
        out.results.append(first)
        await _check(sc.expect, first, station, log_lines, out.failures, "run 1")

        if sc.recover_and_retest is not None:
            # In the UI, hold the error state for a moment so a viewer sees what happened.
            if pause_before_recovery_s > 0:
                bus.publish({"type": "scenario", "event": "recovering", "name": sc.name})
                await asyncio.sleep(pause_before_recovery_s)
            await station.sim.clear_faults()
            await handling.recover()
            log_lines.clear()
            second = await run_once()
            out.results.append(second)
            await _check(
                sc.recover_and_retest.expect, second, station, log_lines, out.failures, "retest"
            )
    finally:
        unsubscribe()
        if own_sequencer:
            sequencer.close()
        bus.publish(
            {
                "type": "scenario",
                "event": "end",
                "name": sc.name,
                "passed": not out.failures,
                "failures": out.failures,
            }
        )
    return out


async def _check(
    exp: Expect,
    r: UnitResult,
    station: Station,
    log_lines: list[str],
    failures: list[str],
    label: str,
) -> None:
    if r.verdict is not exp.verdict:
        failures.append(
            f"{label}: verdict {r.verdict.value}, expected {exp.verdict.value} ({r.fail_reason})"
        )
    if exp.reason_contains and exp.reason_contains not in (r.fail_reason or ""):
        failures.append(f"{label}: reason {r.fail_reason!r} lacks {exp.reason_contains!r}")
    if exp.log_contains and not any(exp.log_contains in line for line in log_lines):
        failures.append(f"{label}: protocol log lacks {exp.log_contains!r}")
    if exp.bins is not None:
        bins = await station.sim.bins()
        if bins != exp.bins:
            failures.append(f"{label}: bins {bins}, expected {exp.bins}")


def describe(sc: Scenario) -> dict[str, Any]:
    return {"name": sc.name, "title": sc.title, "narration": sc.narration}
