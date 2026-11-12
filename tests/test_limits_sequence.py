from __future__ import annotations

import math
from pathlib import Path

import pytest
from pydantic import ValidationError

from teststand.core import registry
from teststand.core.limits import Limit, Verdict, check
from teststand.core.sequence import OnFail, load_sequence, parse_sequence

REPO = Path(__file__).resolve().parents[1]


def test_limits_two_and_one_sided() -> None:
    assert Limit(lo=1, hi=2).check(1.5) is Verdict.PASS
    assert Limit(lo=1, hi=2).check(2.0001) is Verdict.FAIL
    assert Limit(hi=10).check(-1e9) is Verdict.PASS
    assert Limit(lo=0).check(-0.1) is Verdict.FAIL
    assert Limit(lo=0, hi=1).check(math.nan) is Verdict.FAIL
    assert check(None, 42.0) is Verdict.INFO


def test_limit_validation() -> None:
    with pytest.raises(ValidationError):
        Limit()
    with pytest.raises(ValidationError):
        Limit(lo=2, hi=1)


def test_builtin_steps_registered() -> None:
    assert registry.names() == [
        "home",
        "identify",
        "position_accuracy",
        "power_off",
        "power_on",
        "speed_force",
        "thermal_soak",
    ]


def test_shipped_sequence_is_valid() -> None:
    seq = load_sequence(REPO / "sequences" / "linear_axis.yaml")
    assert next(s.id for s in seq.steps) == "identify"
    assert seq.steps[1].on_fail is OnFail.ABORT
    assert seq.steps[1].limits["idle_current_a"].hi == 0.40
    assert len(seq.source_hash) == 16


@pytest.mark.parametrize(
    ("yaml_text", "message"),
    [
        ("name: x\nsteps:\n  - {id: a, use: nope}\n", "unknown step"),
        (
            "name: x\nsteps:\n  - {id: a, use: power_on, params: {voltage: 99}}\n",
            "less than or equal",
        ),
        ("name: x\nsteps:\n  - {id: a, use: power_on, params: {volts: 24}}\n", "Extra inputs"),
        ("name: x\nsteps:\n  - {id: a, use: home}\n  - {id: a, use: home}\n", "duplicate step ids"),
        ("name: x\nsteps:\n  - {id: A, use: home}\n", "pattern"),
        ("name: x\nsteps:\n  - {id: a, use: home, on_fail: retry}\n", "on_fail"),
        ("name: x\nsteps:\n  - {id: a, use: home, limits: {t: {}}}\n", "lo, hi or both"),
        ("- just a list\n", "mapping"),
    ],
)
def test_invalid_sequences_are_rejected(yaml_text: str, message: str) -> None:
    with pytest.raises((ValueError, KeyError)) as e:
        parse_sequence(yaml_text)
    assert message in str(e.value)


def test_hash_changes_with_content() -> None:
    a = parse_sequence("name: x\nsteps:\n  - {id: a, use: home}\n")
    b = parse_sequence("name: x\nsteps:\n  - {id: a, use: home, timeout_s: 5}\n")
    assert a.source_hash != b.source_hash
