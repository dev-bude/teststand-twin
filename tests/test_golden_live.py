"""Replay the shared golden transcripts (tests/golden/*.txt) against a live simulator.

The C++ suite runs the same files against the protocol layer without sockets; this run adds
the real TCP transport, line framing and the server loop.
"""

from __future__ import annotations

import re
import socket
from pathlib import Path

import pytest

import teststand
from teststand.hal.sim_process import SimProcess

GOLDEN = sorted((Path(__file__).parent / "golden").glob("*.txt"))


class LineSocket:
    """Minimal line reader; unlike socket.makefile() it survives a read timeout."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self.buf = b""

    def send(self, line: str) -> None:
        self.sock.sendall((line + "\n").encode("ascii"))

    def readline(self, timeout: float) -> str | None:
        self.sock.settimeout(timeout)
        while b"\n" not in self.buf:
            try:
                chunk = self.sock.recv(4096)
            except TimeoutError:
                return None
            if not chunk:
                return None
            self.buf += chunk
        line, _, self.buf = self.buf.partition(b"\n")
        return line.decode("ascii")


@pytest.mark.parametrize("path", GOLDEN, ids=[p.stem for p in GOLDEN])
def test_transcript(sim: SimProcess, path: Path) -> None:
    with socket.create_connection((sim.host, sim.control_port), timeout=5) as s:
        conn = LineSocket(s)
        sent = ""
        for lineno, raw in enumerate(path.read_text().splitlines(), 1):
            if not raw or raw.startswith("#"):
                continue
            tag, body = raw[:2], raw[3:].replace("{VERSION}", teststand.__version__)
            where = f"{path.name}:{lineno} after {sent!r}"
            if tag == "->":
                sent = body
                conn.send(body)
            elif tag == "<!":
                assert conn.readline(0.3) is None, where
            else:
                reply = conn.readline(5.0)
                assert reply is not None, f"{where}: no reply"
                if tag == "<-":
                    assert reply == body, where
                else:
                    assert re.fullmatch(body, reply), f"{where}: {reply!r} !~ /{body}/"
