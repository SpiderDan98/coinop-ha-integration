"""Where a Run whose start was never reported began, as recorder history tells.

Each input gives a start only from a change seen after `floor`, the previous
Run's end: an earlier change may have been that Run's. Nothing is guessed.
"""

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from itertools import pairwise
from typing import Any

from homeassistant.core import State

from .device_inputs import input_time, input_value, meter_reading, progress_reading
from .quantities import ELECTRICITY

# An energy meter that counted nothing for this long stood still in between.
STILL = timedelta(minutes=15)


def job_start(
    states: Sequence[State], attribute: str | None, job_name: str, floor: datetime
) -> datetime | None:
    """The last change of the Job input to `job_name`; a lost value changes nothing."""
    start, previous = None, None
    for state in states:
        if (value := input_value(state, attribute) or None) is None:
            continue
        if value == job_name != previous:
            start = input_time(state, attribute)
        previous = value
    return start if start is not None and start > floor else None


def progress_start(states: Sequence[State], floor: datetime) -> datetime | None:
    """The last rise of the Progress input from 0 or no value to above 0."""
    risen = [
        state.last_changed
        for before, state in pairwise(states)
        if (progress_reading(before) or 0.0) == 0.0
        and (progress_reading(state) or 0.0) > 0.0
    ]
    return risen[-1] if risen and risen[-1] > floor else None


def meter_start(
    states: Sequence[State], meter: Mapping[str, Any], floor: datetime
) -> datetime | None:
    """The start of the meter's last uninterrupted stretch of consumption.

    An energy meter counts while its reading moves, small dips included (ADR
    0006), a power input while it is above 0. A stretch running back to the first
    state, such as standby since the previous Run, has no start to tell.
    """
    readings = [
        (state.last_updated, meter_reading(ELECTRICITY, state, meter))
        for state in states
    ]
    counts = (
        _energy_counts if meter["source"] == ELECTRICITY.total_source else _power_counts
    )
    counting = [
        counts(before, after, end - start)
        for (start, before), (end, after) in pairwise(readings)
    ]
    if True not in counting:
        return None
    last = len(counting) - 1 - counting[::-1].index(True)
    first = last
    while first > 0 and counting[first - 1]:
        first -= 1
    return None if first == 0 else max(readings[first][0], floor)


def _energy_counts(before: float | None, after: float | None, gap: timedelta) -> bool:
    return None not in (before, after) and before != after and gap < STILL


def _power_counts(before: float | None, after: float | None, gap: timedelta) -> bool:
    return before is not None and before > 0
