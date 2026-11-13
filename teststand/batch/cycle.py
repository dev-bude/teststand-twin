"""Cycle-time study: the same cell run sequentially and pipelined, recorded as a Gantt chart.

Sequential: load unit k (tray -> fixture, clamp), test, unload (unclamp, fixture -> bin), then k+1.
Pipelined: while unit k is tested, the robot (on its own connection) stages unit k+1 from the
tray into the BUFFER nest; after the test only the swap is left (unload k, BUFFER -> fixture).

Device-scoped waits (``ROBOT1:OPC?`` vs ``DUT:AXIS:OPC?``) keep robot and tester from waiting on
each other; every operation is recorded as a span [t0, t1] on one resource (robot, fixture,
tester). Cycle time = mean interval between consecutive units leaving the cell.

Clock: REALTIME at an accelerated speed, not LOCKSTEP. In LOCKSTEP time only advances inside a
wait, so one actor's wait stalls the other (the simulator serves one request at a time) and the
overlap disappears — measured: pipelining came out 8 % *slower*. Real concurrency needs a running
clock, as in a real cell. Results therefore vary slightly from run to run; the study compares the
structure of the two flows, not micro-numbers.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from teststand.core.events import EventBus
from teststand.core.limits import Verdict
from teststand.core.sequence import load_sequence
from teststand.core.sequencer import Sequencer
from teststand.hal.scpi_client import ScpiClient, parse_float
from teststand.hal.sim_driver import SimFixture, SimRobot
from teststand.hal.sim_process import REPO_ROOT, SimProcess
from teststand.hal.station import Station, connect_station

QUICK_SEQUENCE = REPO_ROOT / "sequences" / "quick_check.yaml"


@dataclass
class Span:
    resource: str  # robot | fixture | tester
    label: str
    unit: int
    t0: float
    t1: float


@dataclass
class CycleResult:
    mode: str
    units: int
    spans: list[Span] = field(default_factory=list)
    done_at: list[float] = field(default_factory=list)
    verdicts: list[str] = field(default_factory=list)

    @property
    def cycle_time(self) -> float:
        d = self.done_at
        return (d[-1] - d[0]) / (len(d) - 1) if len(d) > 1 else (d[0] if d else 0.0)

    @property
    def total(self) -> float:
        return max((s.t1 for s in self.spans), default=0.0)

    def utilisation(self) -> dict[str, float]:
        total = self.total or 1.0
        busy: dict[str, float] = {}
        for s in self.spans:
            busy[s.resource] = busy.get(s.resource, 0.0) + (s.t1 - s.t0)
        return {k: v / total for k, v in busy.items()}

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "units": self.units,
            "cycle_time_s": self.cycle_time,
            "total_s": self.total,
            "utilisation": self.utilisation(),
            "done_at": self.done_at,
            "verdicts": self.verdicts,
            "spans": [asdict(s) for s in self.spans],
        }


class _Recorder:
    def __init__(self, result: CycleResult, clock: ScpiClient) -> None:
        self.result = result
        self.clock = clock

    async def now(self) -> float:
        return await self.clock.query("SIM:TIME?", parse_float)

    async def span(
        self, resource: str, label: str, unit: int, op: Callable[[], Awaitable[None]]
    ) -> None:
        t0 = await self.now()
        await op()
        self.result.spans.append(Span(resource, label, unit, t0, await self.now()))


async def _robot(robot: SimRobot, action: str, where: str = "") -> None:
    if action == "home":
        await robot.home()
    elif action == "pick":
        await robot.pick(where)
    else:
        await robot.place(where)
    if not await robot.wait(60.0):
        raise RuntimeError(f"robot {action} {where} did not finish")


async def _fixture(fixture: SimFixture, clamp: bool) -> None:
    await (fixture.clamp() if clamp else fixture.unclamp())
    if not await fixture.wait(10.0):
        raise RuntimeError("fixture did not finish")


async def run_cycle(
    units: int, mode: str, sequence: Path = QUICK_SEQUENCE, speed: float = 10.0
) -> CycleResult:
    if mode not in ("sequential", "pipelined"):
        raise ValueError(mode)
    proc = await asyncio.to_thread(lambda: SimProcess(mode="realtime", seed=1).start())
    station: Station = await connect_station(proc.host, proc.control_port, timeout=10.0)
    # The robot gets its own connection so it can work while the tester waits on its axis.
    rclient = ScpiClient(
        proc.host, proc.control_port, tap=station.tap, channel="robot", timeout=10.0
    )
    await rclient.connect()
    robot, fixture = SimRobot(rclient), SimFixture(rclient)
    result = CycleResult(mode, units)
    rec = _Recorder(result, rclient)
    seq = Sequencer(station, load_sequence(sequence), bus=EventBus(), store_log=False)
    try:
        await station.sim.bench(False)
        await station.sim.realtime(speed)
        for k in range(min(units, 8)):
            await station.sim.load_tray(k + 1, f"CY-{k + 1:02d}")

        async def load_from(source: str, k: int) -> None:
            await rec.span(
                "robot", f"pick {source.lower()}", k, lambda: _robot(robot, "pick", source)
            )
            await rec.span("robot", "place fixture", k, lambda: _robot(robot, "place", "FIXTURE"))
            await rec.span("fixture", "clamp", k, lambda: _fixture(fixture, True))

        async def unload(k: int, verdict: Verdict) -> None:
            await rec.span("fixture", "unclamp", k, lambda: _fixture(fixture, False))
            await rec.span("robot", "pick fixture", k, lambda: _robot(robot, "pick", "FIXTURE"))
            bin_ = "BIN_PASS" if verdict is Verdict.PASS else "BIN_FAIL"
            await rec.span(
                "robot", f"place {bin_.lower()}", k, lambda: _robot(robot, "place", bin_)
            )
            result.done_at.append(await rec.now())

        async def test(k: int) -> Verdict:
            t0 = await rec.now()
            r = await seq.run_unit(f"CY-{k + 1:02d}", scan=station.scanner.read)
            result.spans.append(Span("tester", f"test CY-{k + 1:02d}", k, t0, await rec.now()))
            result.verdicts.append(r.verdict.value)
            return r.verdict

        async def stage(k: int) -> None:
            await rec.span(
                "robot", f"pick slot {k + 1}", k, lambda: _robot(robot, "pick", str(k + 1))
            )
            await rec.span("robot", "place buffer", k, lambda: _robot(robot, "place", "BUFFER"))
            await rec.span("robot", "home", k, lambda: _robot(robot, "home"))

        n = min(units, 8)
        await load_from(str(1), 0)
        await rec.span("robot", "home", 0, lambda: _robot(robot, "home"))
        for k in range(n):
            if mode == "pipelined" and k + 1 < n:
                staging = asyncio.create_task(stage(k + 1))
                verdict = await test(k)
                await staging
                await unload(k, verdict)
                await load_from("BUFFER", k + 1)
                await rec.span("robot", "home", k + 1, lambda: _robot(robot, "home"))
            else:
                verdict = await test(k)
                await unload(k, verdict)
                if k + 1 < n:
                    await load_from(str(k + 2), k + 1)
                    await rec.span("robot", "home", k + 1, lambda: _robot(robot, "home"))
        return result
    finally:
        seq.close()
        await rclient.close()
        await station.close()
        proc.stop()


async def compare(units: int = 5) -> dict[str, Any]:
    seq_r, pipe_r = await asyncio.gather(
        run_cycle(units, "sequential"), run_cycle(units, "pipelined")
    )
    gain = (
        100.0 * (seq_r.cycle_time - pipe_r.cycle_time) / seq_r.cycle_time
        if seq_r.cycle_time
        else 0.0
    )
    return {
        "sequential": seq_r.as_dict(),
        "pipelined": pipe_r.as_dict(),
        "cycle_time_gain_pct": gain,
    }
