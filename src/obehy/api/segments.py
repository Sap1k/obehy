"""How late a journey was over a segment of its calls, per day and over the days.

The rider boards at one stop and gets off at another; outside that segment an early or late
run does not matter to them. Every client asks the API for the same thing (the web's trip
history, the native app), so it is decided here once:

- a delay is in shown minutes, by the API's band, as on a board (`punctuality.py`);
- a call's delay as the rider meets it: its departure, at the segment's end its arrival (the
  other one when that is missing);
- a run lost just before the segment's end, or first seen just after its start, still counts:
  by the nearest delay measured inside the segment, flagged estimated (dropping it would leave
  out exactly the bad days);
- the summary over the days: runs measured at the end, the share on time there, the median and
  the 90th percentile.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from obehy.api import punctuality, schema

NONE = schema.HistoryDelay(delay_s=None, delay_min=None, punctuality="unknown", estimated=False)


@dataclass(frozen=True, slots=True)
class Call:
    """A recorded call of a day's run: how late it was reached and left."""

    location_id: str
    name: str
    arrival: schema.HistoryDelay
    departure: schema.HistoryDelay


def delay(
    scheduled: datetime | None, actual: datetime | None, estimated: bool = False
) -> schema.HistoryDelay:
    """How late `actual` was: in seconds, and as shown (minutes and band) the way a board shows
    the two times, so a day here reads as it did there."""

    if scheduled is None or actual is None:
        return NONE
    shown = punctuality.minutes(scheduled, actual)
    return schema.HistoryDelay(
        delay_s=round((actual - scheduled).total_seconds()),
        delay_min=shown,
        punctuality=punctuality.band(shown),
        estimated=estimated,
    )


def call_delay(call: Call, end: bool) -> schema.HistoryDelay:
    """A call's delay as the rider meets it: its departure, at the segment's end its arrival;
    the other one when that is missing."""

    first, second = (call.arrival, call.departure) if end else (call.departure, call.arrival)
    return first if first.delay_s is not None else second


def _nearest(
    found: schema.HistoryDelay, fallback: schema.HistoryDelay | None
) -> schema.HistoryDelay:
    if found.delay_s is not None or fallback is None:
        return found
    return fallback.model_copy(update={"estimated": True})


def run(
    calls: list[Call], start: str, end: str, *, each: bool = False
) -> schema.HistorySegmentRun | None:
    """A day's run from the stop `start` to the stop `end` (its first visit after the start),
    with `each` call's delay when asked; None if the day does not call at both in that order."""

    first = next((i for i, c in enumerate(calls) if c.location_id == start), None)
    if first is None:
        return None
    last = next((i for i in range(first + 1, len(calls)) if calls[i].location_id == end), None)
    if last is None:
        return None
    segment = calls[first : last + 1]
    delays = [call_delay(c, i == len(segment) - 1) for i, c in enumerate(segment)]
    measured = [d for d in delays if d.delay_s is not None]
    each_call = [
        schema.HistoryCall(location_id=c.location_id, name=c.name, delay=d)
        for c, d in zip(segment, delays, strict=True)
    ]
    return schema.HistorySegmentRun(
        start=_nearest(delays[0], measured[0] if measured else None),
        end=_nearest(delays[-1], measured[-1] if measured else None),
        worst=max(measured, key=lambda d: d.delay_s or 0, default=NONE),
        calls=each_call if each else None,
    )


def on_time_share(delays: list[schema.HistoryDelay]) -> float | None:
    """The share of measured delays in the on-time band."""

    return sum(d.punctuality == "on_time" for d in delays) / len(delays) if delays else None


def summary(days: list[schema.HistoryDay], start: str, end: str) -> schema.HistorySegment:
    """How the segment usually ends over the days not cancelled."""

    ends = [
        d.segment.end
        for d in days
        if not d.cancelled and d.segment is not None and d.segment.end.delay_s is not None
    ]
    seconds = sorted(d.delay_s for d in ends if d.delay_s is not None)
    minutes = sorted(d.delay_min for d in ends if d.delay_min is not None)
    return schema.HistorySegment(
        start_location_id=start,
        end_location_id=end,
        runs=len(ends),
        on_time_share=on_time_share(ends),
        median_delay_s=percentile(seconds, 0.5) if ends else None,
        median_delay_min=percentile(minutes, 0.5) if ends else None,
        p90_delay_s=percentile(seconds, 0.9) if ends else None,
    )


def stops(days: list[list[Call]]) -> list[schema.HistoryStop]:
    """Per stop, how late the journey was over the days (latest first): its departure, at its
    last call its arrival. Stops in the call order of the latest day that calls there."""

    names: dict[str, str] = {}
    found: dict[str, list[schema.HistoryDelay]] = {}
    for calls in days:
        for n, call in enumerate(calls):
            names.setdefault(call.location_id, call.name)
            measured = found.setdefault(call.location_id, [])
            late = call_delay(call, n == len(calls) - 1)
            if late.delay_s is not None:
                measured.append(late)
    result: list[schema.HistoryStop] = []
    for location_id, name in names.items():
        seconds = sorted(d.delay_s for d in found[location_id] if d.delay_s is not None)
        result.append(
            schema.HistoryStop(
                location_id=location_id,
                name=name,
                runs=len(seconds),
                on_time_share=on_time_share(found[location_id]),
                median_delay_s=percentile(seconds, 0.5) if seconds else None,
                p90_delay_s=percentile(seconds, 0.9) if seconds else None,
                max_delay_s=seconds[-1] if seconds else None,
            )
        )
    return result


def percentile(ordered: list[int], share: float) -> int:
    """The nearest-rank percentile of sorted values: the least value at least `share` of them
    are no later than."""

    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]
