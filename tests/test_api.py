"""FastAPI backend against a live simulator (LOCKSTEP, so a unit takes about a second)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from teststand.api.app import create_app
from teststand.api.runtime import RuntimeConfig
from teststand.hal.sim_process import find_simulator


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    try:
        find_simulator()
    except FileNotFoundError:
        pytest.skip("teststand-sim not built")
    app = create_app(RuntimeConfig(mode="lockstep", db_path=str(tmp_path / "api.db")))
    with TestClient(app) as c:
        yield c


def wait_for_unit(client: TestClient, count: int = 1, timeout: float = 30.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        units = client.get("/api/units").json()
        if len(units) >= count and units[0]["verdict"]:
            return dict(units[0])
        time.sleep(0.05)
    raise AssertionError("unit did not finish")


def test_state_and_static_ui(client: TestClient) -> None:
    st = client.get("/api/state").json()
    assert st["type"] == "hello" and st["steps"][0] == "identify"
    assert "ROBOT_COLLISION" in st["faults_available"]
    assert len(st["scenarios"]) >= 9
    page = client.get("/")
    assert page.status_code == 200 and "teststand-twin" in page.text
    assert client.get("/vendor/uPlot.iife.min.js").status_code == 200


def test_run_unit_and_read_back(client: TestClient) -> None:
    r = client.post("/api/run", json={"serial": "SN123456", "slot": 3})
    assert r.json() == {"started": True, "serial": "SN123456"}
    unit = wait_for_unit(client)
    assert unit["serial"] == "SN123456" and unit["verdict"] == "PASS"
    detail = client.get(f"/api/units/{unit['id']}").json()
    assert {s["step_id"] for s in detail["steps"]} >= {"power_on", "thermal_soak"}
    log = client.get(f"/api/units/{unit['id']}/log").json()
    assert any(row["text"] == "ROBOT1:PICK 3" for row in log)
    assert all(row["sim_t"] is not None for row in log if row["device"] == "SEQ")
    report = client.get(f"/api/units/{unit['id']}/report")
    assert report.status_code == 200 and "SN123456" in report.text
    assert client.get("/api/units/999").status_code == 404


def test_busy_and_validation(client: TestClient) -> None:
    assert client.post("/api/run", json={"slot": 9}).status_code == 422
    assert client.post("/api/run", json={"serial": "bad serial!"}).status_code == 422
    assert client.post("/api/run", json={"params": {"backlash_m": 2e-5}}).status_code == 200
    second = client.post("/api/run", json={})
    if second.status_code == 409:  # still running (usual case)
        assert "already running" in second.json()["detail"]
    unit = wait_for_unit(client, count=1)
    assert unit["verdict"] == "FAIL"  # 20 um backlash part


def test_fault_toggle(client: TestClient) -> None:
    on = client.post("/api/faults", json={"name": "enc_noise", "on": True, "value": 4}).json()
    assert on["faults"] == ["ENC_NOISE"]
    off = client.post("/api/faults", json={"name": "ENC_NOISE", "on": False}).json()
    assert off["faults"] == []
    assert client.post("/api/faults", json={"name": "NOPE"}).status_code == 404


def test_websocket_streams_events(client: TestClient) -> None:
    with client.websocket_connect("/ws") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        client.post("/api/run", json={})
        seen: dict[str, int] = {}
        end = None
        for _ in range(20000):
            ev = ws.receive_json()
            seen[ev["type"]] = seen.get(ev["type"], 0) + 1
            if ev["type"] == "unit" and ev["event"] == "end":
                end = ev
                break
        assert end is not None and end["verdict"] == "PASS"
        assert seen.get("log", 0) > 100
        assert seen.get("step", 0) >= 14  # start + end per step
        assert seen.get("state", 0) >= 5
        assert seen.get("telemetry", 0) >= 1


def test_operator_console_drives_the_twin(client: TestClient) -> None:
    def cmd(line: str) -> dict[str, Any]:
        r = client.post("/api/command", json={"line": line})
        assert r.status_code == 200
        return dict(r.json())

    assert cmd("*IDN?")["reply"].startswith("TESTSTAND,SIM-CELL")
    assert cmd("ROBOT1:MOVE 100 250")["reply"] == "OK"
    assert cmd("*OPC? 10")["reply"] == "1"
    assert cmd("ROBOT1:POS?")["reply"] == "100.0,250.0,UP"
    assert cmd("ROBOT1:MOVE 900 0")["reply"] == "ERR 3 target unreachable"
    assert cmd("ROBOT1:Z DOWN")["reply"] == "OK"
    assert cmd("*OPC? 5")["reply"] == "1"
    assert cmd("ROBOT1:MOVE 0 300")["reply"] == "ERR 19 lift Z before moving"
    assert client.post("/api/command", json={"line": ""}).status_code == 422
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()  # hello
        cmd("ROBOT1:STATE?")
        for _ in range(2000):
            ev = ws.receive_json()
            if ev["type"] == "log" and ev["channel"] == "console" and ev["text"] == "ROBOT1:STATE?":
                break
        else:
            raise AssertionError("console line not broadcast")


def test_batch_endpoints(client: TestClient) -> None:
    assert client.post("/api/batch", json={"units": 0}).status_code == 422
    assert client.post("/api/batch", json={"units": 3, "seed": 5, "workers": 2}).json() == {
        "started": True
    }
    assert client.post("/api/batch", json={"units": 3}).status_code == 409
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        b = client.get("/api/batches").json()[0]
        if b["finished_at"]:
            break
        time.sleep(0.1)
    assert b["done"] == 3 and b["seed"] == 5
    stats = client.get(f"/api/batches/{b['id']}/stats").json()
    assert stats["units"] == 3
    m = {f"{x['step_id']}.{x['name']}": x for x in stats["measurements"]}
    acc = m["position_accuracy.max_error_um"]
    assert acc["n"] == 3 and acc["lo"] == -15 and len(acc["histogram"]["counts"]) == 30
    assert "cpk" in acc["capability"]
    assert client.get("/api/batches/999/stats").status_code == 404


def test_scenario_logs_each_line_once(client: TestClient) -> None:
    # Regression: the scenario runner created a second sequencer on the same tap, so every
    # protocol line was stored and broadcast twice.
    assert client.post("/api/scenarios/golden_unit").status_code == 200
    unit = wait_for_unit(client)
    tx = [r["text"] for r in client.get(f"/api/units/{unit['id']}/log").json() if r["dir"] == "tx"]
    assert tx.count("ROBOT1:PICK 1") == 1
    assert tx.count("PSU1:VOLT 24.000") == 1


def test_scenario_endpoint(client: TestClient) -> None:
    assert client.post("/api/scenarios/nope").status_code == 404
    assert client.post("/api/scenarios/clamp_fault").json() == {"started": "clamp_fault"}
    unit = wait_for_unit(client)
    assert unit["verdict"] == "ERROR"
    # The clamp fault left the unit in the fixture: no new unit until the operator recovers.
    deadline = time.monotonic() + 5
    while True:
        r = client.post("/api/run", json={})
        if r.status_code == 409 or time.monotonic() > deadline:
            break
        time.sleep(0.05)
    assert r.status_code == 409 and "press Recover" in r.json()["detail"]
    assert client.get("/api/state").json()["not_ready"]
    assert client.post("/api/recover").json() == {"recovered": True}
    deadline = time.monotonic() + 5
    while client.get("/api/state").json()["not_ready"] and time.monotonic() < deadline:
        time.sleep(0.05)
    assert client.post("/api/run", json={}).status_code == 200


def test_batch_excel_export(tmp_path: Path) -> None:
    import io

    from openpyxl import load_workbook

    from teststand.core.step import Measurement, Verdict
    from teststand.report.batch_xlsx import batch_workbook
    from teststand.storage.db import Database, UnitMeta

    db = Database(tmp_path / "x.db")
    bid = db.create_batch(seed=1, units=2, sequence="s", params={"drift": "none"})
    for i, (verdict, v) in enumerate([("PASS", 1.0), ("FAIL", 9.0)]):
        uid = db.create_unit(
            UnitMeta(serial=f"MC1-{i:05d}", sequence="s", sequence_hash="", batch_id=bid)
        )
        m = Measurement("m", v, "um", 0.0, 5.0, Verdict(verdict))
        db.add_step_result(uid, "st", verdict, 10, [m])
        db.finish_unit(uid, verdict, None if verdict == "PASS" else "st.m", {})
    wb = load_workbook(io.BytesIO(batch_workbook(db, bid)))
    assert wb.sheetnames == ["Summary", "Capability", "Pareto", "SPC", "Units"]
    units = list(wb["Units"].values)
    assert units[0] == ("serial", "verdict", "fail reason", "st.m")
    assert units[2] == ("MC1-00001", "FAIL", "st.m", 9.0)
