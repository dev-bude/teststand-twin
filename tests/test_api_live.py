"""The real server stack: uvicorn + WebSocket library, not the in-process TestClient.

The TestClient speaks WebSocket without uvicorn, so it passed while the shipped server could
not upgrade connections at all (no WebSocket library installed). This test runs uvicorn.
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
import websockets

from teststand.api.app import create_app
from teststand.api.runtime import RuntimeConfig
from teststand.hal.sim_process import find_simulator


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def server(tmp_path: Path) -> Iterator[int]:
    try:
        find_simulator()
    except FileNotFoundError:
        pytest.skip("teststand-sim not built")
    port = _free_port()
    app = create_app(RuntimeConfig(mode="lockstep", db_path=str(tmp_path / "live.db")))
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 15
    while not srv.started:
        if time.monotonic() > deadline:
            raise RuntimeError("uvicorn did not start")
        time.sleep(0.05)
    yield port
    srv.should_exit = True
    thread.join(15)


def test_websocket_through_uvicorn(server: int) -> None:
    async def run() -> tuple[str, int]:
        async with websockets.connect(f"ws://127.0.0.1:{server}/ws") as ws:
            hello = json.loads(await asyncio.wait_for(ws.recv(), 5))
            frames = 0
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and frames < 5:
                ev = json.loads(await asyncio.wait_for(ws.recv(), 3))
                frames += ev["type"] == "telemetry"
            return hello["type"], frames

    kind, frames = asyncio.run(run())
    assert kind == "hello"
    assert frames >= 5
