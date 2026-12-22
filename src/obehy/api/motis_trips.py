"""The Oběhy trip a MOTIS trip is (`motis.py`).

A client plans with MOTIS (Transitous or motis.obehy.cz) and, when a trip is opened, sends its
trip ID and stops; the API answers with the whole Oběhy trip and which call each stop is, or says
there is none, and the client keeps MOTIS's data. The API never calls MOTIS. A trip resolves
exactly or not at all: by the feed's own trip ID, by a source key of the dataset's namespace, or,
for a trip ID of an older timetable version, by the journey key history keeps.
"""

from __future__ import annotations

from datetime import date
from typing import cast

from fastapi import APIRouter, Response

from obehy.api import schema
from obehy.api.common import LimitsDep, SnapshotDep, envelope
from obehy.api.db import Snapshot
from obehy.api.motis import (
    Dataset,
    MotisStop,
    MotisTrip,
    datasets,
    parse_stop_id,
    parse_trip_id,
)
from obehy.api.resolve import TripOnDate, by_key, gone, trip_on
from obehy.api.trips import whole_trip

router = APIRouter(tags=["trips"])


def _resolve(snap: Snapshot, motis: MotisTrip, dataset: Dataset) -> str | TripOnDate:
    """The running trip, or why there is none."""

    if dataset.resolve == "source_key":
        found = by_key(snap, cast(str, dataset.trip_namespace), motis.trip_id, motis.service_date)
    else:
        trip = trip_on(snap, motis.trip_id, motis.service_date)
        if trip is not None:
            if trip.runs:
                return trip
            return "not_running"
        # MOTIS may run an older release than ours: its trip ID is then of an older timetable
        # version.
        journey = gone(snap, motis.trip_id, motis.service_date)
        if journey is None:
            return "not_found"
        found = by_key(snap, journey.namespace, journey.key, motis.service_date)
    if found.trip_id is None:
        return found.outcome
    trip = trip_on(snap, found.trip_id, motis.service_date)
    assert trip is not None  # by_key found it running in the same snapshot
    return trip


def _stop_places(
    snap: Snapshot, stop_ids: list[str | None], service_date: date, known: tuple[Dataset, ...]
) -> list[str | None]:
    """The one stop place each MOTIS stop ID names (a platform names its station), else None:
    one key lookup per dataset and one place lookup for them all."""

    parsed = [None if i is None else parse_stop_id(i, known) for i in stop_ids]
    public: dict[int, list[str]] = {}
    by_namespace: dict[str, list[int]] = {}
    for n, stop in enumerate(parsed):
        if stop is None:
            continue
        if stop.dataset.resolve == "trip_id":
            public[n] = [stop.stop_id]
        elif stop.dataset.stop_namespace is not None:
            by_namespace.setdefault(stop.dataset.stop_namespace, []).append(n)
    for namespace, positions in by_namespace.items():
        found: dict[str, list[str]] = {}
        for r in snap.all(
            "motis_stop_keys",
            {
                "namespace": namespace,
                "identifiers": sorted({cast(MotisStop, parsed[n]).stop_id for n in positions}),
                "service_date": service_date,
            },
        ):
            found.setdefault(r["identifier"], []).append(r["public_id"])
        for n in positions:
            public[n] = found.get(cast(MotisStop, parsed[n]).stop_id, [])
    asked = sorted({p for ids in public.values() for p in ids})
    place_of: dict[str, str] = {
        r["asked"]: r["location_id"]
        for r in (snap.all("stops_by_id", {"location_ids": asked}) if asked else [])
    }
    places: list[str | None] = []
    for n in range(len(stop_ids)):
        named = {place_of[p] for p in public.get(n, []) if p in place_of}
        places.append(named.pop() if len(named) == 1 else None)
    return places


def stop_sequences(calls: list[schema.TripCall], places: list[str | None]) -> list[int | None]:
    """Which of the trip's calls each stop place is, in order: the first call there after the
    previous one matched, so a stop either side leaves out does not shift the rest."""

    sequences: list[int | None] = []
    start = 0
    for place in places:
        at = (
            next((n for n in range(start, len(calls)) if calls[n].location_id == place), None)
            if place is not None
            else None
        )
        if at is None:
            sequences.append(None)
        else:
            sequences.append(calls[at].sequence)
            start = at + 1
    return sequences


def leg_span(
    calls: list[schema.TripCall], board: str | None, alight: str | None
) -> list[schema.TripCall] | None:
    """The calls from boarding to alighting, by stop place: the first boarding call that an
    alighting call follows (a loop line calls at a place twice). None when either is not found."""

    if board is None or alight is None:
        return None
    for start, call in enumerate(calls):
        if call.location_id != board:
            continue
        for end in range(start + 1, len(calls)):
            if calls[end].location_id == alight:
                return calls[start : end + 1]
    return None


@router.post(
    "/trips/match",
    response_model=schema.TripMatch,
    responses={422: {"model": schema.Problem}},
    summary="The Oběhy trip a MOTIS trip is, with which of its calls each MOTIS stop is",
)
def match(
    response: Response, snap: SnapshotDep, limits: LimitsDep, asked: schema.TripMatchRequest
) -> schema.TripMatch:
    response.headers["Cache-Control"] = "no-store"
    known = datasets()
    motis = parse_trip_id(asked.trip_id, known)
    if motis is None or motis.dataset is None:
        reason = "malformed" if motis is None else "unknown_dataset"
        return schema.TripMatch(**envelope(snap), trip=None, reason=reason)
    found = _resolve(snap, motis, motis.dataset)
    if isinstance(found, str):
        return schema.TripMatch(**envelope(snap), trip=None, reason=found)
    trip = whole_trip(snap, limits, found)
    board, alight, *stops = _stop_places(
        snap,
        [asked.from_stop_id, asked.to_stop_id, *asked.stop_ids],
        motis.service_date,
        known,
    )
    span = leg_span(trip.calls, board, alight)
    return schema.TripMatch(
        **envelope(snap),
        trip=trip,
        stop_sequences=stop_sequences(trip.calls, stops),
        board_sequence=span[0].sequence if span else None,
        alight_sequence=span[-1].sequence if span else None,
    )
