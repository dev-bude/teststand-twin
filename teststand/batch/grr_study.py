"""Gage R&R study on the twin: does the measurement system separate good parts from bad ones?

Crossed design: ``parts`` virtual parts (drawn like batch parts), ``appraisers`` measuring
stations, ``trials`` repeats. A trial is a full cell cycle — the part is picked, clamped,
measured and unloaded again — with fresh measurement noise (new simulator seed) but the same
part parameters and serial. Appraisers differ in the alignment of their reference sensor
(``ref_scale_err``, a cosine error of the interferometer mount): ``misalignment_ppm = 0`` is a
well set-up gauge, larger values show how a mounting error turns into reproducibility error.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from teststand.analysis.grr import GrrResult, gage_rr
from teststand.batch.parts import draw_params, unit_seed
from teststand.core.events import EventBus
from teststand.core.handling import CellHandling
from teststand.core.sequence import load_sequence
from teststand.core.sequencer import Sequencer
from teststand.hal.sim_process import REPO_ROOT, SimProcess
from teststand.hal.station import connect_station


@dataclass
class GrrConfig:
    parts: int = 10
    appraisers: int = 3
    trials: int = 2
    seed: int = 1
    workers: int = 4
    misalignment_ppm: float = 0.0
    step: str = "position_accuracy"
    measurement: str = "scale_error_ppm"
    sequence: Path = REPO_ROOT / "sequences" / "grr_check.yaml"

    def alignment(self, appraiser: int) -> float:
        """Reference scale error of each appraiser's station: 0, +m, -0.8 m, +0.5 m, ..."""
        pattern = [0.0, 1.0, -0.8, 0.5, -0.3]
        return pattern[appraiser % len(pattern)] * self.misalignment_ppm * 1e-6


async def run_grr(cfg: GrrConfig) -> dict[str, Any]:
    jobs: asyncio.Queue[tuple[int, int, int]] = asyncio.Queue()
    for i in range(cfg.parts):
        for j in range(cfg.appraisers):
            for t in range(cfg.trials):
                jobs.put_nowait((i, j, t))
    values: dict[tuple[int, int, int], float] = {}
    sequence = load_sequence(cfg.sequence)

    async def worker() -> None:
        proc = await asyncio.to_thread(lambda: SimProcess(mode="lockstep", seed=cfg.seed).start())
        station = await connect_station(proc.host, proc.control_port, timeout=5.0)
        seq = Sequencer(station, sequence, bus=EventBus(), store_log=False)
        handling = CellHandling(station, slot=1)
        try:
            await station.sim.bench(False)
            while True:
                try:
                    i, j, t = jobs.get_nowait()
                except asyncio.QueueEmpty:
                    return
                serial = f"GRR-P{i + 1:02d}"
                params = {**draw_params(cfg.seed, i), "ref_scale_err": cfg.alignment(j)}
                await station.sim.seed(unit_seed(cfg.seed * 7 + j * 101 + t * 13 + 5, i))
                await station.sim.load_tray(1, serial, params)
                r = await seq.run_unit(
                    serial, load=handling.load, scan=handling.scan, unload=handling.unload
                )
                found = [
                    m.value
                    for s in r.steps
                    if s.step_id == cfg.step
                    for m in s.measurements
                    if m.name == cfg.measurement
                ]
                if not found:
                    raise RuntimeError(
                        f"{serial}: no {cfg.measurement} ({r.verdict.value}: {r.fail_reason})"
                    )
                values[(i, j, t)] = found[0]
        finally:
            seq.close()
            await station.close()
            proc.stop()

    await asyncio.gather(*(worker() for _ in range(max(1, min(cfg.workers, jobs.qsize())))))
    data = [
        [[values[(i, j, t)] for t in range(cfg.trials)] for j in range(cfg.appraisers)]
        for i in range(cfg.parts)
    ]
    result: GrrResult = gage_rr(data)
    return {
        "config": {k: (str(v) if isinstance(v, Path) else v) for k, v in asdict(cfg).items()},
        "alignment_ppm": [cfg.alignment(j) * 1e6 for j in range(cfg.appraisers)],
        "data": data,
        "result": asdict(result),
    }
