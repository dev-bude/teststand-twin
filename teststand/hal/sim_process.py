"""Start and stop a teststand-sim process on free ports (test fixtures, batch workers)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from types import TracebackType

_LISTENING = re.compile(r"LISTENING control=(\d+) telemetry=(\d+)")

REPO_ROOT = Path(__file__).resolve().parents[2]


def find_simulator() -> Path:
    """``$TESTSTAND_SIM`` or the CMake build output in ``build/sim``."""
    env = os.environ.get("TESTSTAND_SIM")
    if env:
        return Path(env)
    name = "teststand-sim.exe" if sys.platform == "win32" else "teststand-sim"
    for candidate in (
        REPO_ROOT / "build" / "sim" / name,
        REPO_ROOT / "build" / "sim" / "Release" / name,
        REPO_ROOT / "build" / "sim" / "Debug" / name,
    ):
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        "teststand-sim not found; build it (cmake -S sim -B build/sim && cmake --build build/sim) "
        "or set TESTSTAND_SIM"
    )


@dataclass
class SimProcess:
    mode: str = "lockstep"
    seed: int = 1
    config: Path | None = None
    executable: Path | None = None
    host: str = "127.0.0.1"
    control_port: int = 0
    telemetry_port: int = 0
    _proc: subprocess.Popen[str] | None = field(default=None, repr=False)

    def start(self, startup_timeout: float = 10.0) -> SimProcess:
        exe = self.executable or find_simulator()
        args = [
            str(exe),
            "serve",
            "--bind",
            self.host,
            "--port",
            str(self.control_port),
            "--tele-port",
            str(self.telemetry_port),
            "--mode",
            self.mode,
            "--seed",
            str(self.seed),
        ]
        if self.config is not None:
            args += ["--config", str(self.config)]
        self._proc = subprocess.Popen(args, stdout=subprocess.PIPE, text=True)
        line: list[str] = []
        reader = threading.Thread(
            target=lambda: line.append(
                self._proc.stdout.readline() if self._proc and self._proc.stdout else ""
            ),
            daemon=True,
        )
        reader.start()
        reader.join(startup_timeout)
        m = _LISTENING.match(line[0]) if line else None
        if not m:
            self.stop()
            raise RuntimeError(f"simulator did not start: {line[0] if line else 'no output'}")
        self.control_port, self.telemetry_port = int(m[1]), int(m[2])
        return self

    def stop(self) -> None:
        if self._proc is None:
            return
        self._proc.terminate()
        try:
            self._proc.wait(5)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait(5)
        if self._proc.stdout:
            self._proc.stdout.close()
        self._proc = None

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def __enter__(self) -> SimProcess:
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.stop()
