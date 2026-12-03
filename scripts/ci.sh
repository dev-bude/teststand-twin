#!/usr/bin/env sh
# Runs the same checks as .github/workflows/ci.yml.
set -eu
cd "$(dirname "$0")/.."
# Use the project virtualenv when the Python tools are not already on PATH.
if ! command -v ruff >/dev/null 2>&1; then
  for activate in .venv/bin/activate .venv/Scripts/activate; do
    if [ -f "$activate" ]; then
      . "$activate"
      break
    fi
  done
fi
if [ -n "${CMAKE_GENERATOR:-}" ]; then
  cmake -S sim -B build/sim -G "$CMAKE_GENERATOR"
else
  cmake -S sim -B build/sim
fi
cmake --build build/sim --parallel
ctest --test-dir build/sim --output-on-failure
ruff check .
ruff format --check .
mypy
pytest
