"""Step registry: steps register themselves with ``@register``; sequences refer to them by name."""

from __future__ import annotations

import importlib
from typing import Any, TypeVar

from teststand.core.step import Step

S = TypeVar("S", bound=type[Step[Any]])

_STEPS: dict[str, type[Step[Any]]] = {}


def register(cls: S) -> S:
    name = cls.name
    if name in _STEPS and _STEPS[name] is not cls:
        raise ValueError(f"step {name!r} registered twice")
    _STEPS[name] = cls
    return cls


def get(name: str) -> type[Step[Any]]:
    load_builtin()
    try:
        return _STEPS[name]
    except KeyError:
        raise KeyError(f"unknown step {name!r}; known: {', '.join(sorted(_STEPS))}") from None


def names() -> list[str]:
    load_builtin()
    return sorted(_STEPS)


def load_builtin() -> None:
    importlib.import_module("teststand.steps")
