"""Departure and arrival boards of one or several stop places: scheduled and realtime, both
feeds, with the vehicle on each trip and a cursor for the following rows."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Response
from psycopg.rows import DictRow

from obehy.api import punctuality, schema
from obehy.api.alerts import alert_ids, find_alerts, stop_alert_ids
from obehy.api.codes import step_free, tristate, wheelchair_of
from obehy.api.common import (
    LimitsDep,
    SnapshotDep,
    envelope,
    line,
    realtime_cache,
    seen_since,
    trip_vehicle,
)
from obehy.api.db import Snapshot
from obehy.api.limits import Limits
from obehy.api.params import (
    Cursor,
    ParameterError,
    decode_cursor,
    encode_cursor,
    schedule_spans,
)
from obehy.api.stops import group_members
from obehy.realtime_config import PRAGUE, TimeError, instant

router = APIRouter(tags=["boards"])

Start = Annotated[
    datetime | None, Query(alias="from", description="ISO 8601 with an offset; default now")
]
Minutes = Annotated[int | None, Query(ge=1)]
Limit = Annotated[int | None, Query(ge=1)]
CursorParam = Annotated[str | None, Query(alias="cursor", description="`next` of a previous page")]


def stop_places(snap: Snapshot, ids: list[str]) -> list[schema.Stop]:
    """The stop places named, in the order given, once each (a boarding point names its stop
    place); 404 for any that is none."""

    rows = snap.all("stops_by_id", {"location_ids": ids})
    missing = sorted(set(ids) - {r["asked"] for r in rows})
    if missing:
        raise HTTPException(404, f"no stop place {', '.join(missing)}")
    found: dict[str, schema.Stop] = {}
    for r in rows:
        found.setdefault(r["location_id"], schema.Stop.model_validate(r))
    return list(found.values())


def _board(
    snap: Snapshot,
    limits: Limits,
    stops: list[schema.Stop],
    *,
    arrivals: bool,
    start: datetime | None,
    minutes: int | None,
    limit: int | None,
    cursor: str | None,
) -> tuple[datetime, datetime, list[schema.Departure], str | None]:
    try:
        begin = instant(start if start is not None else snap.now)
    except TimeError:
        raise ParameterError("from needs a UTC offset") from None
    since = instant(begin - timedelta(minutes=limits.lookback_min))
    rows_wanted = min(limit or limits.departures_limit, limits.departures_limit_max)
    after = None if cursor is None else decode_cursor(cursor)
    # Asked for a window, that one; else the short one, and the long one when the short one
    # does not fill the page (a quiet stop's next departures are hours away).
    windows = (
        [min(minutes, limits.departures_minutes_max)]
        if minutes
        else [limits.departures_minutes, limits.departures_minutes_max]
    )
    rows: list[DictRow] = []
    until = begin
    for window in windows:
        until = instant(begin + timedelta(minutes=window))
        spans = schedule_spans(since, until)
        params: dict[str, Any] = {
            "locations": [s.location_id for s in stops],
            "arrivals": arrivals,
            "dates": spans.dates,
            "lo": spans.lo,
            "hi": spans.hi,
            "since": since,
            "start": begin,
            "until": until,
            "release_id": snap.release_id,
            "seen_since": seen_since(snap, limits),
            "after_expected": None if after is None else after.expected,
            "after_scheduled": None if after is None else after.scheduled,
            "after_trip": None if after is None else after.trip_id,
            "after_date": None if after is None else after.service_date,
            "after_location": None if after is None else after.location_id,
            "after_sequence": None if after is None else after.sequence,
            "limit": rows_wanted,
        }
        rows = snap.all("board", params)
        if len(rows) >= rows_wanted:
            break
    # Each trip's vehicle as its trip page shows it: the first of `trip_vehicles.sql`.
    vehicles: dict[tuple[str, date], schema.TripVehicle] = {}
    for v in snap.all(
        "trip_vehicles",
        {
            "trip_ids": [r["trip_id"] for r in rows],
            "service_dates": [r["service_date"] for r in rows],
            "release_id": snap.release_id,
            "seen_since": seen_since(snap, limits),
        },
    ):
        vehicles.setdefault((v["trip_id"], v["service_date"]), trip_vehicle(v))
    ways = {
        (w["trip_id"], w["service_date"], w["sequence"]): w
        for w in snap.all(
            "board_ways",
            {
                "trip_ids": [r["trip_id"] for r in rows],
                "service_dates": [r["service_date"] for r in rows],
                "sequences": [r["sequence"] for r in rows],
                "locations": [r["location_id"] for r in rows],
                "arrivals": arrivals,
                "via": limits.board_via,
            },
        )
    }
    board = [
        schema.Departure(
            trip_id=r["trip_id"],
            service_date=r["service_date"],
            location_id=r["location_id"],
            sequence=r["sequence"],
            line=line(r),
            trip_short_name=r["trip_short_name"],
            headsign=r["headsign"],
            origin=(way := ways[r["trip_id"], r["service_date"], r["sequence"]])["origin"],
            via=way["via"],
            scheduled=r["scheduled"],
            estimated=r["estimated"],
            **asdict(
                punctuality.of_time(
                    r["scheduled"], r["estimated"], r["status"], stale=bool(r["stale"])
                )
            ),
            status=r["status"],
            source_class=r["source_class"],
            stale=r["stale"],
            platform=r["platform"],
            live_platform=r["live_platform"],
            live_sector=r["live_sector"],
            live_platform_text=r["live_platform_text"],
            vehicle=(vehicle := vehicles.get((r["trip_id"], r["service_date"]))),
            sources=list(r["sources"] or []),
            step_free=step_free(
                wheelchair_of(r["wheelchair_kinds"] or [], tristate(r["trip_wheelchair"])),
                None if vehicle is None else vehicle.traits,
            ),
        )
        for r in rows
    ]
    following = None
    if len(rows) == rows_wanted:
        last = rows[-1]
        following = encode_cursor(
            Cursor(
                last["expected"],
                last["scheduled"],
                last["trip_id"],
                last["service_date"],
                last["location_id"],
                last["sequence"],
            )
        )
    return begin.astimezone(PRAGUE), until.astimezone(PRAGUE), board, following


def _ids(stops: str) -> list[str]:
    return [s for s in (part.strip() for part in stops.split(",")) if s]


def _respond(
    response: Response,
    snap: Snapshot,
    limits: Limits,
    ids: list[str],
    *,
    arrivals: bool,
    start: datetime | None,
    minutes: int | None,
    limit: int | None,
    cursor: str | None,
    group: bool = False,
) -> dict[str, Any]:
    realtime_cache(response, limits)
    if not ids:
        raise ParameterError("name at least one stop place")
    if len(ids) > limits.board_stops_max:
        raise ParameterError(f"at most {limits.board_stops_max} stop places")
    stops = stop_places(snap, ids)
    head = stops[0]
    if group:
        members = group_members(snap, head.location_id)
        if members:
            stops = members
            head = next(m for m in members if m.location_id == head.location_id)
    since, until, rows, following = _board(
        snap,
        limits,
        stops,
        arrivals=arrivals,
        start=start,
        minutes=minutes,
        limit=limit,
        cursor=cursor,
    )
    alerts = find_alerts(
        snap,
        limits,
        routes=sorted({r.line.route_id for r in rows}),
        stops=[s.location_id for s in stops],
        trips=sorted({r.trip_id for r in rows}),
    )
    for r in rows:
        r.alert_ids = alert_ids(alerts, route=r.line.route_id, stop=r.location_id, trip=r.trip_id)
    return envelope(snap) | {
        "stop": head,
        "stops": stops,
        "since": since,
        "until": until,
        "arrivals" if arrivals else "departures": rows,
        "next": following,
        "alerts": alerts,
        "stop_alerts": stop_alert_ids(alerts, [s.location_id for s in stops]),
    }


StopsParam = Annotated[str, Query(description="Comma-separated stop place IDs")]
GroupParam = Annotated[
    bool,
    Query(description="With the stop place's group: a station and the stop in front of it"),
]


@router.get(
    "/stop-places/{location_id}/departures",
    response_model=schema.Departures,
    responses={404: {"model": schema.Problem}},
    summary="Departures from a stop place and its boarding points",
)
def departures(
    response: Response,
    snap: SnapshotDep,
    limits: LimitsDep,
    location_id: str,
    start: Start = None,
    minutes: Minutes = None,
    limit: Limit = None,
    cursor: CursorParam = None,
    group: GroupParam = False,
) -> schema.Departures:
    body = _respond(
        response,
        snap,
        limits,
        [location_id],
        arrivals=False,
        start=start,
        minutes=minutes,
        limit=limit,
        cursor=cursor,
        group=group,
    )
    return schema.Departures(**body)


@router.get(
    "/departures",
    response_model=schema.Departures,
    responses={404: {"model": schema.Problem}},
    summary="One board of departures from several stop places",
)
def departures_of(
    response: Response,
    snap: SnapshotDep,
    limits: LimitsDep,
    stops: StopsParam,
    start: Start = None,
    minutes: Minutes = None,
    limit: Limit = None,
    cursor: CursorParam = None,
) -> schema.Departures:
    body = _respond(
        response,
        snap,
        limits,
        _ids(stops),
        arrivals=False,
        start=start,
        minutes=minutes,
        limit=limit,
        cursor=cursor,
    )
    return schema.Departures(**body)


@router.get(
    "/stop-places/{location_id}/arrivals",
    response_model=schema.Arrivals,
    responses={404: {"model": schema.Problem}},
    summary="Arrivals at a stop place and its boarding points",
)
def arrivals(
    response: Response,
    snap: SnapshotDep,
    limits: LimitsDep,
    location_id: str,
    start: Start = None,
    minutes: Minutes = None,
    limit: Limit = None,
    cursor: CursorParam = None,
    group: GroupParam = False,
) -> schema.Arrivals:
    body = _respond(
        response,
        snap,
        limits,
        [location_id],
        arrivals=True,
        start=start,
        minutes=minutes,
        limit=limit,
        cursor=cursor,
        group=group,
    )
    return schema.Arrivals(**body)


@router.get(
    "/arrivals",
    response_model=schema.Arrivals,
    responses={404: {"model": schema.Problem}},
    summary="One board of arrivals at several stop places",
)
def arrivals_of(
    response: Response,
    snap: SnapshotDep,
    limits: LimitsDep,
    stops: StopsParam,
    start: Start = None,
    minutes: Minutes = None,
    limit: Limit = None,
    cursor: CursorParam = None,
) -> schema.Arrivals:
    body = _respond(
        response,
        snap,
        limits,
        _ids(stops),
        arrivals=True,
        start=start,
        minutes=minutes,
        limit=limit,
        cursor=cursor,
    )
    return schema.Arrivals(**body)
