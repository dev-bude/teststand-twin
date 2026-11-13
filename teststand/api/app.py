"""FastAPI application: REST for actions and stored data, one WebSocket for live events."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from teststand.analysis.batch_report import control_chart, summarize, to_dict
from teststand.api.runtime import Busy, Runtime, RuntimeConfig
from teststand.hal.sim_process import REPO_ROOT
from teststand.report.html import render_unit_report

log = logging.getLogger(__name__)

WEB_DIR = REPO_ROOT / "web"


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    serial: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,32}$")
    slot: int = Field(default=1, ge=1, le=8)
    params: dict[str, float] = Field(default_factory=dict)


class FaultRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    on: bool = True
    value: float | None = None


class BatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    units: int = Field(default=100, ge=1, le=5000)
    seed: int = Field(default=1, ge=0, le=999_999)
    workers: int = Field(default=4, ge=1, le=16)
    store_log: bool = True
    drift: str = Field(default="none", pattern=r"^(none|backlash_wear|encoder_drift|guide_wear)$")


class CycleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    units: int = Field(default=5, ge=2, le=8)


class GrrRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parts: int = Field(default=10, ge=2, le=30)
    appraisers: int = Field(default=3, ge=1, le=5)
    trials: int = Field(default=2, ge=2, le=5)
    misalignment_ppm: float = Field(default=0.0, ge=0, le=200)
    seed: int = Field(default=1, ge=0, le=999_999)


class CommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    line: str = Field(min_length=1, max_length=200, pattern=r"^[ -~]+$")


class SpeedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    speed: float = Field(gt=0, le=100)


def create_app(cfg: RuntimeConfig | None = None, web_dir: Path = WEB_DIR) -> FastAPI:
    rt = Runtime(cfg or RuntimeConfig())

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await rt.start()
        try:
            yield
        finally:
            await rt.stop()

    app = FastAPI(title="teststand-twin", lifespan=lifespan)
    app.state.runtime = rt

    # ---- actions ------------------------------------------------------------------------------

    @app.post("/api/run")
    async def run(req: RunRequest) -> dict[str, Any]:
        try:
            serial = rt.run_unit(req.serial, req.slot, req.params)
        except Busy as e:
            raise HTTPException(409, str(e)) from e
        return {"started": True, "serial": serial}

    @app.post("/api/abort")
    async def abort() -> dict[str, Any]:
        rt.abort()
        return {"aborted": rt.busy}

    @app.post("/api/recover")
    async def recover() -> dict[str, Any]:
        try:
            await rt.recover()
        except Busy as e:
            raise HTTPException(409, str(e)) from e
        return {"recovered": True}

    @app.post("/api/faults")
    async def faults(req: FaultRequest) -> dict[str, Any]:
        try:
            active = await rt.set_fault(req.name.upper(), req.on, req.value)
        except KeyError as e:
            raise HTTPException(404, f"unknown fault {req.name}") from e
        return {"faults": active}

    @app.get("/api/faults")
    async def get_faults() -> dict[str, Any]:
        return {"faults": await rt.refresh_faults(), "available": rt.snapshot()["faults_available"]}

    @app.post("/api/speed")
    async def speed(req: SpeedRequest) -> dict[str, Any]:
        await rt.set_speed(req.speed)
        return {"speed": rt.speed}

    @app.get("/api/scenarios")
    async def scenarios() -> list[dict[str, Any]]:
        return list(rt.snapshot()["scenarios"])

    @app.post("/api/scenarios/{name}")
    async def scenario(name: str) -> dict[str, Any]:
        try:
            rt.run_scenario(name)
        except KeyError as e:
            raise HTTPException(404, f"unknown scenario {name}") from e
        except Busy as e:
            raise HTTPException(409, str(e)) from e
        return {"started": name}

    @app.post("/api/cycle")
    async def cycle(req: CycleRequest) -> dict[str, Any]:
        """Cycle-time study: sequential vs pipelined handling (own simulators)."""
        from teststand.batch.cycle import compare

        return await compare(req.units)

    @app.post("/api/grr")
    async def grr(req: GrrRequest) -> dict[str, Any]:
        """Gage R&R study on the twin (own simulators)."""
        from teststand.batch.grr_study import GrrConfig, run_grr

        cfg = GrrConfig(
            parts=req.parts,
            appraisers=req.appraisers,
            trials=req.trials,
            misalignment_ppm=req.misalignment_ppm,
            seed=req.seed,
        )
        return await run_grr(cfg)

    @app.post("/api/command")
    async def command(req: CommandRequest) -> dict[str, Any]:
        return await rt.command(req.line)

    @app.get("/api/state")
    async def state() -> dict[str, Any]:
        return rt.snapshot()

    # ---- stored data --------------------------------------------------------------------------

    def _db() -> Any:
        assert rt.db is not None
        return rt.db

    @app.get("/api/units")
    async def units(limit: int = 50) -> list[dict[str, Any]]:
        return list(_db().units(limit=limit))

    @app.get("/api/units/{unit_id}")
    async def unit(unit_id: int) -> dict[str, Any]:
        u = _db().unit(unit_id)
        if u is None:
            raise HTTPException(404, "unit not found")
        return {"unit": u, "steps": _db().step_results(unit_id)}

    @app.get("/api/units/{unit_id}/log")
    async def unit_log(unit_id: int) -> list[dict[str, Any]]:
        return list(_db().protocol_log(unit_id))

    @app.get("/api/units/{unit_id}/telemetry")
    async def unit_telemetry(unit_id: int) -> list[dict[str, Any]]:
        return list(_db().telemetry(unit_id))

    @app.get("/api/units/{unit_id}/report", response_class=HTMLResponse)
    async def unit_report(unit_id: int) -> str:
        try:
            return render_unit_report(_db(), unit_id)
        except KeyError as e:
            raise HTTPException(404, "unit not found") from e

    @app.post("/api/batch")
    async def batch(req: BatchRequest) -> dict[str, Any]:
        try:
            rt.start_batch(req.units, req.seed, req.workers, req.store_log, req.drift)
        except Busy as e:
            raise HTTPException(409, str(e)) from e
        return {"started": True}

    @app.post("/api/batch/stop")
    async def batch_stop() -> dict[str, Any]:
        rt.stop_batch()
        return {"stopping": rt.batch_running}

    @app.get("/api/batches")
    async def batches() -> list[dict[str, Any]]:
        rows = _db().conn.execute(
            "SELECT b.id, b.started_at, b.finished_at, b.seed, b.units, "
            "COUNT(u.id) AS done, SUM(u.verdict = 'PASS') AS passed "
            "FROM batches b LEFT JOIN units u ON u.batch_id = b.id GROUP BY b.id ORDER BY b.id DESC"
        )
        return [dict(r) for r in rows]

    @app.get("/api/batches/{batch_id}/stats")
    async def batch_stats(batch_id: int, bins: int = 30) -> dict[str, Any]:
        if _db().conn.execute("SELECT 1 FROM batches WHERE id = ?", (batch_id,)).fetchone() is None:
            raise HTTPException(404, "batch not found")
        return to_dict(summarize(_db(), batch_id, bins=max(5, min(bins, 100))))

    @app.get("/api/batches/{batch_id}/report.xlsx")
    async def batch_xlsx(batch_id: int) -> Response:
        from teststand.report.batch_xlsx import batch_workbook

        try:
            data = batch_workbook(_db(), batch_id)
        except KeyError:
            raise HTTPException(404, "batch not found") from None
        return Response(
            data,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"content-disposition": f'attachment; filename="batch-{batch_id}.xlsx"'},
        )

    @app.get("/api/batches/{batch_id}/spc")
    async def batch_spc(batch_id: int, step: str, name: str, baseline: int = 25) -> dict[str, Any]:
        chart = control_chart(_db(), batch_id, step, name, baseline_n=max(5, baseline))
        if not chart["values"]:
            raise HTTPException(404, "no values for this measurement")
        return chart

    # ---- live events --------------------------------------------------------------------------

    @app.websocket("/ws")
    async def ws(socket: WebSocket) -> None:
        await socket.accept()
        queue = rt.bus.queue(maxsize=5000)
        try:
            await socket.send_text(json.dumps(rt.snapshot()))
            while True:
                event = await queue.get()
                await socket.send_text(json.dumps(event, default=str))
        except (WebSocketDisconnect, RuntimeError, asyncio.CancelledError):
            pass
        finally:
            rt.bus.remove_queue(queue)

    if web_dir.exists():
        app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")
    return app
