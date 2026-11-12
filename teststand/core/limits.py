"""Limits and verdicts. Limits may be two-sided or one-sided (SPEC 14.5)."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, model_validator


class Verdict(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    INFO = "INFO"  # no limits: recorded, never decides the unit verdict
    ERROR = "ERROR"  # the step could not measure (exception, timeout)
    ABORTED = "ABORTED"
    SKIPPED = "SKIPPED"


class Limit(BaseModel):
    lo: float | None = None
    hi: float | None = None

    @model_validator(mode="after")
    def _ordered(self) -> Limit:
        if self.lo is None and self.hi is None:
            raise ValueError("a limit needs lo, hi or both")
        if self.lo is not None and self.hi is not None and self.lo > self.hi:
            raise ValueError(f"lo {self.lo} > hi {self.hi}")
        return self

    def check(self, value: float) -> Verdict:
        if value != value:  # NaN never passes
            return Verdict.FAIL
        if self.lo is not None and value < self.lo:
            return Verdict.FAIL
        if self.hi is not None and value > self.hi:
            return Verdict.FAIL
        return Verdict.PASS


def check(limit: Limit | None, value: float) -> Verdict:
    return Verdict.INFO if limit is None else limit.check(value)
