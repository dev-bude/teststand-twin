"""Command-line entry point: ``python -m teststand``."""

import argparse

from teststand import __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="teststand")
    parser.add_argument("--version", action="version", version=f"teststand {__version__}")
    parser.parse_args(argv)
    return 0
