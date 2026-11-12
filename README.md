# teststand-twin

Digital twin of an automated end-of-line test cell: a C++ physics simulator
(linear direct-drive axis, instruments, 2-link robot, fixture, scanner) and a
Python test-station stack (HAL, YAML-driven sequencer, SQLite, batch/Monte Carlo)
talking over a SCPI-like protocol, with a live browser UI.

> Work in progress. Quick start, GIF and architecture diagram follow in M9.

## Build and check

```sh
pip install -e ".[dev]"
sh scripts/ci.sh        # cmake build + ctest, ruff, mypy, pytest
```
