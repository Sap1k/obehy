"""Delay history over a segment of a journey (`api/segments.py`)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from obehy.api import schema
from obehy.api.segments import Call, call_delay, run, stops, summary
from obehy.api.segments import delay as segment_delay

AT = datetime(2026, 10, 12, 8, 0, tzinfo=UTC)


def delay(seconds: int | None, estimated: bool = False) -> schema.HistoryDelay:
    actual = None if seconds is None else AT + timedelta(seconds=seconds)
    return segment_delay(AT, actual, estimated)


def call(location: str, arrival: int | None, departure: int | None) -> Call:
    return Call(location, location, delay(arrival), delay(departure))


def test_a_run_is_measured_from_where_the_rider_boards_to_where_they_get_off() -> None:
    # Early at the start (it does not matter to one boarding at B), late after.
    calls = [call("A", None, -180), call("B", 0, 60), call("C", 300, 360)]
    segment = run(calls, "B", "C", each=True)
    assert segment is not None and segment.calls is not None
    assert (segment.start, segment.end, segment.worst) == (delay(60), delay(300), delay(300))
    assert [(c.name, c.delay) for c in segment.calls] == [("B", delay(60)), ("C", delay(300))]


def test_the_end_takes_the_arrival_else_the_departure() -> None:
    assert call_delay(call("C", None, 240), end=True) == delay(240)
    assert call_delay(call("C", 120, 240), end=True) == delay(120)
    assert call_delay(call("C", 120, 240), end=False) == delay(240)


def test_a_run_lost_before_the_end_counts_by_its_last_measured_delay_estimated() -> None:
    lost = [
        call("A", None, 0),
        call("B", 600, 660),
        call("C", 1800, 1800),
        call("D", None, None),
    ]
    segment = run(lost, "A", "D")
    assert segment is not None and segment.end == delay(1800, estimated=True)


def test_a_run_first_seen_after_the_start_counts_by_its_first_measured_delay() -> None:
    late = [call("A", None, None), call("B", 120, 120), call("C", 120, None)]
    segment = run(late, "A", "C")
    assert segment is not None and segment.start == delay(120, estimated=True)


def test_a_day_not_calling_at_both_has_no_run() -> None:
    assert run([call("A", None, 0), call("B", 0, None)], "A", "C") is None
    assert run([call("B", 0, 0), call("A", 0, None)], "A", "B") is None


def test_the_summary_keeps_the_bad_day_and_uses_the_apis_on_time_band() -> None:
    runs = {
        "2026-10-12": [call("A", None, 0), call("B", 1800, 1800), call("C", None, None)],
        "2026-10-11": [call("A", None, 0), call("B", 0, 0), call("C", 170, None)],
        "2026-10-10": [],
    }
    days = [
        schema.HistoryDay(
            service_date=date.fromisoformat(on),
            trip_id="t",
            cancelled=not calls,
            worked_by=[],
            segment=run(calls, "A", "C"),
        )
        for on, calls in runs.items()
    ]
    result = summary(days, "A", "C")
    assert result.runs == 2
    assert result.on_time_share == 0.5  # 170 s shows as +2 min: on time (up to +2)
    assert (result.median_delay_s, result.median_delay_min) == (170, 2)
    assert result.p90_delay_s == 1800


def test_a_measured_delay_carries_its_shown_minutes_and_band() -> None:
    # Against a whole-minute schedule: 179 s reads +2 (on time), 180 s +3 (late), -61 s -2.
    assert (delay(179).delay_min, delay(179).punctuality) == (2, "on_time")
    assert (delay(180).delay_min, delay(180).punctuality) == (3, "late")
    assert (delay(-60).delay_min, delay(-60).punctuality) == (-1, "on_time")
    assert (delay(-61).delay_min, delay(-61).punctuality) == (-2, "early")
    assert (delay(600).punctuality, delay(None).punctuality) == ("very_late", "unknown")
    # Against a half-minute one (a train's) as a board shows the two times: 8:00 and 7:59.
    train = segment_delay(AT + timedelta(seconds=30), AT - timedelta(seconds=60))
    assert (train.delay_s, train.delay_min, train.punctuality) == (-90, -1, "on_time")


def test_a_stop_counts_every_day_measured_there_by_the_same_band() -> None:
    a, b = stops(
        [
            [call("A", None, 0), call("B", -60, None)],
            [call("A", None, 240), call("B", -120, None)],
            [call("A", 60, None), call("B", None, None)],
        ]
    )
    assert (a.runs, a.on_time_share, a.max_delay_s) == (3, 2 / 3, 240)
    assert (b.runs, b.on_time_share, b.median_delay_s) == (2, 0.5, -120)
