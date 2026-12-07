"""Estimate the time that is left in a firing, from the program steps.

Each step goes to its target temperature `t` at its rate `rt` (degrees per hour), then holds for
`hr:mn`. The current step counts from the current temperature. Each subsequent step counts from
the target of the step before it. A rate of 9999 is "full speed": it adds no time.

The kiln itself does not send an estimate. The KilnLink cloud did. On the 2023 sample, this
method gives 468 minutes and the cloud gave 467.
"""
from __future__ import annotations

from collections.abc import Sequence

from .model import Step, Upload

FULL_SPEED = 9999


def _ramp_minutes(start: float, step: Step) -> float | None:
    if step.temperature is None or step.rate is None or step.rate <= 0:
        return None
    if step.rate >= FULL_SPEED:
        return 0.0
    return abs(step.temperature - start) / step.rate * 60


def remaining_minutes(
    steps: Sequence[Step], kind: str | None, number: int | None, temperature: float | None, held: int | None
) -> int | None:
    """Minutes left, or None when the current step or a value that the estimate needs is not known."""
    if number is None or kind is None or not 1 <= number <= len(steps):
        return None
    current = steps[number - 1]
    if kind == "Hold":
        total = float(max(current.hold_minutes - (held or 0), 0))
    else:
        if temperature is None:
            return None
        ramp = _ramp_minutes(temperature, current)
        if ramp is None:
            return None
        total = ramp + current.hold_minutes
    for before, step in zip(steps[number - 1 :], steps[number:]):
        if before.temperature is None:
            return None
        ramp = _ramp_minutes(before.temperature, step)
        if ramp is None:
            return None
        total += ramp + step.hold_minutes
    return int(total + 0.5)


def upload_remaining(up: Upload) -> int | None:
    """Minutes left for the firing in this upload."""
    if up.program is None:
        return None
    return remaining_minutes(up.program.steps, up.step_kind, up.step_number, up.temperature, up.hold_minutes)
