from __future__ import annotations

from pathlib import Path

from teststand.cli import main
from teststand.core.limits import Verdict
from teststand.core.step import Measurement
from teststand.hal.sim_process import SimProcess
from teststand.report.html import render_unit_report
from teststand.storage.db import Database, UnitMeta


def test_report_renders_measurements_and_escapes() -> None:
    db = Database(":memory:")
    uid = db.create_unit(UnitMeta(serial="SN<1>", sequence="s", sequence_hash="abc"))
    db.add_step_result(
        uid,
        "power_on",
        "FAIL",
        12,
        [
            Measurement("idle_current_a", 0.55, "A", 0.3, 0.4, Verdict.FAIL),
            Measurement("supply_voltage_v", 23.9, "V", 23.5, 24.5, Verdict.PASS),
        ],
    )
    db.add_step_result(uid, "home", "SKIPPED", 0, [])
    db.finish_unit(uid, "FAIL", "power_on: idle_current_a", {"instruments": {"PSU": "X,Y"}})
    page = render_unit_report(db, uid)
    assert "SN&lt;1&gt;" in page and "SN<1>" not in page
    assert "idle_current_a" in page and 'class="mark FAIL"' in page
    assert "SKIPPED" in page and "power_on: idle_current_a" in page
    assert page.startswith("<!doctype html>")


def test_cli_run_writes_db_and_report(sim: SimProcess, tmp_path: Path) -> None:
    db_path, report = tmp_path / "t.db", tmp_path / "r.html"
    rc = main(
        [
            "run",
            "--serial",
            "SN000999",
            "--db",
            str(db_path),
            "--report",
            str(report),
            "--sim",
            f"{sim.host}:{sim.control_port}",
        ]
    )
    assert rc == 0
    assert "SN000999" in report.read_text(encoding="utf-8")
    db = Database(db_path)
    assert db.units()[0]["verdict"] == "PASS"


def test_cli_fault_gives_nonzero_exit(sim: SimProcess, tmp_path: Path) -> None:
    rc = main(
        [
            "run",
            "--db",
            str(tmp_path / "t.db"),
            "--fault",
            "BACKLASH=25",
            "--sim",
            f"{sim.host}:{sim.control_port}",
        ]
    )
    assert rc == 1
