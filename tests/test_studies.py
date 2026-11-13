"""Cycle-time and Gage R&R studies against real simulators."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from teststand.batch.cycle import compare
from teststand.batch.grr_study import GrrConfig, run_grr
from teststand.hal.sim_process import find_simulator


@pytest.fixture(autouse=True)
def _need_sim() -> Iterator[None]:
    try:
        find_simulator()
    except FileNotFoundError:
        pytest.skip("teststand-sim not built")
    yield


async def test_pipelining_shortens_the_cycle() -> None:
    r = await compare(units=4)
    seq, pipe = r["sequential"], r["pipelined"]
    assert seq["verdicts"] == ["PASS"] * 4 and pipe["verdicts"] == ["PASS"] * 4
    assert r["cycle_time_gain_pct"] > 3.0  # REALTIME clock: measured 10-15 %
    assert pipe["utilisation"]["robot"] > seq["utilisation"]["robot"]
    # The robot stages the next unit while the tester works: overlapping spans exist.
    tester = [s for s in pipe["spans"] if s["resource"] == "tester"]
    robot = [s for s in pipe["spans"] if s["resource"] == "robot"]
    assert any(r0["t0"] < t["t1"] and r0["t1"] > t["t0"] for t in tester for r0 in robot)
    assert any(s["label"] == "place buffer" for s in robot)


async def test_grr_separates_good_and_bad_gauge() -> None:
    small = {"parts": 6, "appraisers": 2, "trials": 2}
    good = (await run_grr(GrrConfig(**small, misalignment_ppm=0.0)))["result"]
    bad = (await run_grr(GrrConfig(**small, misalignment_ppm=30.0)))["result"]
    assert bad["pct_reproducibility"] > 3 * good["pct_reproducibility"] + 10
    assert bad["pct_grr"] > good["pct_grr"]
    assert bad["verdict"] == "not acceptable"
    again = (await run_grr(GrrConfig(**small, misalignment_ppm=0.0)))["result"]
    assert again == good  # LOCKSTEP: reproducible to the last digit
