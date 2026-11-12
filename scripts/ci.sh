#!/usr/bin/env sh
# Runs the same checks as .github/workflows/ci.yml.
set -eu
cd "$(dirname "$0")/.."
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
