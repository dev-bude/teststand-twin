"""Sequence files (YAML), validated with pydantic, including each step's parameters."""

from __future__ import annotations

import hashlib
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from teststand.core import registry
from teststand.core.limits import Limit
from teststand.core.step import Step, StepParams


class OnFail(StrEnum):
    CONTINUE = "continue"
    ABORT = "abort"


class StepSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    use: str
    params: dict[str, Any] = Field(default_factory=dict)
    limits: dict[str, Limit] = Field(default_factory=dict)
    timeout_s: float = Field(default=60.0, gt=0)
    retries: int = Field(default=0, ge=0, le=5)
    on_fail: OnFail = OnFail.CONTINUE

    @model_validator(mode="after")
    def _known_step_and_params(self) -> StepSpec:
        cls = registry.get(self.use)
        cls.Params.model_validate(self.params)
        return self

    def build(self) -> Step[Any]:
        cls = registry.get(self.use)
        params: StepParams = cls.Params.model_validate(self.params)
        return cls(params)


class Sequence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    version: int = 1
    description: str = ""
    steps: list[StepSpec]
    source_hash: str = ""

    @model_validator(mode="after")
    def _unique_ids(self) -> Sequence:
        ids = [s.id for s in self.steps]
        dupes = {i for i in ids if ids.count(i) > 1}
        if dupes:
            raise ValueError(f"duplicate step ids: {sorted(dupes)}")
        return self


def load_sequence(path: str | Path) -> Sequence:
    text = Path(path).read_text(encoding="utf-8")
    return parse_sequence(text)


def parse_sequence(text: str) -> Sequence:
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise ValueError("sequence file must be a mapping")
    seq = Sequence.model_validate(data)
    seq.source_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
    return seq
