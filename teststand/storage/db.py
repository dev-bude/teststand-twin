"""SQLite storage for units, step results, the protocol log and telemetry snapshots."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from importlib import resources
from pathlib import Path
from typing import Any

from teststand.core.step import Measurement
from teststand.hal.tap import ProtocolEvent


def _now() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


@dataclass(frozen=True)
class UnitMeta:
    serial: str
    sequence: str
    sequence_hash: str
    sim_version: str = ""
    config_hash: str = ""
    seed: int | None = None
    batch_id: int | None = None
    params: dict[str, Any] | None = None


class Database:
    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        schema = resources.files("teststand.storage").joinpath("schema.sql").read_text("utf-8")
        self.conn.executescript(schema)
        self._log_buffer: list[tuple[Any, ...]] = []

    def close(self) -> None:
        self.flush_log()
        self.conn.close()

    # ---- writes -------------------------------------------------------------------------------

    def create_batch(self, *, seed: int, units: int, sequence: str, params: dict[str, Any]) -> int:
        cur = self.conn.execute(
            "INSERT INTO batches(started_at, seed, units, sequence, params_json) "
            "VALUES (?, ?, ?, ?, ?)",
            (_now(), seed, units, sequence, json.dumps(params)),
        )
        self.conn.commit()
        return int(cur.lastrowid or 0)

    def finish_batch(self, batch_id: int) -> None:
        self.conn.execute("UPDATE batches SET finished_at = ? WHERE id = ?", (_now(), batch_id))
        self.conn.commit()

    def create_unit(self, meta: UnitMeta) -> int:
        cur = self.conn.execute(
            "INSERT INTO units(batch_id, serial, started_at, params_json, sequence, sequence_hash,"
            " sim_version, config_hash, seed) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                meta.batch_id,
                meta.serial,
                _now(),
                json.dumps(meta.params) if meta.params is not None else None,
                meta.sequence,
                meta.sequence_hash,
                meta.sim_version,
                meta.config_hash,
                meta.seed,
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid or 0)

    def finish_unit(
        self, unit_id: int, verdict: str, fail_reason: str | None, notes: dict[str, Any]
    ) -> None:
        self.flush_log()
        self.conn.execute(
            "UPDATE units SET finished_at = ?, verdict = ?, fail_reason = ?, notes_json = ? "
            "WHERE id = ?",
            (_now(), verdict, fail_reason, json.dumps(notes), unit_id),
        )
        self.conn.commit()

    def add_step_result(
        self,
        unit_id: int,
        step_id: str,
        verdict: str,
        duration_ms: int,
        measurements: Sequence[Measurement],
        error: str | None = None,
    ) -> None:
        rows: list[tuple[Any, ...]] = [
            (
                unit_id,
                step_id,
                m.name,
                m.value,
                m.unit,
                m.lo,
                m.hi,
                m.verdict.value,
                duration_ms,
                error,
            )
            for m in measurements
        ]
        if not rows:
            rows = [(unit_id, step_id, None, None, None, None, None, verdict, duration_ms, error)]
        self.conn.executemany(
            "INSERT INTO step_results(unit_id, step_id, name, value, unit, lo, hi, verdict,"
            " duration_ms, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        self.conn.commit()

    def add_log(self, ev: ProtocolEvent) -> None:
        """Buffered; flushed in batches and when a unit finishes."""
        self._log_buffer.append(
            (
                ev.unit_id,
                ev.ts.isoformat(timespec="milliseconds"),
                ev.sim_t,
                ev.dir,
                ev.device,
                ev.text,
                ev.latency_ms,
                ev.level,
                ev.step_id,
                ev.channel,
            )
        )
        if len(self._log_buffer) >= 500:
            self.flush_log()

    def flush_log(self) -> None:
        if not self._log_buffer:
            return
        self.conn.executemany(
            "INSERT INTO protocol_log(unit_id, ts, sim_t, dir, device, text, latency_ms, level,"
            " step_id, channel) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            self._log_buffer,
        )
        self.conn.commit()
        self._log_buffer.clear()

    def add_telemetry(self, unit_id: int, frames: Iterable[dict[str, Any]]) -> None:
        self.conn.executemany(
            "INSERT INTO telemetry(unit_id, sim_t, frame_json) VALUES (?, ?, ?)",
            [(unit_id, float(f.get("t", 0.0)), json.dumps(f)) for f in frames],
        )
        self.conn.commit()

    # ---- reads --------------------------------------------------------------------------------

    def unit(self, unit_id: int) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM units WHERE id = ?", (unit_id,)).fetchone()
        return dict(row) if row else None

    def units(self, limit: int = 100, batch_id: int | None = None) -> list[dict[str, Any]]:
        if batch_id is None:
            rows = self.conn.execute("SELECT * FROM units ORDER BY id DESC LIMIT ?", (limit,))
        else:
            rows = self.conn.execute(
                "SELECT * FROM units WHERE batch_id = ? ORDER BY id LIMIT ?", (batch_id, limit)
            )
        return [dict(r) for r in rows]

    def step_results(self, unit_id: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM step_results WHERE unit_id = ? ORDER BY id", (unit_id,)
        )
        return [dict(r) for r in rows]

    def protocol_log(self, unit_id: int, limit: int | None = None) -> list[dict[str, Any]]:
        self.flush_log()
        sql = "SELECT * FROM protocol_log WHERE unit_id = ? ORDER BY id"
        args: tuple[Any, ...] = (unit_id,)
        if limit is not None:
            sql += " LIMIT ?"
            args += (limit,)
        return [dict(r) for r in self.conn.execute(sql, args)]

    def telemetry(self, unit_id: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT frame_json FROM telemetry WHERE unit_id = ? ORDER BY sim_t", (unit_id,)
        )
        return [json.loads(r[0]) for r in rows]
