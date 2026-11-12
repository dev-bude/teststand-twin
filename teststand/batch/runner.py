"""Monte Carlo batch: many virtual units through the full cell, in parallel simulators.

Parallelism is one LOCKSTEP simulator process per worker; the Python side is a single asyncio
loop (the work is in the simulators). Before each unit the worker reseeds its simulator with a
seed derived from (batch seed, unit index) — that resets the cell — and loads the unit with its
drawn part parameters into the tray. The full handling flow runs (pick, clamp, scan, test,
unload), so the robot and fixture are exercised for every unit.

Reproducibility: the same batch seed gives the same results per unit, independent of the
number of workers and of scheduling order.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from teststand.batch.parts import DRIFTS, PART_VARIATION, draw_params, unit_seed
from teststand.core.events import EventBus
from teststand.core.handling import CellHandling
from teststand.core.limits import Verdict
from teststand.core.sequence import Sequence, load_sequence
from teststand.core.sequencer import Sequencer
from teststand.hal.sim_process import REPO_ROOT, SimProcess
from teststand.hal.station import connect_station
from teststand.storage.db import Database

log = logging.getLogger(__name__)


@dataclass
class BatchConfig:
    units: int = 100
    seed: int = 1
    workers: int = 4
    sequence: Path = REPO_ROOT / "sequences" / "linear_axis.yaml"
    store_log: bool = True
    drift: str = "none"  # key of batch.parts.DRIFTS


@dataclass
class BatchProgress:
    batch_id: int
    total: int
    done: int = 0
    passed: int = 0
    failed: int = 0
    errors: int = 0

    def as_event(self) -> dict[str, Any]:
        return {
            "type": "batch_progress",
            "batch_id": self.batch_id,
            "total": self.total,
            "done": self.done,
            "passed": self.passed,
            "failed": self.failed,
            "errors": self.errors,
            "yield_pct": 100.0 * self.passed / self.done if self.done else 0.0,
        }


class BatchRunner:
    def __init__(self, cfg: BatchConfig, db: Database, bus: EventBus | None = None) -> None:
        self.cfg = cfg
        self.db = db
        self.bus = bus or EventBus()
        self.sequence: Sequence = load_sequence(cfg.sequence)
        self.progress: BatchProgress | None = None
        self._stop = False

    def abort(self) -> None:
        self._stop = True

    async def run(self, on_unit: Callable[[BatchProgress], None] | None = None) -> int:
        cfg = self.cfg
        batch_id = self.db.create_batch(
            seed=cfg.seed,
            units=cfg.units,
            sequence=self.sequence.name,
            params={
                "workers": cfg.workers,
                "drift": cfg.drift,
                "variation": {k: vars(v) for k, v in PART_VARIATION.items()},
            },
        )
        self.progress = BatchProgress(batch_id, cfg.units)
        self.bus.publish(self.progress.as_event())
        queue: asyncio.Queue[int] = asyncio.Queue()
        for i in range(cfg.units):
            queue.put_nowait(i)
        workers = max(1, min(cfg.workers, cfg.units))
        try:
            await asyncio.gather(
                *(self._worker(k, batch_id, queue, on_unit) for k in range(workers))
            )
        finally:
            self.db.finish_batch(batch_id)
        self.bus.publish({**self.progress.as_event(), "finished": True})
        return batch_id

    async def _worker(
        self,
        k: int,
        batch_id: int,
        queue: asyncio.Queue[int],
        on_unit: Callable[[BatchProgress], None] | None,
    ) -> None:
        proc = await asyncio.to_thread(
            lambda: SimProcess(mode="lockstep", seed=self.cfg.seed).start()
        )
        station = await connect_station(proc.host, proc.control_port, timeout=5.0)
        sequencer = Sequencer(
            station, self.sequence, db=self.db, bus=EventBus(), store_log=self.cfg.store_log
        )
        handling = CellHandling(station, slot=1)
        try:
            await station.sim.bench(False)
            while not self._stop:
                try:
                    i = queue.get_nowait()
                except asyncio.QueueEmpty:
                    return
                await self._unit(i, batch_id, station, sequencer, handling)
                assert self.progress is not None
                if on_unit:
                    on_unit(self.progress)
        finally:
            sequencer.close()
            await station.close()
            proc.stop()

    async def _unit(
        self, i: int, batch_id: int, station: Any, sequencer: Sequencer, handling: CellHandling
    ) -> None:
        cfg = self.cfg
        # The serial identifies the virtual part: same batch seed + index = same part (its model
        # is seeded from the serial), so a repeated batch re-tests the same parts.
        serial = f"MC{cfg.seed % 10000:04d}-{i + 1:05d}"
        params = draw_params(cfg.seed, i, drift=DRIFTS[cfg.drift])
        seed = unit_seed(cfg.seed, i)
        # SIM:SEED resets the whole cell (robot, fixture, bins, faults), so every unit starts
        # from the same defined state whatever happened to the previous one.
        await station.sim.seed(seed)
        await station.sim.load_tray(1, serial, params)
        result = await sequencer.run_unit(
            serial,
            batch_id=batch_id,
            seed=seed,
            unit_params=params,
            load=handling.load,
            scan=handling.scan,
            unload=handling.unload,
        )
        p = self.progress
        assert p is not None
        p.done += 1
        if result.verdict is Verdict.PASS:
            p.passed += 1
        elif result.verdict is Verdict.FAIL:
            p.failed += 1
        else:
            p.errors += 1
        self.bus.publish(p.as_event())
        log.debug("unit %s: %s", serial, result.verdict.value)
