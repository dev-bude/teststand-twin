# teststand-twin

[![CI](https://github.com/dev-bude/teststand-twin/actions/workflows/ci.yml/badge.svg)](https://github.com/dev-bude/teststand-twin/actions/workflows/ci.yml)

**A digital twin of an automated end-of-line test cell.** A C++ physics simulator (a linear
direct-drive axis as the device under test, a power supply, a multimeter, a laser reference, a
load cell, a SCARA robot, a fixture and a barcode scanner) talks a SCPI-like protocol to a Python
test station: hardware abstraction layer, YAML-driven sequencer, SQLite results, Monte Carlo
batches with Cp/Cpk, SPC, a cycle-time study and Gage R&R. A browser UI shows the cell in 3D, the signals, the step timeline and every
byte on the wire — live, while faults are injected.

![Demo: robot collision, emergency stop, recovery and retest; a console jog; batch SPC, cycle time and Gage R&R](docs/demo.gif)

## Quick start

**Docker** (nothing else to install):

```sh
docker compose up --build          # then open http://localhost:8000/
```

**Local** (CMake ≥ 3.20 with a C++17 compiler, Python ≥ 3.11):

```sh
cmake -S sim -B build/sim -DBUILD_TESTING=OFF && cmake --build build/sim --parallel
python -m venv .venv && . .venv/bin/activate           # Windows: .venv\Scripts\activate
pip install -e .
python -m teststand serve                               # http://127.0.0.1:8000/
```

In the UI: **Start unit** runs one unit through the whole cell; the **Scenarios** list plays guided
demos (robot collision, worn part, corrupted replies, overheating …); **Faults** injects faults into
a running test; the **console** sends raw commands to the cell (or click the table in 3D to move
the robot); the protocol log switches to a sequence diagram. **Batch** runs a Monte Carlo batch
(optionally with drift) and shows yield, Pareto, Cpk and SPC control charts; its tabs compare
sequential and pipelined handling as a Gantt chart and run a Gage R&R study.

Headless:

```sh
python -m teststand run --cell --serial SN000417 --report unit.html   # one unit + HTML report
python -m teststand scenario all                                       # every guided scenario
python -m teststand batch --units 500 --seed 1 --workers 4             # yield, Pareto, Cp/Cpk
python -m teststand batch --units 240 --drift backlash_wear --xlsx b.xlsx  # + SPC, Excel
python -m teststand cycle --units 5                                    # sequential vs pipelined
python -m teststand grr --misalignment-ppm 10                          # Gage R&R (ANOVA)
```

## Architecture

```mermaid
flowchart LR
  UI["Browser UI<br/>3D cell · signals · step timeline<br/>protocol log · batch statistics"]
  subgraph PY["Python test station"]
    API["FastAPI + WebSocket"]
    SEQ["Sequencer<br/>YAML sequences · step plugins<br/>limits · emergency path"]
    HAL["HAL drivers<br/>PSU · DMM · axis · robot · fixture · scanner"]
    TAP["Protocol tap<br/>every line → event"]
    DB[("SQLite<br/>units · results · log · telemetry")]
    MC["Batch runner<br/>parallel simulators · Cp/Cpk"]
  end
  subgraph SIM["C++ simulator (1 kHz, deterministic)"]
    CTRL["control :5025<br/>SCPI-like text"]
    TEL["telemetry :5026<br/>JSON lines"]
    MODEL["DUT axis · instruments · robot<br/>fixture · scanner · faults"]
  end
  UI <--> API --> SEQ --> HAL --> TAP --> CTRL --> MODEL
  MODEL --> TEL --> API
  SEQ --> DB
  TAP --> DB
  MC --> SEQ
```

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · wire protocol:
[docs/PROTOCOL.md](docs/PROTOCOL.md) · physics and parameters: [docs/MODEL.md](docs/MODEL.md) ·
SQL examples: [docs/QUERIES.md](docs/QUERIES.md).

## What this demonstrates

- **Test-station software design**: a sequencer that only knows hardware interfaces; test sequences
  as data (YAML with limits, timeouts, retries, `on_fail` policy); steps as plugins; a second power
  supply driver with a different command dialect swapped in by configuration.
- **Sequence control and safety**: unit state machine (load → scan → test → unload), interlocks in
  the cell (no drive enable without a clamped unit, no unclamping with the drive on, no robot entry
  into a clamped fixture), and an emergency path over a separate connection that stops the robot,
  disables the drive and switches the supply off — with the cause recorded.
- **Instrument communication done carefully**: timeouts, resynchronisation after lost or corrupted
  replies, queries and idempotent setpoints resent, motion commands never resent blindly, response
  timestamps in simulation time; every byte on the wire visible and stored.
- **Measurement engineering**: a positioning-accuracy test in the spirit of ISO 230-2 that finds
  backlash, scale error and noise; limits that a nominal unit passes with margin and each injected
  fault fails in a specific, explainable way.
- **Physics simulation in C++17**: fixed-step model of a direct drive (current loop, PD control with
  feed-forward, friction, backlash, encoder, thermal), a SCARA robot with analytic inverse
  kinematics, deterministic seeding, a single-threaded Asio server.
- **Production statistics**: Monte Carlo batches with part-to-part variation, reproducible per seed,
  yield, failure Pareto, histograms and Cp/Cpk; I-MR control charts with Western Electric rules
  that catch a slow drift before the yield drops; Gage R&R (ANOVA) showing how a misaligned
  reference sensor turns into reproducibility error.
- **Cell throughput**: a buffer station lets the robot stage the next unit during the test;
  device-scoped completion waits keep robot and tester independent; the cycle-time gain is
  measured, not assumed.
- **Engineering practice**: GoogleTest and pytest suites, golden protocol transcripts shared by C++
  and Python, integration tests against the real simulator, ruff and `mypy --strict`, CI on Linux
  (gcc, clang) and Windows (MSVC).

## Repository

| Path | Contents |
|---|---|
| `sim/` | C++ simulator: models, protocol, TCP server, GoogleTest suite |
| `teststand/` | Python package: `hal`, `core` (sequencer, steps API, handling), `steps`, `storage`, `analysis`, `batch`, `api`, `report` |
| `sequences/` | test sequences (YAML) |
| `scenarios/` | guided demo scenarios (YAML) — also integration tests |
| `tests/` | pytest suites and the shared golden transcripts (`tests/golden/`) |
| `web/` | the UI: plain ES modules, no build step; uPlot and three.js vendored |
| `scripts/` | `ci.sh` (same checks as CI), `record_demo.py` (re-records the GIF) |

## Development

```sh
pip install -e ".[dev]"
sh scripts/ci.sh        # cmake build + ctest, ruff, mypy --strict, pytest
```

## Third-party components

uPlot (MIT) and three.js (MIT) are vendored in `web/vendor/` with their licences. Asio (Boost
Software License), nlohmann/json (MIT) and GoogleTest (BSD-3-Clause) are fetched by CMake at build
time. Python dependencies are listed in `pyproject.toml`.

## Licence

MIT — see [LICENSE](LICENSE).
