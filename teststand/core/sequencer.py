"""Sequencer: runs a sequence for one unit and owns the unit state machine.

::

    IDLE → LOADING → SCANNING → TESTING → UNLOADING → DONE
              └──────────┴──────────┴──────────┴──→ ERROR | ABORTED

Rules (SPEC 8.2):

* per step: timeout, retries, ``on_fail: continue | abort``;
* any error (exception, timeout, communication failure) takes the **emergency path** — drive off,
  supply off (robot abort from M5) over the safety connection — and the cause is recorded;
* verdict PASS only if every non-informational measurement passed and no error occurred.

Every state change and step result is published on the event bus; every protocol line is tagged
with the unit and step through the tap context.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, TypeVar

from teststand.core.events import EventBus
from teststand.core.limits import Verdict, check
from teststand.core.sequence import OnFail, Sequence, StepSpec
from teststand.core.step import Measurement, StepContext
from teststand.hal.station import Station
from teststand.hal.tap import ProtocolEvent
from teststand.storage.db import Database, UnitMeta

log = logging.getLogger(__name__)

_T = TypeVar("_T")


class State(StrEnum):
    IDLE = "IDLE"
    LOADING = "LOADING"
    SCANNING = "SCANNING"
    TESTING = "TESTING"
    UNLOADING = "UNLOADING"
    DONE = "DONE"
    ERROR = "ERROR"
    ABORTED = "ABORTED"


@dataclass
class StepResult:
    step_id: str
    verdict: Verdict
    measurements: list[Measurement] = field(default_factory=list)
    duration_ms: int = 0
    attempts: int = 0
    error: str | None = None


@dataclass
class UnitResult:
    unit_id: int | None
    serial: str
    verdict: Verdict
    fail_reason: str | None
    steps: list[StepResult]
    notes: dict[str, Any] = field(default_factory=dict)


# Hooks for the handling flow (robot, fixture, scanner) added in M5. A hook may return the
# scanned serial number.
HandlingHook = Callable[[], Awaitable[str | None]]


async def _run_with_timeout(coro: Coroutine[Any, Any, _T], timeout_s: float) -> _T:
    """Like ``asyncio.wait_for``, but the timeout always wins.

    On Python 3.11 a ``wait_for`` nested inside the awaited coroutine can swallow the cancellation
    when its own future completes in the same loop iteration; the step then runs to the end and
    the timeout is lost. Here the step is cancelled until it has really stopped.
    """
    task = asyncio.ensure_future(coro)
    try:
        done, _ = await asyncio.wait({task}, timeout=timeout_s)
        if done:
            return task.result()
        raise TimeoutError
    finally:
        while not task.done():
            task.cancel()
            await asyncio.wait({task}, timeout=0.05)
        if not task.cancelled():
            task.exception()  # mark as retrieved


class Sequencer:
    def __init__(
        self,
        station: Station,
        sequence: Sequence,
        *,
        bus: EventBus | None = None,
        db: Database | None = None,
        store_log: bool = True,
    ) -> None:
        self.station = station
        self.sequence = sequence
        self.bus = bus or EventBus()
        self.db = db
        self.store_log = store_log
        self.state = State.IDLE
        self._abort_requested = False
        self._task: asyncio.Task[Any] | None = None
        self._unsubscribe = station.tap.subscribe(self._on_protocol_event)

    def close(self) -> None:
        self._unsubscribe()

    # ---- control ------------------------------------------------------------------------------

    def abort(self) -> None:
        """Request an abort; the running unit stops at once and takes the emergency path."""
        self._abort_requested = True
        if self._task is not None and not self._task.done():
            self._task.cancel()

    async def run_unit(
        self,
        serial: str,
        *,
        batch_id: int | None = None,
        seed: int | None = None,
        unit_params: dict[str, Any] | None = None,
        load: HandlingHook | None = None,
        scan: HandlingHook | None = None,
        unload: Callable[[Verdict], Awaitable[None]] | None = None,
        before_step: Callable[[str], Awaitable[None]] | None = None,
    ) -> UnitResult:
        self._abort_requested = False
        self._task = asyncio.current_task()
        unit_id = None
        if self.db is not None:
            unit_id = self.db.create_unit(
                UnitMeta(
                    serial=serial,
                    sequence=self.sequence.name,
                    sequence_hash=self.sequence.source_hash,
                    seed=seed,
                    batch_id=batch_id,
                    params=unit_params,
                )
            )
        results: list[StepResult] = []
        notes: dict[str, Any] = {}
        verdict = Verdict.PASS
        fail_reason: str | None = None
        self._publish({"type": "unit", "event": "start", "unit_id": unit_id, "serial": serial})

        with self.station.tap.context(unit_id=unit_id):
            try:
                self._set_state(State.LOADING, unit_id)
                if load is not None:
                    await load()
                self._set_state(State.SCANNING, unit_id)
                if scan is not None:
                    serial = await scan() or serial
                self._set_state(State.TESTING, unit_id)
                verdict, fail_reason = await self._run_steps(
                    unit_id, serial, results, notes, before_step
                )
                if verdict is not Verdict.ERROR:
                    self._set_state(State.UNLOADING, unit_id)
                    if unload is not None:
                        await unload(verdict)
                    self._set_state(State.DONE, unit_id)
            except asyncio.CancelledError:
                if not self._abort_requested:
                    raise
                verdict, fail_reason = Verdict.ABORTED, "aborted by operator"
                await self._emergency(fail_reason)
                self._set_state(State.ABORTED, unit_id)
            except Exception as e:
                verdict, fail_reason = Verdict.ERROR, f"{self.state.value.lower()}: {e}"
                await self._emergency(fail_reason)
                self._set_state(State.ERROR, unit_id)
            finally:
                self._task = None

        # Steps that never ran are recorded as skipped, so a report always lists the full plan.
        done = {r.step_id for r in results}
        for spec in self.sequence.steps:
            if spec.id not in done:
                skipped = StepResult(spec.id, Verdict.SKIPPED)
                results.append(skipped)
                self._record_step(unit_id, skipped)

        if self.db is not None and unit_id is not None:
            self.db.finish_unit(unit_id, verdict.value, fail_reason, notes)
        self._publish(
            {
                "type": "unit",
                "event": "end",
                "unit_id": unit_id,
                "serial": serial,
                "verdict": verdict.value,
                "fail_reason": fail_reason,
            }
        )
        self.state = State.IDLE
        return UnitResult(unit_id, serial, verdict, fail_reason, results, notes)

    # ---- internals ----------------------------------------------------------------------------

    async def _run_steps(
        self,
        unit_id: int | None,
        serial: str,
        results: list[StepResult],
        notes: dict[str, Any],
        before_step: Callable[[str], Awaitable[None]] | None,
    ) -> tuple[Verdict, str | None]:
        verdict, fail_reason = Verdict.PASS, None
        for spec in self.sequence.steps:
            if before_step is not None:
                await before_step(spec.id)
            res = await self._run_step(spec, unit_id, serial, notes)
            results.append(res)
            self._record_step(unit_id, res)
            if res.verdict is Verdict.ERROR:
                reason = f"{spec.id}: {res.error}"
                await self._emergency(reason)
                self._set_state(State.ERROR, unit_id)
                return Verdict.ERROR, reason
            if res.verdict is Verdict.FAIL:
                if verdict is Verdict.PASS:
                    failed = [m.name for m in res.measurements if m.verdict is Verdict.FAIL]
                    verdict, fail_reason = Verdict.FAIL, f"{spec.id}: {', '.join(failed)}"
                if spec.on_fail is OnFail.ABORT:
                    # Leave the DUT in a safe state; the remaining steps are skipped.
                    await self._emergency(f"{spec.id} failed with on_fail=abort")
                    return verdict, fail_reason
        return verdict, fail_reason

    async def _run_step(
        self, spec: StepSpec, unit_id: int | None, serial: str, notes: dict[str, Any]
    ) -> StepResult:
        step = spec.build()
        ctx = StepContext(
            station=self.station,
            unit_id=unit_id,
            serial=serial,
            step_id=spec.id,
            log=logging.getLogger(f"teststand.step.{spec.id}"),
            notes=notes,
        )
        result = StepResult(spec.id, Verdict.ERROR)
        with self.station.tap.context(step_id=spec.id):
            for attempt in range(1, spec.retries + 2):
                if attempt > 1:
                    # The previous attempt may have been cut off mid-motion: start from a known
                    # state, not from whatever the interrupted attempt left running.
                    with contextlib.suppress(Exception):
                        await self.station.wait_idle()
                self._publish(
                    {
                        "type": "step",
                        "event": "start",
                        "unit_id": unit_id,
                        "step_id": spec.id,
                        "attempt": attempt,
                        "sim_t": self._sim_t(),
                    }
                )
                t0 = time.perf_counter()
                try:
                    readings = await _run_with_timeout(step.run(ctx), spec.timeout_s)
                    measurements = [
                        Measurement(
                            r.name,
                            r.value,
                            r.unit,
                            spec.limits[r.name].lo if r.name in spec.limits else None,
                            spec.limits[r.name].hi if r.name in spec.limits else None,
                            check(spec.limits.get(r.name), r.value),
                        )
                        for r in readings
                    ]
                    missing = set(spec.limits) - {m.name for m in measurements}
                    if missing:
                        raise RuntimeError(f"step produced no value for {sorted(missing)}")
                    failed = any(m.verdict is Verdict.FAIL for m in measurements)
                    result = StepResult(
                        spec.id,
                        Verdict.FAIL if failed else Verdict.PASS,
                        measurements,
                        int((time.perf_counter() - t0) * 1000),
                        attempt,
                    )
                except TimeoutError:
                    result = StepResult(
                        spec.id,
                        Verdict.ERROR,
                        [],
                        int((time.perf_counter() - t0) * 1000),
                        attempt,
                        f"timeout after {spec.timeout_s} s",
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    log.warning("step %s attempt %d: %s", spec.id, attempt, e)
                    result = StepResult(
                        spec.id,
                        Verdict.ERROR,
                        [],
                        int((time.perf_counter() - t0) * 1000),
                        attempt,
                        f"{type(e).__name__}: {e}",
                    )
                self._publish(self._step_event(unit_id, result, self._sim_t()))
                if result.verdict is Verdict.PASS:
                    break
        return result

    async def _emergency(self, reason: str) -> None:
        log.error("emergency path: %s", reason)
        self.station.tap.emit(
            "evt", f"EMERGENCY: {reason}", device="SEQ", level="error", sim_t=self._sim_t()
        )
        with contextlib.suppress(Exception):
            failed = await self.station.emergency_stop()
            for f in failed:
                self.station.tap.emit(
                    "evt", f"emergency action failed: {f}", device="SEQ", level="error"
                )

    def _record_step(self, unit_id: int | None, res: StepResult) -> None:
        if self.db is not None and unit_id is not None:
            self.db.add_step_result(
                unit_id,
                res.step_id,
                res.verdict.value,
                res.duration_ms,
                res.measurements,
                res.error,
            )

    def _set_state(self, state: State, unit_id: int | None) -> None:
        self.state = state
        self.station.tap.emit("evt", f"state {state.value}", device="SEQ", sim_t=self._sim_t())
        self._publish({"type": "state", "state": state.value, "unit_id": unit_id})

    @staticmethod
    def _step_event(unit_id: int | None, r: StepResult, sim_t: float | None) -> dict[str, Any]:
        return {
            "type": "step",
            "event": "end",
            "sim_t": sim_t,
            "unit_id": unit_id,
            "step_id": r.step_id,
            "verdict": r.verdict.value,
            "attempt": r.attempts,
            "duration_ms": r.duration_ms,
            "error": r.error,
            "measurements": [
                {
                    "name": m.name,
                    "value": m.value,
                    "unit": m.unit,
                    "lo": m.lo,
                    "hi": m.hi,
                    "verdict": m.verdict.value,
                }
                for m in r.measurements
            ],
        }

    def _on_protocol_event(self, ev: ProtocolEvent) -> None:
        if self.store_log and self.db is not None and ev.unit_id is not None:
            self.db.add_log(ev)
        self._publish(
            {
                "type": "log",
                "ts": ev.ts.strftime("%H:%M:%S.%f")[:-3],
                "sim_t": ev.sim_t,
                "dir": ev.dir,
                "device": ev.device,
                "text": ev.text,
                "latency_ms": None if ev.latency_ms is None else round(ev.latency_ms, 2),
                "level": ev.level,
                "channel": ev.channel,
                "step_id": ev.step_id,
                "unit_id": ev.unit_id,
            }
        )

    def _publish(self, event: dict[str, Any]) -> None:
        self.bus.publish(event)

    def _sim_t(self) -> float | None:
        """Latest simulation time seen on the control connection (for sequencer events)."""
        return self.station.sim.c.last_sim_t
