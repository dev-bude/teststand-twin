"""Step plugin contract.

A step measures; it does not judge. ``run()`` returns raw readings (name, value, unit); the
sequencer attaches the limits from the sequence file and computes the verdicts. The same step
can therefore serve another product with different limits and no code change.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, ClassVar, Generic, TypeVar

from pydantic import BaseModel, ConfigDict

from teststand.core.limits import Verdict
from teststand.hal.station import Station


@dataclass(frozen=True)
class Reading:
    name: str
    value: float
    unit: str


@dataclass(frozen=True)
class Measurement:
    name: str
    value: float
    unit: str
    lo: float | None
    hi: float | None
    verdict: Verdict


class StepParams(BaseModel):
    """Base for step parameters; unknown keys in the YAML are an error."""

    model_config = ConfigDict(extra="forbid", frozen=True)


P = TypeVar("P", bound=StepParams)


@dataclass
class StepContext:
    station: Station
    unit_id: int | None
    serial: str
    step_id: str
    log: logging.Logger
    notes: dict[str, Any] = field(default_factory=dict)

    async def sim_now(self) -> float:
        return await self.station.sim.time()


class Step(ABC, Generic[P]):
    """Subclasses set ``name`` and ``Params`` and implement :meth:`run`."""

    name: ClassVar[str]
    Params: ClassVar[type[StepParams]]

    def __init__(self, params: P) -> None:
        self.params = params

    @abstractmethod
    async def run(self, ctx: StepContext) -> list[Reading]: ...
