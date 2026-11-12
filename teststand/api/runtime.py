"""Backend runtime: one simulator, one station, one sequencer, shared by the API and the UI.

UI actions that must work while a unit is running (fault toggles, speed, abort) go over the
station's *safety* connection; the *ctrl* connection may be blocked in ``*OPC?`` for seconds.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from teststand.core.events import Event, EventBus
from teststand.core.handling import CellHandling
from teststand.core.sequence import Sequence, load_sequence
from teststand.core.sequencer import Sequencer, State
from teststand.hal.scpi_client import CommError, ScpiClient
from teststand.hal.sim_driver import SimControl
from teststand.hal.sim_process import REPO_ROOT, SimProcess
from teststand.hal.station import Station, connect_station
from teststand.hal.telemetry import Frame, TelemetryReader
from teststand.scenarios import describe, load_scenario, run_scenario, scenario_files
from teststand.storage.db import Database

log = logging.getLogger(__name__)

FAULTS = [
    "ENC_NOISE",
    "BACKLASH",
    "FRICTION",
    "OVERHEAT",
    "PSU_DROPOUT",
    "COMM_DELAY",
    "COMM_TIMEOUT",
    "COMM_GARBAGE",
    "ROBOT_COLLISION",
    "CLAMP_FAIL",
    "SCAN_FAIL",
]
RECORD_HZ = 20.0


class Busy(Exception):
    pass


@dataclass
class RuntimeConfig:
    sim: str | None = None  # host:port of a running simulator; None = start one
    mode: str = "realtime"  # simulator clock for a started simulator
    speed: float = 2.0
    db_path: str = "teststand.db"
    sequence: Path = REPO_ROOT / "sequences" / "linear_axis.yaml"
    seed: int = 1


@dataclass
class Runtime:
    cfg: RuntimeConfig
    bus: EventBus = field(default_factory=EventBus)
    db: Database | None = None
    station: Station | None = None
    sequence: Sequence | None = None
    control: SimControl | None = None
    speed: float = 1.0
    current_unit: int | None = None
    _proc: SimProcess | None = None
    _task: asyncio.Task[Any] | None = None
    _sequencer: Sequencer | None = None
    _tele_task: asyncio.Task[None] | None = None
    _recording: list[Frame] = field(default_factory=list)
    _last_recorded: float = -1.0
    _faults: list[str] = field(default_factory=list)
    _last_frame: Frame = field(default_factory=dict)
    _ready_problem: str | None = None
    console: ScpiClient | None = None
    _batch_task: asyncio.Task[Any] | None = None
    _batch_runner: Any = None

    # ---- lifecycle ----------------------------------------------------------------------------

    async def start(self) -> None:
        if self.cfg.sim is None:
            self._proc = SimProcess(mode=self.cfg.mode, seed=self.cfg.seed).start()
            host, port, tele = self._proc.host, self._proc.control_port, self._proc.telemetry_port
        else:
            host, _, p = self.cfg.sim.partition(":")
            port = int(p or 5025)
            tele = port + 1
        self.db = Database(self.cfg.db_path)
        self.sequence = load_sequence(self.cfg.sequence)
        self.station = await connect_station(host, port)
        self.control = SimControl(self.station.safety)
        # Operator console: its own connection, so a manual command is never stuck behind
        # a test's *OPC?; its lines go through the same tap (logged, broadcast).
        self.console = ScpiClient(host, port, tap=self.station.tap, channel="console", timeout=5.0)
        await self.console.connect()
        await self.control.bench(False)
        if self.cfg.mode == "realtime":
            await self.set_speed(self.cfg.speed)
        self._sequencer = Sequencer(self.station, self.sequence, db=self.db, bus=self.bus)
        self.bus.subscribe(self._on_event)
        self._tele_task = asyncio.create_task(self._telemetry(host, tele))

    async def stop(self) -> None:
        if self._task is not None and not self._task.done():
            self.abort()
            with contextlib.suppress(BaseException):
                await self._task
        if self.batch_running:
            self.stop_batch()
            with contextlib.suppress(BaseException):
                await self._batch_task  # type: ignore[misc]
        if self._tele_task is not None:
            self._tele_task.cancel()
            with contextlib.suppress(BaseException):
                await self._tele_task
        if self._sequencer is not None:
            self._sequencer.close()
        if self.console is not None:
            await self.console.close()
        if self.station is not None:
            await self.station.close()
        if self.db is not None:
            self.db.close()
        if self._proc is not None:
            self._proc.stop()

    # ---- state for new clients ----------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    def snapshot(self) -> dict[str, Any]:
        assert self.sequence is not None
        return {
            "type": "hello",
            "sequence": self.sequence.name,
            "steps": [s.id for s in self.sequence.steps],
            "limits": {
                s.id: {k: v.model_dump() for k, v in s.limits.items()} for s in self.sequence.steps
            },
            "state": self._sequencer.state.value if self._sequencer else State.IDLE.value,
            "busy": self.busy,
            "unit_id": self.current_unit,
            "speed": self.speed,
            "faults_available": FAULTS,
            "faults": self._faults,
            "not_ready": self.not_ready(),
            "scenarios": [describe(load_scenario(f)) for f in scenario_files()],
        }

    # ---- actions ------------------------------------------------------------------------------

    def _start(self, coro: Any) -> None:
        if self.busy:
            coro.close()
            raise Busy("a unit is already running")
        self._task = asyncio.create_task(coro)

    def next_serial(self) -> str:
        assert self.db is not None
        row = self.db.conn.execute("SELECT COALESCE(MAX(id), 0) FROM units").fetchone()
        return f"SN{int(row[0]) + 1:06d}"

    def run_unit(self, serial: str | None, slot: int, params: dict[str, float]) -> str:
        problem = self.not_ready()
        if problem:
            raise Busy(f"cell not ready: {problem} - press Recover")
        serial = serial or self.next_serial()
        self._start(self._run_unit(serial, slot, params))
        return serial

    async def _run_unit(self, serial: str, slot: int, params: dict[str, float]) -> None:
        assert self.station is not None and self._sequencer is not None
        handling = CellHandling(self.station, slot=slot)
        try:
            await self.station.sim.clear_tray()
            await self.station.sim.load_tray(slot, serial, params)
            await self._sequencer.run_unit(
                serial,
                unit_params=params or None,
                load=handling.load,
                scan=handling.scan,
                unload=handling.unload,
            )
        except Exception as e:
            log.exception("run failed")
            self.bus.publish({"type": "error", "text": str(e)})

    def run_scenario(self, name: str) -> None:
        match = [f for f in scenario_files() if load_scenario(f).name == name]
        if not match:
            raise KeyError(name)
        self._start(self._run_scenario(match[0]))

    async def _run_scenario(self, path: Path) -> None:
        assert self.station is not None and self.sequence is not None
        try:
            await run_scenario(
                load_scenario(path),
                self.station,
                self.sequence,
                db=self.db,
                bus=self.bus,
                sequencer=self._sequencer,
                pause_before_recovery_s=3.0,
            )
        except Exception as e:
            log.exception("scenario failed")
            self.bus.publish({"type": "error", "text": str(e)})
        finally:
            # Scenarios reset the simulator; restore the UI speed.
            if self.cfg.mode == "realtime":
                with contextlib.suppress(Exception):
                    await self.set_speed(self.speed)

    def not_ready(self) -> str | None:
        """Why the cell cannot start a unit (the operator must press Recover), or None.

        Read from the latest telemetry frame: no commands, so no side effects on the cell
        (a scanner read would, for example, consume a SCAN_FAIL attempt)."""
        f = self._last_frame
        if not f or self.busy:
            return None  # during a run units are in the gripper/fixture on purpose
        if f.get("robot", {}).get("state") == "ERROR":
            return "robot in ERROR"
        if f.get("robot", {}).get("holding"):
            return "a unit is still in the gripper"
        fixture = f.get("fixture", {})
        if fixture.get("state") == "FAULT":
            return "fixture in FAULT"
        if fixture.get("unit"):
            return f"unit {fixture['unit']} still in the fixture"
        return None

    # ---- batch (own LOCKSTEP simulators, independent of the live cell) ------------------------

    @property
    def batch_running(self) -> bool:
        return self._batch_task is not None and not self._batch_task.done()

    def start_batch(
        self, units: int, seed: int, workers: int, store_log: bool, drift: str = "none"
    ) -> None:
        from teststand.batch.runner import BatchConfig, BatchRunner

        if self.batch_running:
            raise Busy("a batch is already running")
        assert self.db is not None
        cfg = BatchConfig(
            units=units,
            seed=seed,
            workers=workers,
            sequence=self.cfg.sequence,
            store_log=store_log,
            drift=drift,
        )
        self._batch_runner = BatchRunner(cfg, self.db, self.bus)
        self._batch_task = asyncio.create_task(self._run_batch())

    async def _run_batch(self) -> None:
        try:
            await self._batch_runner.run()
        except Exception as e:
            log.exception("batch failed")
            self.bus.publish({"type": "error", "text": f"batch: {e}"})

    def stop_batch(self) -> None:
        if self._batch_runner is not None:
            self._batch_runner.abort()

    async def command(self, line: str) -> dict[str, Any]:
        """Send one raw protocol line from the operator console and return the reply."""
        assert self.console is not None
        line = line.strip()
        # A blocking wait must not hold the console longer than the request allows.
        timeout = 30.0 if line.upper().startswith(("*OPC?", "SIM:WAIT")) else 5.0
        try:
            reply = await self.console.exchange(line, timeout)
        except CommError as e:
            return {"line": line, "reply": None, "error": str(e)}
        return {
            "line": line,
            "reply": reply.text,
            "sim_t": reply.sim_t,
            "latency_ms": round(reply.latency_ms, 2),
        }

    def abort(self) -> None:
        if self._sequencer is not None:
            self._sequencer.abort()

    async def recover(self) -> None:
        """Reset robot/fixture and clear a stranded unit (after an ERROR)."""
        assert self.station is not None
        if self.busy:
            raise Busy("a unit is running")
        await CellHandling(self.station).recover()

    async def set_speed(self, speed: float) -> None:
        assert self.control is not None
        await self.control.realtime(speed)
        self.speed = speed
        self.bus.publish({"type": "speed", "speed": speed})

    async def set_fault(self, name: str, on: bool, value: float | None = None) -> list[str]:
        assert self.control is not None
        if name not in FAULTS:
            raise KeyError(name)
        if on:
            await self.control.set_fault(name, value)
        else:
            await self.control.clear_faults([name])
        return await self.refresh_faults()

    async def refresh_faults(self) -> list[str]:
        assert self.control is not None
        self._faults = await self.control.faults()
        self.bus.publish({"type": "faults", "faults": self._faults})
        return self._faults

    # ---- telemetry ----------------------------------------------------------------------------

    async def _telemetry(self, host: str, port: int) -> None:
        while True:
            reader = TelemetryReader(host, port)
            try:
                async for frame in reader.frames():
                    self._on_frame(frame)
            except (ConnectionError, OSError) as e:
                log.warning("telemetry connection lost: %s", e)
            finally:
                await reader.close()
            await asyncio.sleep(0.5)

    def _on_frame(self, frame: Frame) -> None:
        self._last_frame = frame
        ready_now = self.not_ready()
        if ready_now != self._ready_problem:
            self._ready_problem = ready_now
            self.bus.publish({"type": "ready", "problem": ready_now})
        faults = frame.get("faults", [])
        if faults != self._faults:
            self._faults = list(faults)
            self.bus.publish({"type": "faults", "faults": self._faults})
        self.bus.publish({"type": "telemetry", **frame})
        if self.current_unit is not None:
            t = float(frame.get("t", 0.0))
            if t - self._last_recorded >= 1.0 / RECORD_HZ or t < self._last_recorded:
                self._recording.append(frame)
                self._last_recorded = t

    def _on_event(self, ev: Event) -> None:
        if ev.get("type") != "unit":
            return
        if ev.get("event") == "start":
            self.current_unit = ev.get("unit_id")
            self._recording = []
            self._last_recorded = -1.0
        elif ev.get("event") == "end":
            if self.db is not None and self.current_unit is not None and self._recording:
                self.db.add_telemetry(self.current_unit, self._recording)
            self._recording = []
            self.current_unit = None
