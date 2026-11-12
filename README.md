# teststand-twin

Digital twin of an automated end-of-line test cell: a C++ physics simulator
(linear direct-drive axis, instruments, 2-link robot, fixture, scanner) and a
Python test-station stack (HAL, YAML-driven sequencer, SQLite, batch/Monte Carlo)
talking over a SCPI-like protocol, with a live browser UI.

> Work in progress. Quick start, GIF and architecture diagram follow in M9.

## Quick start

```sh
cmake -S sim -B build/sim && cmake --build build/sim     # simulator
pip install -e ".[dev]"
python -m teststand serve                                # UI on http://127.0.0.1:8000/
```

Headless:

```sh
python -m teststand run --cell --serial SN000417 --report unit.html
python -m teststand scenario --list
python -m teststand scenario all
```

## Build and check

```sh
sh scripts/ci.sh        # cmake build + ctest, ruff, mypy, pytest
```
