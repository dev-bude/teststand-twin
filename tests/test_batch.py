"""Batch runner: reproducibility across worker counts, storage, summary."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from teststand.analysis.batch_report import format_text, summarize, to_dict
from teststand.batch.parts import draw_params, unit_seed
from teststand.batch.runner import BatchConfig, BatchRunner
from teststand.hal.sim_process import find_simulator
from teststand.storage.db import Database


@pytest.fixture(autouse=True)
def _need_sim() -> Iterator[None]:
    try:
        find_simulator()
    except FileNotFoundError:
        pytest.skip("teststand-sim not built")
    yield


def test_part_draws_are_per_unit() -> None:
    assert draw_params(7, 3) == draw_params(7, 3)
    assert draw_params(7, 3) != draw_params(7, 4)
    assert draw_params(7, 3) != draw_params(8, 3)
    assert set(draw_params(1, 0)) >= {"backlash_m", "coulomb_N", "enc_scale_err"}
    assert 0 <= unit_seed(1, 10**6) < 2**32


def results(db: Database, batch_id: int) -> dict[str, list[tuple[str, float]]]:
    rows = db.conn.execute(
        "SELECT u.serial, s.step_id || '.' || s.name, s.value FROM step_results s "
        "JOIN units u ON u.id = s.unit_id WHERE u.batch_id = ? AND s.name IS NOT NULL "
        "ORDER BY u.serial, s.id",
        (batch_id,),
    ).fetchall()
    out: dict[str, list[tuple[str, float]]] = {}
    for serial, name, value in rows:
        out.setdefault(serial[-5:], []).append((name, value))  # unit index part of the serial
    return out


async def test_same_seed_same_results_whatever_the_worker_count() -> None:
    db = Database(":memory:")
    a = await BatchRunner(BatchConfig(units=6, seed=11, workers=1, store_log=False), db).run()
    b = await BatchRunner(BatchConfig(units=6, seed=11, workers=3, store_log=False), db).run()
    c = await BatchRunner(BatchConfig(units=6, seed=12, workers=2, store_log=False), db).run()
    ra, rb, rc = results(db, a), results(db, b), results(db, c)
    assert len(ra) == 6
    assert ra == rb
    assert ra != rc
    assert db.conn.execute("SELECT COUNT(*) FROM protocol_log").fetchone()[0] == 0


async def test_batch_is_stored_and_summarised() -> None:
    db = Database(":memory:")
    events: list[dict[str, object]] = []
    runner = BatchRunner(BatchConfig(units=4, seed=3, workers=2), db)
    runner.bus.subscribe(events.append)
    batch_id = await runner.run()
    batch = db.conn.execute(
        "SELECT units, seed, finished_at FROM batches WHERE id = ?", (batch_id,)
    ).fetchone()
    assert tuple(batch)[:2] == (4, 3) and batch[2] is not None
    units = db.units(batch_id=batch_id)
    assert len(units) == 4 and all(u["params_json"] for u in units)
    assert db.conn.execute("SELECT COUNT(*) FROM protocol_log").fetchone()[0] > 0
    progress = [e for e in events if e["type"] == "batch_progress"]
    assert progress[-1]["done"] == 4 and progress[-1].get("finished")

    s = summarize(db, batch_id)
    assert s.units == 4 and s.passed + s.failed + s.errors == 4
    names = {f"{m.step_id}.{m.name}" for m in s.measurements}
    assert "position_accuracy.bidirectional_um" in names
    d = to_dict(s)
    assert {"yield_pct", "pareto", "measurements"} <= set(d)
    assert "yield" in format_text(s)
