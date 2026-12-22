"""The project API against a loaded and activated fixture release with realtime state rows,
written with SQL as the Rust worker writes them (`tests/db/worker_rows.py`)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from obehy.api import app_releases
from obehy.api.app import create_app
from obehy.api.app_notices import load_notices
from obehy.api.db import Snapshot
from obehy.realtime.jobs import prune_alerts
from obehy.reference import duk_register, vehicle_list
from obehy.reference.load import load_dataset
from obehy.release import activate as activation
from obehy.release.contract import load_contract
from obehy.release.load import load_release
from tests.db.serving_fixture import Rows, czptt_rows, jdf_rows, write_release
from tests.db.worker_rows import Alert, write_alerts

pytestmark = pytest.mark.postgres

CONTRACT = load_contract()
RUN = "Pa:0054:KT----06600A:00:2026"


def _jdf() -> Rows:
    rows = jdf_rows()
    # Passengers may board at the last call too: it is still not a departure.
    rows["trip_call"][1]["pickup_type"] = 0
    rows["trip"].append(
        {"trip_id": "jdf:trip:2", "route_id": "jdf:route:000001", "service_id": "jdf:service:1"}
    )
    # A post whose position is surveyed, at a stop place without one.
    rows["location"].append(
        {
            "location_id": "jdf:stop:2:post:1",
            "kind": "boarding_point",
            "domain": "surface",
            "parent_location_id": "jdf:stop:2",
            "name": "Nový Bor,,nám.",
            "public_code": "2",
            "coordinate_precision": "exact",
            "coordinate_source": "osm",
            "longitude": 14.6,
            "latitude": 50.76,
        }
    )
    # A post the post estimator chose, at a stop place whose own position is its centre.
    rows["location"].append(
        {
            "location_id": "jdf:stop:1:est:1",
            "kind": "boarding_point",
            "domain": "surface",
            "parent_location_id": "jdf:stop:1",
            "name": "Česká Lípa,,aut.nádr.",
            "coordinate_precision": "estimated",
            "coordinate_source": "post_estimate",
            "longitude": 14.542,
            "latitude": 50.682,
        }
    )
    # The bus runs on as trip 2 (as a national line goes on abroad, THRU-R006).
    rows["transfer"].append(
        {
            "transfer_key": "jdf:transfer:in-seat",
            "from_trip_id": "jdf:trip:1",
            "to_trip_id": "jdf:trip:2",
            "transfer_type": 4,
        }
    )
    posts = {1: "jdf:stop:1:est:1", 2: "jdf:stop:2:post:1"}
    for sequence, location, seconds in ((1, "jdf:stop:1", 88200), (2, "jdf:stop:2", 89100)):
        rows["trip_call"].append(
            {
                "trip_id": "jdf:trip:2",
                "sequence": sequence,
                "location_id": location,
                "boarding_point_id": posts[sequence],
                "passenger_service": True,
                "scheduled_arrival": seconds,
                "scheduled_departure": seconds,
                "pickup_type": 0,
                "dropoff_type": 0,
                "timepoint": True,
            }
        )
    rows["source_key"].append(
        {
            **rows["source_key"][0],
            "namespace": "pid:gtfs_trip_id",
            "identifier": "P1",
            "binding_method": "regional_overlay",
        }
    )
    # PID's own IDs of the line and the stop, which its alerts name (keys valid on any date).
    for kind, namespace, identifier, public_id in (
        ("route", "pid:gtfs_route_id", "L1", "jdf:route:000001"),
        ("location", "pid:gtfs_stop_id", "U1Z1", "jdf:stop:1"),
    ):
        rows["source_key"].append(
            {
                "entity_kind": kind,
                "namespace": namespace,
                "identifier": identifier,
                "public_id": public_id,
                "valid_from": date(2026, 1, 1),
                "valid_to": date(2099, 12, 31),
                "binding_method": "identity",
            }
        )
    # Fixed codes: X and @ on the trip, O for bicycles, T (on request) at Nový Bor, the line in
    # PID (30001), and a barrier-free stop with a toilet.
    rows["location"][0]["wheelchair_boarding"] = 1

    def assign(n: int, scope: str, kind: str, code: str, **target: Any) -> dict[str, Any]:
        return {
            "assignment_id": f"jdf:assignment:x{n}",
            "scope": scope,
            "kind": kind,
            "source_code": code,
            **target,
        }

    trip = {"trip_id": "jdf:trip:1"}
    rows["assignment"] += [
        assign(1, "trip", "calendar_designation", "X", **trip),
        assign(2, "trip", "wheelchair_accessible_vehicle", "@", **trip),
        assign(3, "trip", "bicycle_transport", "O", **trip),
        assign(4, "call", "on_request", "T", **trip, call_sequence=2),
        assign(5, "route", "integrated_transport", "30001", route_id="jdf:route:000001"),
        assign(6, "location", "wheelchair_accessible", "@", location_id="jdf:stop:1"),
        assign(7, "location", "toilet", "W", location_id="jdf:stop:1"),
    ]
    return rows


def _czptt() -> Rows:
    """Train 6600 on the 7th as a run of two parts: Česká Lípa hl.n. ~ Zákupy | Zákupy Mimoň."""

    rows = czptt_rows()
    station = dict(rows["location"][0])
    for code, name, lon in (("CZ54002", "Zákupy", 14.64), ("CZ54003", "Mimoň", 14.72)):
        rows["location"].append(
            station | {"location_id": f"czptt:location:{code}", "name": name, "longitude": lon}
        )

    def call(trip: str, sequence: int, code: str, arrival: int, departure: int) -> dict[str, Any]:
        return {
            "trip_id": trip,
            "sequence": sequence,
            "location_id": f"czptt:location:{code}",
            "passenger_service": True,
            "scheduled_arrival": arrival,
            "scheduled_departure": departure,
            "pickup_type": 0,
            "dropoff_type": 0,
            "timepoint": True,
        }

    first, second = "czptt:trip:1:1", "czptt:trip:1:2"
    rows["trip_call"].append(call(first, 3, "CZ54002", 6 * 3600 + 900, 6 * 3600 + 960))
    rows["trip"].append(rows["trip"][0] | {"trip_id": second, "run_key": RUN, "run_part": 2})
    rows["trip"][0]["run_key"] = RUN
    rows["trip_call"] += [
        call(second, 3, "CZ54002", 6 * 3600 + 900, 6 * 3600 + 960),
        call(second, 4, "CZ54003", 6 * 3600 + 1800, 6 * 3600 + 1800),
    ]
    rows["source_key"].append(rows["source_key"][0] | {"public_id": second})
    # ČD's: each part's CZPTT TR key (company 1154) and the stations' SR70 codes, which the
    # composition lookup plans with.
    for part, public_id in enumerate((first, second)):
        rows["source_key"].append(
            rows["source_key"][0]
            | {
                "namespace": "czptt:tr",
                "identifier": f"Tr:1154:--KADR006600:0{part}:2026",
                "public_id": public_id,
            }
        )
    for code in ("54000", "54002", "54003"):
        rows["source_key"].append(
            rows["source_key"][0]
            | {
                "entity_kind": "location",
                "namespace": "sr70",
                "identifier": code,
                "public_id": f"czptt:location:CZ{code}",
            }
        )
    return rows


_ALERT = Alert(
    source="pid",
    channel="alerts",
    alert_id="alert-1",
    cause="CONSTRUCTION",
    effect="DETOUR",
    severity="UNKNOWN_SEVERITY",
    header={"cs": "Česká Lípa"},
    description={"cs": "Linka 1 jede odklonem."},
    entities=(("route", "pid:gtfs_route_id", "L1"), ("route", "pid:gtfs_route_id", "L1001")),
)
_INFOTEXT = Alert(
    source="pid",
    channel="infotexts",
    alert_id="infotext-1",
    cause="UNKNOWN_CAUSE",
    effect="UNKNOWN_EFFECT",
    severity="SEVERE",
    header={"cs": "Zastávka přesunuta.", "en": "Stop moved."},
    entities=(("stop", "pid:gtfs_stop_id", "U1Z1"),),
    details={"display_type": "general"},
)

# What the worker's vehicle book makes of this fixture's reports and registry: bus 1001 is
# duk:1001 by its own ID, MPV net's report by the plate the registry binds to it; the profile
# merges the DÚK register, our own list and the live attributes (the low-floor one disagrees).
_IDENTITIES = (
    ("duk", "1001", "duk:1001", "source"),
    ("mpvnet", "4U1 2345", "duk:1001", "identifier"),
    ("duk", "1002", "duk:1002", None),
    ("duk", "1003", "duk:1003", None),
    ("sz", "7", "sz:7", None),
)


def _statement(value: str, origin: str, source: str, live: bool) -> dict[str, Any]:
    return {"value": value, "origin": origin, "source": source, "observed_at": live or None}


def _attribute(name: str, *statements: dict[str, Any], conflict: bool = False) -> dict[str, Any]:
    first = statements[0]
    return {"attribute": name, **first, "conflict": conflict, "statements": list(statements)}


_PROFILE_ATTRIBUTES = [
    _attribute("air_conditioning", _statement("true", "live", "duk", True)),
    _attribute("alternative_fuel", _statement("false", "curated", "duk-register", False)),
    _attribute("contactless_payment", _statement("false", "curated", "duk-register", False)),
    _attribute("fleet_number", _statement("1001", "curated", "duk-register", False)),
    _attribute(
        "licence_plate",
        _statement("4U1 2345", "curated", "vehicles", False),
        _statement("4U1 2345", "live", "mpvnet", True),
    ),
    _attribute(
        "low_floor",
        _statement("true", "curated", "duk-register", False),
        _statement("false", "live", "duk", True),
        conflict=True,
    ),
    _attribute("manufacturer", _statement("Iveco", "model", "duk-register", False)),
    _attribute("model", _statement("Crossway LE LINE 13M", "model", "duk-register", False)),
    _attribute(
        "operator",
        _statement("Arriva", "curated", "vehicles", False),
        _statement("AKV bus", "curated", "duk-register", False),
        conflict=True,
    ),
    _attribute("usb", _statement("false", "curated", "duk-register", False)),
    _attribute("year", _statement("2014", "curated", "duk-register", False)),
]


def _profile_attributes(stated: str) -> list[dict[str, Any]]:
    """The attributes with the live statements' times (`observed_at` true above) set."""

    def timed(item: dict[str, Any]) -> dict[str, Any]:
        return {**item, "observed_at": stated if item["observed_at"] else None}

    return [
        {**timed(a), "statements": [timed(s) for s in a["statements"]]} for a in _PROFILE_ATTRIBUTES
    ]


def _identify_vehicles(connection: psycopg.Connection) -> None:
    """What the worker writes each tick: which vehicle each report is, and the profiles."""

    for source, vehicle, vehicle_id, bound_by in _IDENTITIES:
        connection.execute(
            "UPDATE rt.vehicle_state_current SET vehicle_id = %s, bound_by = %s"
            " WHERE source = %s AND source_vehicle_id = %s",
            (vehicle_id, bound_by, source, vehicle),
        )
    row = connection.execute("SELECT max(last_seen) FROM rt.vehicle_attribute_observed").fetchone()
    assert row is not None
    stated = cast(datetime, row[0]).astimezone(UTC).isoformat()
    connection.execute(
        "INSERT INTO rt.vehicle_profile (vehicle_id, registered, public_label, manufacturer,"
        " model, low_floor, air_conditioning, wheelchair_accessible, operator, licence_plate,"
        " fleet_number, datasets, sources, attributes, last_stated) VALUES ('duk:1001', true,"
        " NULL, 'Iveco', 'Crossway LE LINE 13M', true, true, NULL, 'Arriva', '4U1 2345', '1001',"
        " '{vehicles,duk-register}', '{duk,mpvnet}', %s,"
        " (SELECT max(last_seen) FROM rt.vehicle_attribute_observed))",
        (Jsonb(_profile_attributes(stated)),),
    )


def _call(sequence: int, location: str, status: str, at: str | None) -> dict[str, Any]:
    stamp = None if at is None else f"{at}+02:00"
    return {
        "sequence": sequence,
        "location_id": location,
        "visit_n": 0,
        "status": status,
        # As the core writes it: a call with a crossing or event has been left.
        "passed": status in ("actual", "inferred"),
        "estimated_arrival": stamp,
        "estimated_departure": stamp,
        "source_class": "gps" if status not in ("scheduled", "cancelled") else None,
        "passenger": True,
        "platform": None,
    }


def _state(
    connection: psycopg.Connection,
    journey: tuple[str, str, str, str],
    trip_id: str,
    calls: list[dict[str, Any]],
    parts: list[tuple[str, int, int]],
    release: str = "run-a",
) -> None:
    connection.execute(
        "INSERT INTO rt.trip_state_current VALUES"
        " (%s, %s, %s, %s, %s, %s, 'running', 600, false, false, now(), %s)",
        (*journey, release, trip_id, json.dumps(calls)),
    )
    for part, first, last in parts:
        connection.execute(
            "INSERT INTO rt.trip_part_current VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (*journey, part, first, last, release),
        )


def _vehicles(connection: psycopg.Connection) -> None:
    """A fresh bus on trip 1, one an hour old, an unmatched one, one of another release."""

    connection.execute(
        "INSERT INTO rt.vehicle_state_current (feed, source, source_vehicle_id, status, last_seen,"
        " key_namespace, key, service_date, trip_id, latitude, longitude, bearing, release_id)"
        " VALUES ('jdf', 'duk', '1001', 'running', now() - interval '30 seconds',"
        " 'pid:gtfs_trip_id', 'P1', '2026-10-06', 'jdf:trip:1', 50.68, 14.54, 90, 'run-a'),"
        " ('jdf', 'duk', '1002', 'running', now() - interval '1 hour', NULL, NULL, NULL, NULL,"
        " 50.68, 14.54, NULL, 'run-a'),"
        " ('jdf', 'duk', '1003', 'unmatched', now(), NULL, NULL, NULL, NULL,"
        " 50.681, 14.541, NULL, 'run-a'),"
        " ('czptt', 'sz', '7', 'running', now(), NULL, NULL, NULL, NULL,"
        " 50.68, 14.54, NULL, 'run-old'),"
        # MPVnet reports bus 1001 too, by its plate.
        " ('jdf', 'mpvnet', '4U1 2345', 'running', now() - interval '50 seconds',"
        " 'cis:line_trip', '000001:1', '2026-10-06', 'jdf:trip:1', 50.6801, 14.5401, 92,"
        " 'run-a')"
    )
    connection.execute(
        "INSERT INTO rt.vehicle_attribute_observed VALUES"
        " ('mpvnet', '4U1 2345', 'licence_plate', '4U1 2345', now(), now()),"
        " ('duk', '1001', 'low_floor', 'false', now(), now()),"
        " ('duk', '1001', 'air_conditioning', 'true', now(), now())"
    )
    # Before the plate was known both reports ran trip 1 side by side: a pairing candidate.
    connection.execute(
        "INSERT INTO rt.vehicle_pairing VALUES ('duk', '1001', 'mpvnet', '4U1 2345',"
        " now() - interval '2 minutes', now() - interval '1 minute', 2, false,"
        ' \'{"feed": "jdf", "namespace": "cis:line_trip", "key": "000001:1",'
        ' "service_date": "2026-10-06"}\')'
    )
    # The registry: the DÚK seed knows 1001, our own list adds its plate.
    load_dataset(
        connection,
        duk_register.parse(
            "vehicle_id,source,source_vehicle_id,manufacturer,model,mode,fleet_number,"
            "operator,year,low_floor,contactless_payment,alternative_fuel,usb\n"
            "duk:1001,duk,1001,Iveco,Crossway LE LINE 13M,bus,1001,AKV bus,2014,true,false,"
            "false,false\n",
            "seed-1",
        ),
    )
    load_dataset(
        connection,
        vehicle_list.parse(
            "vehicle_id,licence_plate,operator\nduk:1001,4U1 2345,Arriva\n", "own-1"
        ),
    )


@pytest.fixture
def client(
    connection: psycopg.Connection, database_url: str, tmp_path: Path
) -> Iterator[TestClient]:
    release = write_release(tmp_path, "run-a", jdf=_jdf(), czptt=_czptt())
    load_release(connection, release, CONTRACT, report=lambda _: None)
    activation.activate(connection, CONTRACT, "run-a")

    stop = "jdf:stop:1"
    pid = ("jdf", "pid:gtfs_trip_id", "P1", "2026-10-06")
    _state(
        connection,
        pid,
        "jdf:trip:1",
        [
            _call(1, stop, "predicted", "2026-10-06T06:10:00"),
            _call(2, "jdf:stop:2", "predicted", "2026-10-06T06:25:00"),
        ],
        [("jdf:trip:1", 0, 1)],
    )
    connection.execute(
        "UPDATE rt.trip_state_current SET sources = %s WHERE key = 'P1'",
        (
            json.dumps(
                [
                    {
                        "source": "duk",
                        "heard_at": "2026-10-06T04:09:00+00:00",
                        "position_at": "2026-10-06T04:09:00+00:00",
                        "delay_s": 600,
                        "leads_position": True,
                    },
                    {
                        "source": "pid",
                        "heard_at": "2026-10-06T06:08:30+02:00",
                        "position_at": None,
                        "delay_s": 540,
                        "leads_position": False,
                    },
                ]
            ),
        ),
    )
    # The state of an older release is never shown with this one.
    _state(
        connection,
        ("jdf", "pid:gtfs_trip_id", "P1", "2026-10-08"),
        "jdf:trip:1",
        [_call(1, stop, "predicted", "2026-10-08T06:10:00"), _call(2, stop, "scheduled", None)],
        [("jdf:trip:1", 0, 1)],
        release="run-old",
    )
    # The rail run: one journey over both parts, its own trip ID; the junction is one call.
    _state(
        connection,
        ("czptt", "czptt:pa", RUN, "2026-10-07"),
        f"run:{RUN}:1,2",
        [
            _call(1, "czptt:location:CZ54000", "actual", "2026-10-07T06:07:00"),
            _call(2, "czptt:location:CZ54001", "actual", "2026-10-07T06:09:00"),
            # The station board shows a platform and a track (sz-tabule, two columns).
            _call(3, "czptt:location:CZ54002", "predicted", "2026-10-07T06:19:00")
            | {
                "platform": {
                    "platform": "2",
                    "track": "3J",
                    "code": "2/3",
                    "sector": "J",
                    "boarding_point_id": None,
                }
            },
            _call(4, "czptt:location:CZ54003", "predicted", "2026-10-07T06:33:00"),
        ],
        [("czptt:trip:1:1", 0, 2), ("czptt:trip:1:2", 2, 3)],
    )
    # PID cancelled trip 2 of the 6th (its 24:30 run).
    p2 = ("jdf", "pid:gtfs_trip_id", "P2", "2026-10-06")
    _state(
        connection,
        p2,
        "jdf:trip:2",
        [_call(1, stop, "cancelled", None), _call(2, "jdf:stop:2", "cancelled", None)],
        [("jdf:trip:2", 0, 1)],
    )
    connection.execute(
        "UPDATE rt.trip_state_current SET lifecycle = 'cancelled', delay_s = NULL WHERE key = 'P2'"
    )
    _vehicles(connection)
    # A trip ID of an earlier timetable version, kept by history.
    connection.execute(
        "CREATE TABLE history.journey_schedule_test PARTITION OF history.journey_schedule"
        " FOR VALUES FROM ('2026-10-01') TO ('2026-11-01')"
    )
    connection.execute(
        "INSERT INTO history.derivation (core_version, policy_version, release_id)"
        " VALUES ('c', 'p', 'run-old')"
    )
    # Its line as it ran is kept with it: the route is still in the release, the trip is not.
    connection.execute(
        "INSERT INTO history.journey_schedule (feed, key_namespace, key, service_date, revision,"
        " release_id, trip_id, route_name, headsign, derivation_id, route_id, mode, agency_id)"
        " VALUES ('jdf', 'cis:line_trip', '000001:1', '2026-10-06', 1, 'run-old',"
        " 'jdf:trip:old', '1', 'Nový Bor', (SELECT min(derivation_id) FROM history.derivation),"
        " 'jdf:route:000001', 'bus', 'jdf:agency:1')"
    )
    # That run's calls and what it did: left 2 min late, arrived 1 min late.
    for table in (
        "journey",
        "journey_call",
        "actual_stop_event",
        "journey_link",
        "journey_cancellation",
        "vehicle_assignment",
    ):
        connection.execute(
            f"CREATE TABLE history.{table}_test PARTITION OF history.{table}"
            " FOR VALUES FROM ('2026-10-01') TO ('2026-11-01')"
        )
    connection.execute(
        "INSERT INTO history.journey (feed, key_namespace, key, service_date, first_bound_at,"
        " latest_revision) VALUES ('jdf', 'cis:line_trip', '000001:1', '2026-10-06',"
        " '2026-10-06 05:50+02', 1)"
    )
    # A PID metro run, its vehicle ID made of its trip: no physical vehicle (pid.toml).
    connection.execute(
        "INSERT INTO history.journey (feed, key_namespace, key, service_date, first_bound_at,"
        " latest_revision) VALUES ('jdf', 'pid:gtfs_trip_id', 'M1', '2026-10-06',"
        " '2026-10-06 05:50+02', 1)"
    )
    connection.execute(
        "INSERT INTO history.journey_schedule (feed, key_namespace, key, service_date, revision,"
        " release_id, trip_id, route_name, headsign, derivation_id, route_id, mode, agency_id)"
        " VALUES ('jdf', 'pid:gtfs_trip_id', 'M1', '2026-10-06', 1, 'run-old', 'jdf:trip:m1',"
        " 'A', 'Depo Hostivař', (SELECT min(derivation_id) FROM history.derivation),"
        " 'jdf:route:000001', 'metro', 'jdf:agency:1')"
    )
    connection.execute(
        "INSERT INTO history.term (value) VALUES ('jdf:stop:1'), ('jdf:stop:2'),"
        " ('Česká Lípa,,aut.nádr.'), ('Nový Bor,,nám.'), ('gps'), ('inferred'), ('duk')"
    )
    connection.execute(
        "INSERT INTO history.journey_call (journey_id, service_date, revision, ordinal,"
        " location_term, visit_n, passenger_service, scheduled_arrival, scheduled_departure,"
        " name_term)"
        " SELECT j.journey_id, j.service_date, 1, o, l.term_id, 0, true, s, s, n.term_id"
        " FROM history.journey j,"
        " (VALUES (1, 'jdf:stop:1', 21600, 'Česká Lípa,,aut.nádr.'),"
        "  (2, 'jdf:stop:2', 22500, 'Nový Bor,,nám.')) v (o, location, s, name)"
        " JOIN history.term l ON l.value = v.location JOIN history.term n ON n.value = v.name"
    )
    connection.execute(
        "INSERT INTO history.actual_stop_event (journey_id, service_date, location_term,"
        " visit_n, event_type, revision, event_time, interval_lo, interval_hi, method_term,"
        " source_term, derivation_id)"
        " SELECT j.journey_id, j.service_date, l.term_id, 0, e::history.event_kind, 1, t, t, t,"
        " m.term_id, (SELECT term_id FROM history.term WHERE value = 'duk'),"
        " (SELECT min(derivation_id) FROM history.derivation)"
        " FROM history.journey j,"
        " (VALUES ('jdf:stop:1', 'departure', timestamptz '2026-10-06 06:02+02', 'gps'),"
        "  ('jdf:stop:2', 'arrival', timestamptz '2026-10-06 06:16+02', 'inferred'))"
        " v (location, e, t, method)"
        " JOIN history.term l ON l.value = v.location JOIN history.term m ON m.value = v.method"
    )
    # It was cancelled on the 6th, then seen running after all.
    connection.execute(
        "INSERT INTO history.journey_cancellation VALUES ('jdf', 'cis:line_trip', '000001:1',"
        " '2026-10-06', 'pid', '2026-10-06 05:55+02', '2026-10-06 05:55+02',"
        " '2026-10-06 06:01+02', (SELECT min(derivation_id) FROM history.derivation))"
    )
    # Bus 1001 ran that journey and then one not in the release; MPVnet saw the bus on it by
    # its plate, which the registry binds to it: the worker wrote both reports as duk:1001.
    connection.execute(
        "INSERT INTO history.vehicle_assignment VALUES"
        " ('jdf', 'duk', '1001', 'cis:line_trip', '000001:1', '2026-10-06',"
        "  '2026-10-06 05:58+02', '2026-10-06 06:16+02', 'keyed',"
        "  (SELECT min(derivation_id) FROM history.derivation), 'duk:1001'),"
        " ('jdf', 'duk', '1001', 'cis:line_trip', '000009:9', '2026-10-06',"
        "  '2026-10-06 06:30+02', '2026-10-06 07:00+02', 'keyed',"
        "  (SELECT min(derivation_id) FROM history.derivation), 'duk:1001'),"
        " ('jdf', 'mpvnet', '4U1 2345', 'cis:line_trip', '000001:1', '2026-10-06',"
        "  '2026-10-06 05:59+02', '2026-10-06 06:15+02', 'keyed',"
        "  (SELECT min(derivation_id) FROM history.derivation), 'duk:1001'),"
        " ('jdf', 'pid', 'trip:M1', 'pid:gtfs_trip_id', 'M1', '2026-10-06',"
        "  '2026-10-06 06:00+02', '2026-10-06 06:20+02', 'keyed',"
        "  (SELECT min(derivation_id) FROM history.derivation), 'pid:trip:M1')"
    )
    # Train 6600 continues as 6601 and continued from 6599 (neither in the release).
    connection.execute(
        "INSERT INTO history.journey_link VALUES"
        " ('czptt', 'czptt:train_number', '6600', 'czptt:train_number', '6601', '2026-10-07',"
        "  'continues_as', (SELECT min(derivation_id) FROM history.derivation)),"
        " ('czptt', 'czptt:train_number', '6599', 'czptt:train_number', '6600', '2026-10-07',"
        "  'continues_as', (SELECT min(derivation_id) FROM history.derivation))"
    )
    # PID alerts: line 1 detoured (also naming a rail line no key resolves), and an infotext at
    # the stop.
    write_alerts(connection, [_ALERT, _INFOTEXT])
    _identify_vehicles(connection)
    with TestClient(create_app(database_url), follow_redirects=False) as test_client:
        yield test_client


def _get(client: TestClient, path: str, status: int = 200, **params: Any) -> Any:
    """GET `/api/v1<path>`; `start` is sent as `from`."""

    if "start" in params:
        params["from"] = params.pop("start")
    response = client.get(f"/api/v1{path}", params=params)
    assert response.status_code == status, response.text
    return response.json()


def _times(departures: list[dict[str, Any]]) -> list[tuple[str, str, str | None, str]]:
    return [(d["trip_id"], d["scheduled"], d["estimated"], d["status"]) for d in departures]


def test_status_names_the_active_release(client: TestClient) -> None:
    body = _get(client, "/status")
    assert (body["release_id"], body["api_version"], body["sources"]) == ("run-a", "1", [])
    # The newest report of each source of this release (an older release's are not its).
    realtime = {r["source"]: r for r in body["realtime"]}
    assert sorted(realtime) == ["duk", "mpvnet"]
    assert realtime["duk"]["label"]["cs"] == "DÚK (TMD)"
    assert body["realtime_at"] == max(r["last_seen"] for r in body["realtime"])


def test_stop_search_ignores_case_and_diacritics(client: TestClient) -> None:
    # The station and the bus station in front of it are one result: the one found.
    names = [s["name"] for s in _get(client, "/stops", q="ceska LIPA")["stops"]]
    assert names == ["Česká Lípa hl.n."]
    assert [s["name"] for s in _get(client, "/stops", q="lipa aut")["stops"]] == [
        "Česká Lípa,,aut.nádr."
    ]
    assert [s["name"] for s in _get(client, "/stops", q="zakupy")["stops"]] == ["Zákupy"]
    # A word cut short, in the question or in the name.
    for text in ("ceska lipa hl.n.", "česká lípa hlavní nádraží", "lip hl"):
        assert [s["name"] for s in _get(client, "/stops", q=text)["stops"]] == ["Česká Lípa hl.n."]
    assert _get(client, "/stops", q="lipa xy")["stops"] == []
    problem = _get(client, "/stops", 422, q="x")
    assert problem["status"] == 422 and "letters" in problem["detail"]


def test_stops_in_a_viewport_and_its_cap(client: TestClient) -> None:
    stops = _get(client, "/stops", bbox="14.5,50.6,14.6,50.7")["stops"]
    # The railway point is not a stop; Nový Bor has no coordinates.
    assert [s["location_id"] for s in stops] == ["czptt:location:CZ54000", "jdf:stop:1"]
    response = client.get("/api/v1/stops", params={"bbox": "12,48,19,51"})
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"


def test_a_stop_place_with_its_posts_lines_and_release_etag(client: TestClient) -> None:
    response = client.get("/api/v1/stop-places/jdf:stop:1:post:1")
    body = response.json()
    assert body["stop"]["location_id"] == "jdf:stop:1"
    assert [(b["location_id"], b["public_code"]) for b in body["boarding_points"]] == [
        ("jdf:stop:1:post:1", "1"),
        ("jdf:stop:1:est:1", None),
    ]
    assert body["lines"] is None  # only asked for: a hub has hundreds
    with_lines = _get(client, "/stop-places/jdf:stop:1", include="lines")
    assert [line["short_name"] for line in with_lines["lines"]] == ["1"]
    assert response.headers["etag"] == '"run-a"'
    again = client.get("/api/v1/stop-places/jdf:stop:1", headers={"If-None-Match": '"run-a"'})
    assert again.status_code == 304
    _get(client, "/stop-places/czptt:location:CZ54001", 404)  # a railway point


def test_departures_scheduled_and_late(client: TestClient) -> None:
    board = "/stop-places/jdf:stop:1/departures"
    monday = _get(client, board, start="2026-10-05T05:50:00+02:00")["departures"]
    assert _times(monday) == [("jdf:trip:1", "2026-10-05T06:00:00+02:00", None, "scheduled")]
    assert monday[0]["platform"] == "1" and monday[0]["line"]["short_name"] == "1"
    # The timetable's "@": step-free with no vehicle known yet.
    assert monday[0]["step_free"] == "accessible" and monday[0]["vehicle"] is None
    # Scheduled 06:00, five minutes ago, but expected at 06:10: still on the board.
    late = _get(client, board, start="2026-10-06T06:05:00+02:00")["departures"]
    assert _times(late) == [
        ("jdf:trip:1", "2026-10-06T06:00:00+02:00", "2026-10-06T06:10:00+02:00", "predicted")
    ]
    assert (late[0]["delay_min"], late[0]["punctuality"]) == (10, "very_late")
    assert (late[0]["source_class"], late[0]["stale"]) == ("gps", False)
    # Wednesday the 7th has no service; the 8th's state belongs to another release.
    assert _get(client, board, start="2026-10-07T05:50:00+02:00")["departures"] == []
    thursday = _get(client, board, start="2026-10-08T05:50:00+02:00")["departures"]
    assert _times(thursday) == [("jdf:trip:1", "2026-10-08T06:00:00+02:00", None, "scheduled")]
    _get(client, board, 422, start="2026-10-08T05:50:00")  # no offset


def test_departures_past_midnight_and_never_the_last_call(client: TestClient) -> None:
    night = _get(
        client,
        "/stop-places/jdf:stop:1/departures",
        minutes=30,
        start="2026-10-06T00:20:00+02:00",
    )["departures"]
    assert [(d["trip_id"], d["service_date"], d["scheduled"]) for d in night] == [
        ("jdf:trip:2", "2026-10-05", "2026-10-06T00:30:00+02:00")
    ]
    last = _get(client, "/stop-places/jdf:stop:2/departures", start="2026-10-05T00:00:00+02:00")
    assert last["departures"] == []


def test_a_rail_part_departs_with_the_run_realtime(client: TestClient) -> None:
    # Zákupy ends part 1 and starts part 2: only part 2 departs, with the run's estimate.
    board = _get(
        client,
        "/stop-places/czptt:location:CZ54002/departures",
        start="2026-10-07T06:10:00+02:00",
    )["departures"]
    assert _times(board) == [
        ("czptt:trip:1:2", "2026-10-07T06:16:00+02:00", "2026-10-07T06:19:00+02:00", "predicted")
    ]
    assert (board[0]["delay_min"], board[0]["punctuality"]) == (3, "late")
    assert (board[0]["live_platform"], board[0]["live_sector"]) == ("2/3", "J")
    # The run from part 1 on: Zákupy, where part 1 ends and part 2 starts, is one call with
    # part 2's departure; every call long passed (the 7th is weeks ago).
    run = _get(client, "/trips/czptt:trip:1:1/2026-10-07", include="run")["run"]
    at = [c["call"]["location_id"] for c in run["calls"]]
    assert at.count("czptt:location:CZ54002") == 1
    zakupy = run["calls"][at.index("czptt:location:CZ54002")]
    assert (zakupy["trip_id"], zakupy["call"]["scheduled_departure"]) == (
        "czptt:trip:1:1",
        "2026-10-07T06:16:00+02:00",
    )
    assert run["calls"][-1]["trip_id"] == "czptt:trip:1:2"
    assert all(c["call"]["passed"] for c in run["calls"]) and run["next"] is None
    assert [c["call"]["live_platform"] for c in run["calls"]].count("2/3") == 1


def test_a_merged_run_call_takes_the_live_platform_of_the_trip_it_goes_on_as(
    client: TestClient, connection: psycopg.Connection
) -> None:
    # Only part 2 has realtime at Zákupy, the stop where part 1 ends.
    connection.execute(
        "UPDATE rt.trip_part_current SET last_call = 1 WHERE trip_id = 'czptt:trip:1:1'"
    )
    part = _get(client, "/trips/czptt:trip:1:1/2026-10-07")
    assert part["calls"][-1]["live_platform"] is None
    run = _get(client, "/trips/czptt:trip:1:1/2026-10-07", include="run")["run"]
    assert [
        (c["call"]["live_platform"], c["call"]["live_sector"])
        for c in run["calls"]
        if c["call"]["location_id"] == "czptt:location:CZ54002"
    ] == [("2/3", "J")]


def test_a_rail_part_shows_the_whole_run_with_the_parts_before_it(client: TestClient) -> None:
    run = _get(client, "/trips/czptt:trip:1:2/2026-10-07", include="run")["run"]
    parts = [c["trip_id"] for c in run["calls"]]
    assert parts[0] == "czptt:trip:1:1" and parts[-1] == "czptt:trip:1:2"
    # Part 2 starts at Zákupy, the call it shares with part 1.
    assert run["calls"][run["start"]]["call"]["location_id"] == "czptt:location:CZ54002"
    first = _get(client, "/trips/czptt:trip:1:1/2026-10-07", include="run")["run"]
    assert (first["calls"], first["start"]) == (run["calls"], 0)


def test_a_run_going_on_as_another_line_says_so_at_the_stop_its_parts_meet(
    client: TestClient, connection: psycopg.Connection
) -> None:
    # Part 2 on a line of its own: the run goes on as it from Zákupy, the call the parts share.
    connection.execute(
        "CREATE TEMP TABLE other AS SELECT * FROM static.route WHERE route_id ="
        " (SELECT route_id FROM static.trip WHERE trip_id = 'czptt:trip:1:2');"
        "UPDATE other SET route_id = 'czptt:route:other';"
        "INSERT INTO static.route SELECT * FROM other;"
        "UPDATE static.trip SET route_id = 'czptt:route:other' WHERE trip_id = 'czptt:trip:1:2'"
    )
    run = _get(client, "/trips/czptt:trip:1:1/2026-10-07", include="run")["run"]
    assert [
        (c["call"]["location_id"], c["continues_as"]["route_id"])
        for c in run["calls"]
        if c["continues_as"]
    ] == [("czptt:location:CZ54002", "czptt:route:other")]


def test_a_trip_going_on_as_either_of_two_trips_shows_alone(
    client: TestClient, connection: psycopg.Connection
) -> None:
    # Trip 1 also links to trip 3, a copy of trip 2 running the same day: which one the vehicle
    # goes on as is unknown, so neither (docs/TRIP_LINKS.md).
    connection.execute(
        "CREATE TEMP TABLE twin AS SELECT * FROM static.trip WHERE trip_id = 'jdf:trip:2';"
        "UPDATE twin SET trip_id = 'jdf:trip:3';"
        "INSERT INTO static.trip SELECT * FROM twin;"
        "INSERT INTO static.trip_link (load_id, from_trip_id, to_trip_id, kind, source, rank)"
        " SELECT load_id, 'jdf:trip:1', 'jdf:trip:3', 'in_seat', 'transfer', 0 FROM twin"
    )
    run = _get(client, "/trips/jdf:trip:1/2026-10-06", include="run")["run"]
    assert {c["trip_id"] for c in run["calls"]} == {"jdf:trip:1"}


def test_a_road_trip_shows_the_trips_an_in_seat_transfer_links_it_to(client: TestClient) -> None:
    # Trip 1 runs on as trip 2: either shows both, in order, on one line (no line change).
    for opened in ("jdf:trip:1", "jdf:trip:2"):
        run = _get(client, f"/trips/{opened}/2026-10-06", include="run")["run"]
        assert [(c["trip_id"], c["call"]["sequence"]) for c in run["calls"]] == [
            ("jdf:trip:1", 1),
            ("jdf:trip:1", 2),
            ("jdf:trip:2", 1),
            ("jdf:trip:2", 2),
        ]
        assert all(c["continues_as"] is None for c in run["calls"])
        assert run["start"] == (0 if opened == "jdf:trip:1" else 2)


def test_a_trip_with_calls_realtime_features_and_journey_key(client: TestClient) -> None:
    trip = _get(client, "/trips/jdf:trip:1/2026-10-06", include="shape")
    assert trip["journey"] == {"namespace": "cis:line_trip", "key": "000001:1"}
    assert [(c["sequence"], c["estimated_departure"], c["status"]) for c in trip["calls"]] == [
        (1, "2026-10-06T06:10:00+02:00", "predicted"),
        (2, "2026-10-06T06:25:00+02:00", "predicted"),
    ]
    assert trip["calls"][0]["scheduled_departure"] == "2026-10-06T06:00:00+02:00"
    assert (trip["realtime"]["delay_min"], trip["realtime"]["punctuality"]) == (10, "very_late")
    # Each call at the time a rider meets it: departures, at the last call the arrival.
    assert [(c["delay_min"], c["punctuality"]) for c in trip["calls"]] == [
        (10, "very_late"),
        (10, "very_late"),
    ]
    notes = trip["notes"]
    assert [n["key"] for n in notes["operates"]] == ["jdf:X"]
    # In print order, each with how it shows; the longer texts apart.
    assert [(n["key"], n["tier"]) for n in notes["marked"]] == [
        ("jdf:@", "plain"),
        ("jdf:O", "plain"),
    ]
    assert notes["long"] == ["jede přes Sloup"]
    assert trip["run_parts"] == [{"trip_id": "jdf:trip:1", "run_part": None}]
    assert trip["shape"]["type"] == "LineString"
    assert _get(client, "/trips/jdf:trip:1/2026-10-07", 404)["status"] == 404


def test_a_rail_part_shows_its_slice_of_the_run(client: TestClient) -> None:
    trip = _get(client, "/trips/czptt:trip:1:2/2026-10-07")
    assert trip["journey"] == {"namespace": "czptt:train_number", "key": "6600"}
    assert [(c["sequence"], c["estimated_arrival"]) for c in trip["calls"]] == [
        (3, "2026-10-07T06:19:00+02:00"),
        (4, "2026-10-07T06:33:00+02:00"),
    ]
    assert [p["trip_id"] for p in trip["run_parts"]] == ["czptt:trip:1:1", "czptt:trip:1:2"]
    first = _get(client, "/trips/czptt:trip:1:1/2026-10-07")
    # The railway point is not a public call.
    assert [(c["sequence"], c["status"]) for c in first["calls"]] == [
        (1, "actual"),
        (3, "predicted"),
    ]


def test_source_keys_redirect_to_the_trip(client: TestClient) -> None:
    for namespace, key, day, target in (
        ("pid:gtfs_trip_id", "P1", "2026-10-06", "/api/v1/trips/jdf:trip:1/2026-10-06"),
        ("cis:line_trip", "000001:1", "2026-10-06", "/api/v1/trips/jdf:trip:1/2026-10-06"),
        ("czptt:train_number", "6600", "2026-10-07", "/api/v1/trips/czptt:trip:1:1/2026-10-07"),
    ):
        response = client.get(f"/api/v1/trips/by-key/{namespace}/{key}/{day}")
        assert (response.status_code, response.headers["location"]) == (308, target)
    _get(client, "/trips/by-key/cis:line_trip/000001:1/2026-10-07", 404)


def test_a_trip_id_of_an_older_timetable_is_gone_with_its_key(client: TestClient) -> None:
    gone = _get(client, "/trips/jdf:trip:old/2026-10-06", 410)
    assert gone["journey"] == {"namespace": "cis:line_trip", "key": "000001:1"}
    assert gone["by_key"] == "/api/v1/trips/by-key/cis:line_trip/000001:1/2026-10-06"
    assert client.get(gone["by_key"]).headers["location"] == "/api/v1/trips/jdf:trip:1/2026-10-06"
    _get(client, "/trips/jdf:trip:never/2026-10-06", 404)


def _match(client: TestClient, trip_id: str, status: int = 200, **stops: Any) -> Any:
    response = client.post("/api/v1/trips/match", json={"trip_id": trip_id, **stops})
    assert response.status_code == status, response.text
    return response.json()


def test_a_motis_trip_is_answered_whole_with_its_stops_placed(client: TestClient) -> None:
    # motis.obehy.cz: our own IDs; boards at a post of stop 1, alights at stop 2.
    response = client.post(
        "/api/v1/trips/match",
        json={
            "trip_id": "20261006_06:00_jdf_jdf:trip:1",
            "from_stop_id": "jdf_jdf:stop:1:post:1",
            "to_stop_id": "jdf_jdf:stop:2",
        },
    )
    assert response.headers["cache-control"] == "no-store"
    ours = response.json()
    asked = _get(client, "/trips/jdf:trip:1/2026-10-06")
    assert ours["trip"] | {"generated_at": None} == asked | {"generated_at": None}
    assert (ours["board_sequence"], ours["alight_sequence"]) == (1, 2)
    assert (ours["stop_sequences"], ours["reason"]) == ([], None)
    # Transitous: PID's own trip and stop IDs, resolved by key; no alighting stop. Its stops each
    # told which call they are, by key: an unknown one is none.
    pid = _match(
        client,
        "20261006_06:00_cz-PID_P1",
        from_stop_id="cz-PID_U1Z1",
        stop_ids=["cz-PID_U1Z1", "cz-PID_U9Z9"],
    )
    assert pid["trip"]["trip_id"] == "jdf:trip:1" and pid["stop_sequences"] == [1, None]
    assert (pid["board_sequence"], pid["alight_sequence"]) == (None, None)
    # An older timetable version's trip ID: found through its journey key.
    old = _match(client, "20261006_06:00_cz-JDF-merged_jdf:trip:old")["trip"]
    assert (old["trip_id"], old["service_date"]) == ("jdf:trip:1", "2026-10-06")


@pytest.mark.parametrize(
    ("trip_id", "reason"),
    [
        ("20261007_06:00_jdf_jdf:trip:1", "not_running"),
        ("20261006_06:00_jdf_jdf:trip:never", "not_found"),
        ("20261006_09:14_de-DELFI_3461130415", "unknown_dataset"),
        ("jdf:trip:1", "malformed"),
    ],
)
def test_a_motis_trip_without_ours_says_why(client: TestClient, trip_id: str, reason: str) -> None:
    answer = _match(client, trip_id, stop_ids=["jdf_jdf:stop:1"])
    assert (answer["trip"], answer["reason"], answer["stop_sequences"]) == (None, reason, [])


def test_an_overlaid_feeds_stops_are_found_by_key(client: TestClient) -> None:
    # PID's stop U1Z1 is stop 1; a post of stop 2 names its stop place.
    trip = "20261006_06:00_cz-PID_P1"
    ride = _match(
        client,
        trip,
        from_stop_id="cz-PID_U1Z1",
        to_stop_id="cz-JDF-merged_jdf:stop:2:post:1",
    )
    assert (ride["board_sequence"], ride["alight_sequence"]) == (1, 2)
    # Alighting before boarding is no ride.
    back = _match(client, trip, from_stop_id="cz-JDF-merged_jdf:stop:2", to_stop_id="cz-PID_U1Z1")
    assert (back["board_sequence"], back["alight_sequence"]) == (None, None)


def test_a_trips_live_part_is_the_trips_own(client: TestClient) -> None:
    bus = _get(client, "/trips/jdf:trip:1/2026-10-06/live")
    whole = _get(client, "/trips/jdf:trip:1/2026-10-06")
    assert bus["realtime"]["delay_min"] == 10
    assert [bus[k] for k in ("realtime", "vehicles", "alerts")] == [
        whole[k] for k in ("realtime", "vehicles", "alerts")
    ]
    assert bus["platforms"] == []
    # Only the calls a station board shows a platform for.
    (shown,) = _get(client, "/trips/czptt:trip:1:2/2026-10-07/live")["platforms"]
    assert (shown["live_platform"], shown["live_sector"]) == ("2/3", "J")
    _get(client, "/trips/jdf:trip:old/2026-10-06/live", 410)
    _get(client, "/trips/jdf:trip:1/2026-10-07/live", 404)


def test_vehicles_fresh_in_the_viewport_of_this_release(client: TestClient) -> None:
    box = "14.5,50.5,14.75,50.75"
    (bus,) = _get(client, "/vehicles", bbox=box)["vehicles"]
    assert (bus["vehicle_id"], bus["trip_id"], bus["delay_min"]) == ("duk:1001", "jdf:trip:1", 10)
    assert bus["punctuality"] == "very_late"
    assert bus["line"]["short_name"] == "1" and bus["headsign"] == "Nový Bor"
    # Only what a map draws: the rest is the vehicle's own answer.
    assert (bus["traits"], bus["line"]["long_name"]) == (None, None)
    assert _get(client, "/vehicles/duk:1001")["vehicle"]["traits"]["operator"] is not None
    shown = _get(client, "/vehicles", bbox=box, include="unmatched")["vehicles"]
    assert [(v["vehicle_id"], v["state"], v["line"]) for v in shown][1:] == [
        ("duk:1003", "unmatched", None)
    ]
    _get(client, "/vehicles", 422, bbox=box, include="parked")
    assert _get(client, "/vehicles/duk:1001")["vehicle"]["state"] == "running"
    old = _get(client, "/vehicles/duk:1002")  # older than the maximum age: no current state
    assert (old["vehicle"], [r["source"] for r in old["reports"]]) == (None, ["duk"])


def test_no_active_release_is_a_503(database_url: str) -> None:
    with TestClient(create_app(database_url)) as test_client:
        response = test_client.get("/api/v1/status")
    assert response.status_code == 503


def test_serve_workers_build_the_app_from_the_handed_url(
    database_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from obehy.api.commands import SERVE_URL, serve_app

    monkeypatch.setenv(SERVE_URL, database_url)
    with TestClient(serve_app()) as test_client:
        # Migrated, nothing active yet.
        assert test_client.get("/api/v1/status").status_code == 503


def test_the_openapi_document_names_every_endpoint(database_url: str) -> None:
    with TestClient(create_app(database_url)) as test_client:
        paths = set(test_client.get("/api/v1/openapi.json").json()["paths"])
    assert paths == {
        "/api/v1/status",
        "/api/v1/stops",
        "/api/v1/stop-places/{location_id}",
        "/api/v1/stop-places/{location_id}/departures",
        "/api/v1/stop-places/{location_id}/arrivals",
        "/api/v1/departures",
        "/api/v1/arrivals",
        "/api/v1/trips/by-key/{namespace}/{key}/{service_date}",
        "/api/v1/trips/{trip_id}/{service_date}",
        "/api/v1/trips/{trip_id}/{service_date}/composition",
        "/api/v1/trips/{trip_id}/{service_date}/circulation",
        "/api/v1/trips/{trip_id}/history",
        "/api/v1/trips/match",
        "/api/v1/trips/{trip_id}/{service_date}/live",
        "/api/v1/app/notice",
        "/api/v1/lines",
        "/api/v1/lines/{route_id}",
        "/api/v1/lines/{route_id}/timetable",
        "/api/v1/lines/{route_id}/trips",
        "/api/v1/vehicles",
        "/api/v1/vehicles/{vehicle_id}",
        "/api/v1/vehicles/{vehicle_id}/days",
        "/api/v1/circulations",
        "/api/v1/circulations/scopes",
        "/api/v1/alerts",
        "/api/v1/alerts/{alert_id}",
        "/api/v1/debug/release",
        "/api/v1/debug/station-pairing",
        "/api/v1/debug/realtime/sources",
        "/api/v1/debug/realtime/unmatched",
        "/api/v1/debug/realtime/instances/{feed}/{namespace}/{key}/{service_date}",
        "/api/v1/debug/vehicles/pairings",
        "/api/v1/debug/vehicles/registry",
        "/api/v1/debug/vehicles/{vehicle_id}",
        "/api/v1/debug/alerts",
        "/api/v1/debug/lookups",
        "/api/v1/debug/static/trips/{trip_id}",
    }


def test_a_call_stands_at_its_post_when_its_position_is_known(client: TestClient) -> None:
    # Trip 1 boards at a post placed by a guess along the route: the stop place's position.
    first = _get(client, "/trips/jdf:trip:1/2026-10-06")["calls"][0]
    assert (first["latitude"], first["longitude"]) == (50.68, 14.54)
    # Trip 2 starts at a post the post estimator chose, not the stop place's centre, and ends
    # at a surveyed post of a stop place without a position: the posts'.
    calls = _get(client, "/trips/jdf:trip:2/2026-10-06")["calls"]
    assert [(c["latitude"], c["longitude"]) for c in calls] == [(50.682, 14.542), (50.76, 14.6)]


def test_fixed_codes_are_readable(client: TestClient) -> None:
    trip = _get(client, "/trips/jdf:trip:1/2026-10-06")
    amenities = trip["amenities"]
    assert (amenities["wheelchair"], amenities["bicycles"]) == ("accessible", "allowed")
    assert amenities["integrated_transport"] == [
        {"code": "30001", "name": "MHD Praha", "abbreviation": "PID"}
    ]
    assert [o["cs"] for o in amenities["operates"]] == ["jede v pracovních dnech"]
    assert all(f["source_code"] is None or f["official"] for f in trip["features"])
    on_order = next(f for f in trip["features"] if "on_request" in f["kinds"])
    assert (on_order["label"]["cs"], on_order["from_sequence"]) == (
        "spoj zastávku obsluhuje jen na objednání",
        2,
    )
    # The origin takes no drop-off, as every origin: no flag. The second call is on order (T).
    first, second = trip["calls"]
    assert (first["boarding"], first["alighting"], first["flags"]) == (
        "regular",
        "none",
        [],
    )
    assert second["flags"] == ["on_request"]
    place = _get(client, "/stop-places/jdf:stop:1")
    assert place["wheelchair_boarding"] is True
    assert sorted(k for f in place["facilities"] for k in f["kinds"]) == [
        "toilet",
        "wheelchair_accessible",
    ]
    raw = _get(client, "/debug/static/trips/jdf:trip:1")["assignments"]
    assert {"X", "@", "O", "T"} <= {a["source_code"] for a in raw}


def test_stops_near_a_point_nearest_first(client: TestClient) -> None:
    near = _get(client, "/stops", near="50.68,14.54", radius=500)["stops"]
    assert [s["location_id"] for s in near] == ["jdf:stop:1", "czptt:location:CZ54000"]
    assert near[0]["distance_m"] == 0 and 300 < near[1]["distance_m"] < 500
    assert _get(client, "/stops", near="50.68,14.54", radius=100)["stops"][1:] == []
    # Both: the name, with how far each is.
    (found,) = _get(client, "/stops", near="50.68,14.54", q="aut")["stops"]
    assert (found["location_id"], found["distance_m"]) == ("jdf:stop:1", 0)
    _get(client, "/stops", 422, near="50.68,14.54", bbox="14.5,50.6,14.6,50.7")


def test_arrivals_never_at_the_first_call(client: TestClient) -> None:
    board = _get(client, "/stop-places/jdf:stop:2/arrivals", start="2026-10-06T06:00:00+02:00")
    assert _times(board["arrivals"]) == [
        ("jdf:trip:1", "2026-10-06T06:15:00+02:00", "2026-10-06T06:25:00+02:00", "predicted")
    ]
    assert [(d["origin"], d["via"]) for d in board["arrivals"]] == [("Česká Lípa,,aut.nádr.", [])]
    first = _get(client, "/stop-places/jdf:stop:1/arrivals", start="2026-10-06T05:50:00+02:00")
    assert first["arrivals"] == []


def test_a_board_says_where_a_train_comes_from_and_goes_by(client: TestClient) -> None:
    # Mimoň is on the run's second part: it comes from the first part's start, by Zákupy (where
    # the parts meet) and not by the railway point between.
    mimon = _get(
        client,
        "/stop-places/czptt:location:CZ54003/arrivals",
        start="2026-10-07T06:10:00+02:00",
    )["arrivals"]
    assert [(d["origin"], d["via"]) for d in mimon] == [("Česká Lípa hl.n.", ["Zákupy"])]
    lipa = _get(
        client,
        "/stop-places/czptt:location:CZ54000/departures",
        start="2026-10-07T06:00:00+02:00",
    )["departures"]
    assert [(d["origin"], d["via"]) for d in lipa] == [(None, [])]


def test_the_busiest_stops_rank_first_and_are_what_a_trip_goes_by(
    connection: psycopg.Connection, database_url: str, tmp_path: Path
) -> None:
    # Of five stops between, the three named are the other towns, by their name alone, then
    # the busiest left in the board's own town, named without it, in the order of the way.
    rows = jdf_rows()
    template = next(s for s in rows["location"] if s["location_id"] == "jdf:stop:2")
    call = rows["trip_call"][0] | {
        "boarding_point_id": None,
        "route_stop_id": None,
        "dropoff_type": 0,
    }
    names = (
        "Lípa,Start",
        "Lípa,Pole",
        "Lípa,Náměstí",
        "Bor,Pole",
        "Bor,Náměstí",
        "Cvikov,Škola",
        "Žitava,Konec",
    )
    rows["location"] += [
        template | {"location_id": f"s{n}", "name": name, "municipality_name": name.split(",")[0]}
        for n, name in enumerate(names)
    ]
    for trip, stops in (("long", range(7)), ("busy", (2, 4))):
        rows["trip"].append(rows["trip"][0] | {"trip_id": trip})
        for n, stop in enumerate(stops):
            at = 7 * 3600 + 60 * n
            rows["trip_call"].append(
                call
                | {"trip_id": trip, "sequence": n + 1, "location_id": f"s{stop}"}
                | {"scheduled_arrival": at, "scheduled_departure": at}
            )
    load_release(
        connection, write_release(tmp_path, "run-via", jdf=rows), CONTRACT, report=lambda _: None
    )
    activation.activate(connection, CONTRACT, "run-via")
    with TestClient(create_app(database_url)) as client:
        start = "2026-10-05T06:50:00+02:00"
        (out,) = _get(client, "/stop-places/s0/departures", start=start)["departures"]
        (back,) = _get(client, "/stop-places/s6/arrivals", start=start)["arrivals"]
        found = [s["name"] for s in _get(client, "/stops", q="namesti")["stops"]]
        whole = [s["name"] for s in _get(client, "/stops", q="pole lipa")["stops"]]  # in any order
    assert out["via"] == ["Náměstí", "Bor", "Cvikov"]
    assert back["origin"] == "Lípa,Start"
    # Lípa is where the trip comes from: its stop named without it.
    assert back["via"] == ["Náměstí", "Bor", "Cvikov"]
    assert found == ["Bor,Náměstí", "Lípa,Náměstí"]
    assert whole == ["Lípa,Pole"]


def test_a_board_of_several_stops_pages_with_a_cursor(client: TestClient) -> None:
    stops = "czptt:location:CZ54000,czptt:location:CZ54002"
    start = "2026-10-07T06:00:00+02:00"
    page = _get(client, "/departures", stops=stops, start=start, limit=1)
    assert [s["location_id"] for s in page["stops"]] == stops.split(",")
    rows = page["departures"]
    while page["next"] is not None:
        page = _get(client, "/departures", stops=stops, start=start, limit=1, cursor=page["next"])
        rows += page["departures"]
    assert [(d["trip_id"], d["location_id"]) for d in rows] == [
        ("czptt:trip:1:1", "czptt:location:CZ54000"),
        ("czptt:trip:1:2", "czptt:location:CZ54002"),
    ]
    _get(client, "/departures", 422, stops=stops, cursor="bm90IGEgY3Vyc29y")


def test_a_trip_calling_twice_at_a_stop_place_has_a_row_for_each_call(
    connection: psycopg.Connection, database_url: str, tmp_path: Path
) -> None:
    # The trip leaves from post 1, then again from the stop place's other post in the same
    # minute (as PID trips loop through a station's tram and bus stops).
    rows = jdf_rows()
    first, last = rows["trip_call"]
    again = dict(first, sequence=2, boarding_point_id=None, route_stop_id=None)
    rows["trip_call"] = [first, again, dict(last, sequence=3)]
    load_release(
        connection, write_release(tmp_path, "run-loop", jdf=rows), CONTRACT, report=lambda _: None
    )
    activation.activate(connection, CONTRACT, "run-loop")
    with TestClient(create_app(database_url)) as client:
        board = "/stop-places/jdf:stop:1/departures"
        start = "2026-10-05T05:50:00+02:00"
        page = _get(client, board, start=start, limit=1)
        rows_seen = page["departures"]
        while page["next"] is not None:
            page = _get(client, board, start=start, limit=1, cursor=page["next"])
            rows_seen += page["departures"]
        whole = _get(client, board, start=start)["departures"]
    calls = [(d["trip_id"], d["sequence"], d["platform"]) for d in whole]
    assert calls == [("jdf:trip:1", 1, "1"), ("jdf:trip:1", 2, None)]
    # A page ending on the first call goes on with the second, though both share every time.
    assert [(d["trip_id"], d["sequence"], d["platform"]) for d in rows_seen] == calls


def test_the_vehicle_on_a_board_row_and_a_trip(client: TestClient) -> None:
    board = "/stop-places/jdf:stop:1/departures"
    (row,) = _get(client, board, start="2026-10-06T06:05:00+02:00")["departures"]
    assert row["vehicle"]["vehicle_id"] == "duk:1001"
    trip = _get(client, "/trips/jdf:trip:1/2026-10-06")
    assert [v["vehicle_id"] for v in trip["vehicles"]] == ["duk:1001"]
    assert trip["vehicles"][0]["followed_as"] == {"source": "duk", "source_vehicle_id": "1001"}
    assert _get(client, "/trips/jdf:trip:1/2026-10-05")["vehicles"] == []


def test_a_line_overview_timetable_and_live_trips(client: TestClient) -> None:
    (found,) = _get(client, "/lines", q="1")["lines"]
    assert found["line"]["route_id"] == "jdf:route:000001"
    detail = _get(client, "/lines/jdf:route:000001", date="2026-10-05", include="shape")
    assert (detail["runs_from"], detail["runs_until"]) == ("2026-10-05", "2026-10-10")
    assert detail["integrated_transport"] == [
        {"code": "30001", "name": "MHD Praha", "abbreviation": "PID"}
    ]
    assert [f["kinds"] for f in detail["features"]] == [["integrated_transport"]]
    assert detail["day"] == {
        "trips": 2,
        "first_departure": "2026-10-05T06:00:00+02:00",
        "last_departure": "2026-10-06T00:30:00+02:00",  # 24:30
    }
    (pattern,) = detail["patterns"]
    assert pattern["trips"] == 2 and pattern["shape"]["type"] == "LineString"
    assert (pattern["first_departure"], pattern["last_departure"]) == (
        "2026-10-05T06:00:00+02:00",
        "2026-10-06T00:30:00+02:00",
    )
    assert [s["location_id"] for s in pattern["stops"]] == ["jdf:stop:1", "jdf:stop:2"]
    timetable = _get(client, "/lines/jdf:route:000001/timetable", date="2026-10-05")
    assert [f["kinds"] for f in timetable["features"]] == [["integrated_transport"]]
    (direction,) = timetable["directions"]
    assert [s["location_id"] for s in direction["stops"]] == ["jdf:stop:1", "jdf:stop:2"]
    assert [f["kinds"] for f in direction["stops"][0]["features"]] == [
        ["toilet"],
        ["wheelchair_accessible"],
    ]
    first, last = direction["trips"]
    assert (first["trip_id"], last["trip_id"]) == ("jdf:trip:1", "jdf:trip:2")
    assert timetable["calendars"] == {first["service_id"]: ["2026-10-05"]}
    # Trip 1's codes: X (working days), @, O, and T on request at Nový Bor.
    assert [o["cs"] for o in first["operates"]] == ["jede v pracovních dnech"]
    assert (first["wheelchair"], first["bicycles"]) == ("accessible", "allowed")
    assert [(c["departure_s"], c["departure"], c["flags"]) for c in first["cells"]] == [
        (21600, "2026-10-05T06:00:00+02:00", []),
        (22500, "2026-10-05T06:15:00+02:00", ["on_request"]),
    ]
    assert [(c["departure_s"], c["departure"]) for c in last["cells"]] == [
        (88200, "2026-10-06T00:30:00+02:00"),
        (89100, "2026-10-06T00:45:00+02:00"),
    ]
    # With no date, every date from today on: times of day only.
    undated = _get(client, "/lines/jdf:route:000001/timetable")
    assert undated["service_date"] is None
    assert all(
        c is None or c["departure"] is None
        for d in undated["directions"]
        for t in d["trips"]
        for c in t["cells"]
    )
    trips = _get(client, "/lines/jdf:route:000001/trips", date="2026-10-06")["trips"]
    assert [
        (t["trip_id"], t["lifecycle"], t["delay_min"], [v["vehicle_id"] for v in t["vehicles"]])
        for t in trips
    ] == [
        ("jdf:trip:1", "running", 10, ["duk:1001"]),
        ("jdf:trip:2", "cancelled", None, []),
    ]
    _get(client, "/lines/jdf:route:nope", 404)
    _get(client, "/lines/jdf:route:nope/timetable", 404)


def test_connections_and_journey_links_of_a_trip(client: TestClient) -> None:
    (connection,) = _get(client, "/trips/jdf:trip:1/2026-10-06")["connections"]
    assert (connection["direction"], connection["at_sequence"], connection["trip"]) == (
        "waits_for",
        1,
        None,
    )
    links = _get(client, "/trips/czptt:trip:1:1/2026-10-07")["links"]
    assert [(k["kind"], k["journey"]["key"], k["trip"]) for k in links] == [
        ("continued_from", "6599", None),
        ("continues_as", "6601", None),
    ]


def test_a_trips_history_with_how_late_it_was_per_stop(client: TestClient) -> None:
    span: dict[str, Any] = {"since": "2026-10-01", "until": "2026-10-07"}
    history = _get(client, "/trips/jdf:trip:1/history", **span)
    assert history["journey"] == {"namespace": "cis:line_trip", "key": "000001:1"}
    (day,) = history["days"]
    # Run under the trip ID of an earlier timetable version: the same journey.
    assert (day["service_date"], day["trip_id"]) == ("2026-10-06", "jdf:trip:old")
    assert day["cancelled"] is False  # cancelled, then seen running
    # MPVnet's report was the bus by its plate: one vehicle, two reports.
    assert [
        (v["vehicle_id"], v["source"], v["source_vehicle_id"], v["fleet_number"], v["physical"])
        for v in day["worked_by"]
    ] == [
        ("duk:1001", "duk", "1001", "1001", True),
        ("duk:1001", "mpvnet", "4U1 2345", "1001", True),
    ]
    # Departure delays, at the terminus the arrival's.
    assert [
        (s["location_id"], s["runs"], s["on_time_share"], s["median_delay_s"], s["p90_delay_s"])
        for s in history["stops"]
    ] == [("jdf:stop:1", 1, 1.0, 120, 120), ("jdf:stop:2", 1, 1.0, 60, 60)]
    assert history["cancelled"] == 0
    # The whole journey by default: from its departure to its arrival, which was inferred, not
    # seen. Each stop's only when asked for.
    left = {"delay_s": 120, "delay_min": 2, "punctuality": "on_time", "estimated": False}
    arrived = {"delay_s": 60, "delay_min": 1, "punctuality": "on_time", "estimated": True}
    assert day["segment"] == {"start": left, "end": arrived, "worst": left, "calls": None}
    _get(client, "/trips/jdf:trip:1/history", 422, include="call", **span)
    (whole,) = _get(client, "/trips/jdf:trip:1/history", include="calls", **span)["days"]
    assert whole["segment"]["calls"] == [
        {"location_id": "jdf:stop:1", "name": "Česká Lípa,,aut.nádr.", "delay": left},
        {"location_id": "jdf:stop:2", "name": "Nový Bor,,nám.", "delay": arrived},
    ]
    assert history["segment"] == {
        "start_location_id": "jdf:stop:1",
        "end_location_id": "jdf:stop:2",
        "runs": 1,
        "on_time_share": 1.0,
        "median_delay_s": 60,
        "median_delay_min": 1,
        "p90_delay_s": 60,
    }
    # A start that is none of its stops falls back to the first.
    fallback = _get(client, "/trips/jdf:trip:1/history", start="jdf:stop:nope", **span)
    assert fallback["segment"] == history["segment"]
    old = _get(client, "/trips/jdf:trip:old/history", **span)
    assert old["journey"] == history["journey"] and old["days"] == history["days"]
    _get(client, "/trips/jdf:trip:nope/history", 404, **span)
    _get(client, "/trips/jdf:trip:1/history", 422, since="2026-01-01")
    _get(client, "/journeys/cis:line_trip/000001:1/history", 404)
    _get(client, "/lines/jdf:route:000001/punctuality", 404)


def test_a_trips_circulation_and_a_vehicles_days(client: TestClient) -> None:
    circulation = _get(client, "/trips/jdf:trip:1/2026-10-06/circulation")
    assert circulation["planned"] is None
    # DÚK's and MPVnet's reports of the bus (its plate) are one vehicle's day, under the report
    # that saw it first.
    (bus,) = circulation["observed"]
    assert (bus["vehicle_id"], bus["source"], bus["source_vehicle_id"]) == (
        "duk:1001",
        "duk",
        "1001",
    )
    assert bus["position"] == 0
    # What the registry knows of it.
    assert (bus["fleet_number"], bus["manufacturer"], bus["model"]) == (
        "1001",
        "Iveco",
        "Crossway LE LINE 13M",
    )
    assert [
        (j["journey"]["key"], j["trip_id"], j["origin"], j["destination"], j["layover_s"])
        for j in bus["journeys"]
    ] == [
        ("000001:1", "jdf:trip:old", "Česká Lípa,,aut.nádr.", "Nový Bor,,nám.", None),
        ("000009:9", None, None, None, 840),
    ]
    assert bus["journeys"][0]["departure"] == "2026-10-06T06:00:00+02:00"
    # Its trip is of an earlier release; the line it ran as is kept, shown as the release has it.
    assert bus["journeys"][0]["line"]["route_id"] == "jdf:route:000001"
    assert bus["journeys"][1]["line"] is None
    days = _get(client, "/vehicles/duk:1001/days", since="2026-10-01", until="2026-10-07")
    (day,) = days["days"]
    (chain,) = day["chains"]
    assert day["service_date"] == "2026-10-06"
    assert chain["journeys"] == bus["journeys"]
    nothing = _get(client, "/vehicles/duk:1002/days", since="2026-10-01", until="2026-10-07")
    assert nothing["days"] == []
    assert _get(client, "/trips/jdf:trip:1/2026-10-05/circulation")["observed"] == []
    _get(client, "/trips/jdf:trip:1/2026-10-12/circulation", 404)


def test_a_sources_oběhy_scoped_by_company_and_mode_or_by_route(client: TestClient) -> None:
    day: dict[str, Any] = {"date": "2026-10-06"}
    scopes = _get(client, "/circulations/scopes", source="duk", **day)
    # PID's metro run names no physical vehicle: PID is not offered.
    assert [(s["source"], s["vehicles"]) for s in scopes["sources"]] == [
        ("duk", 1),
        ("mpvnet", 1),
    ]
    # Without a source asked: the one that saw the most vehicles.
    default = _get(client, "/circulations/scopes", **day)
    assert (default["source"], default["agencies"]) == ("duk", scopes["agencies"])
    # The lines it worked that day, and only those: the release's other routes are not there.
    assert [(r["line"]["route_id"], r["agency"], r["vehicles"]) for r in scopes["routes"]] == [
        ("jdf:route:000001", "Dopravce", 1)
    ]
    assert scopes["agencies"] == [
        {
            "agency_ids": ["jdf:agency:1"],
            "name": "Dopravce",
            "vehicles": 1,
            "modes": [{"mode": "bus", "vehicles": 1}],
        }
    ]
    by_agency = _get(client, "/circulations", source="duk", agency_id="jdf:agency:1", **day)
    (row,) = by_agency["rows"]
    (bus,) = row["chains"]
    # The whole day, the journey outside the release (no company) included but not matched.
    assert (bus["vehicle_id"], len(bus["journeys"]), bus["matched"]) == ("duk:1001", 2, [0])
    assert row["display_name"] == "1001"
    by_route = _get(client, "/circulations", source="duk", route_id="jdf:route:000001", **day)
    assert by_route["rows"] == by_agency["rows"]
    plates = _get(client, "/circulations", source="mpvnet", route_id="jdf:route:000001", **day)
    assert [c["source_vehicle_id"] for r in plates["rows"] for c in r["chains"]] == ["4U1 2345"]
    one = _get(client, "/circulations", source="duk", source_vehicle_id="1001", **day)
    assert (one["source_vehicle_id"], one["rows"]) == ("1001", by_agency["rows"])
    metro = _get(client, "/circulations", source="pid", agency_id="jdf:agency:1", **day)
    assert metro["rows"] == []
    assert _get(client, "/circulations/scopes", source="pid", **day)["agencies"] == []
    trams = _get(
        client, "/circulations", source="duk", agency_id="jdf:agency:1", mode="tram", **day
    )
    assert trams["rows"] == []
    elsewhen = _get(client, "/circulations/scopes", source="duk", date="2026-10-05")
    assert (elsewhen["agencies"], elsewhen["routes"]) == ([], [])
    _get(client, "/circulations", 422, source="duk", **day)
    _get(client, "/circulations", 422, source="duk", agency_id="x", route_id="y", **day)
    _get(client, "/circulations", 422, source="duk", route_id="y", mode="bus", **day)
    _get(client, "/circulations", 422, source="duk", route_id="y", source_vehicle_id="1", **day)


def test_debug_shows_a_journey_and_its_parts(client: TestClient) -> None:
    body = _get(client, "/debug/realtime/instances/jdf/pid:gtfs_trip_id/P1/2026-10-06")
    assert body["state"]["trip_id"] == "jdf:trip:1"
    assert [p["trip_id"] for p in body["parts"]] == ["jdf:trip:1"]
    assert [v["source"] for v in body["vehicles"]] == ["duk"]
    sources = _get(client, "/debug/realtime/sources")
    assert sources["channels"] == []
    assert [
        (c["source"], c["vehicles"], c["on_trips"], c["registered"], c["journeys"], c["leads"])
        for c in sources["current"]
    ] == [("duk", 2, 1, 1, 1, 1), ("mpvnet", 1, 1, 1, 0, 0), ("pid", 0, 0, 0, 1, 0)]
    assert _get(client, "/debug/realtime/unmatched")["groups"] == []
    release = _get(client, "/debug/release")["release"]
    assert release["run_id"] == "run-a"
    assert [p["package"] for p in release["packages"]] == ["czptt", "jdf"]
    assert [h["action"] for h in release["history"]] == ["activate"]


def test_debug_sources_sum_each_channels_minutes_and_drops(
    client: TestClient, connection: psycopg.Connection
) -> None:
    # MPVNET-Q12: a portal's format change shows as entities dropped for lack of a value.
    connection.execute(
        "INSERT INTO rt.source_health (source, channel, minute, polls, errors, rows, lag_ms,"
        " entities, dropped) VALUES"
        " ('mpvnet', 'idol', date_trunc('minute', now()) - interval '2 minutes', 4, 0, 50,"
        "  120, 170, '{\"kind\": 117}'),"
        " ('mpvnet', 'idol', date_trunc('minute', now()) - interval '1 minute', 4, 1, 52,"
        '  80, 172, \'{"kind": 118, "plate": 1}\'),'
        " ('mpvnet', 'odis', date_trunc('minute', now()) - interval '1 minute', 4, 0, 440,"
        "  90, 447, '{}')"
    )
    channels = _get(client, "/debug/realtime/sources")["channels"]
    assert [
        (c["channel"], c["polls"], c["errors"], c["rows"], c["max_lag_ms"], c["entities"])
        for c in channels
    ] == [("idol", 8, 1, 102, 120, 342), ("odis", 4, 0, 440, 90, 447)]
    assert [c["dropped"] for c in channels] == [{"kind": 235, "plate": 1}, {}]


def test_debug_shows_why_a_vehicle_is_what_it_is(client: TestClient) -> None:
    body = _get(client, "/debug/vehicles/duk:1001")
    assert sorted((r["source"], r["bound_by"]) for r in body["reports"]) == [
        ("duk", "source"),
        ("mpvnet", "identifier"),
    ]
    assert sorted(
        (k["dataset"], k["source"] or k["scheme"], k["source_vehicle_id"] or k["identifier"])
        for k in body["keys"]
    ) == [("duk-register", "duk", "1001"), ("vehicles", "licence_plate", "4U12345")]
    assert sorted((o["source"], o["attribute"]) for o in body["observed"]) == [
        ("duk", "air_conditioning"),
        ("duk", "low_floor"),
        ("mpvnet", "licence_plate"),
    ]
    assert body["profile"]["registered"] is True
    assert [p["source_b"] for p in body["pairings"]] == ["mpvnet"]
    (pairing,) = _get(client, "/debug/vehicles/pairings", confirmed="false")["pairings"]
    assert (pairing["vehicle_a"], pairing["vehicle_b"], pairing["bound_by_b"]) == (
        "duk:1001",
        "duk:1001",
        "identifier",
    )
    assert _get(client, "/debug/vehicles/pairings", confirmed="true")["pairings"] == []
    registry = _get(client, "/debug/vehicles/registry")
    assert [(d["dataset"], d["vehicles"], d["source_keys"]) for d in registry["datasets"]] == [
        ("vehicles", 1, 0),
        ("duk-register", 1, 1),
    ]
    assert registry["datasets"][0]["identifier_keys"] == {"licence_plate": 1}
    assert registry["profiles"]["registered"] == 1
    # The register says low floor, DÚK live says not; the register's operator is not ours.
    assert registry["conflicts"] == [
        {"vehicle_id": "duk:1001", "attributes": ["low_floor", "operator"]}
    ]
    _get(client, "/debug/vehicles/nope:1", 404)


def test_one_registered_vehicle_seen_by_two_sources(client: TestClient) -> None:
    (bus,) = _get(client, "/vehicles", bbox="14.5,50.5,14.75,50.75")["vehicles"]
    assert (bus["vehicle_id"], bus["source"]) == ("duk:1001", "duk")  # the freshest report
    detail = _get(client, "/vehicles/duk:1001")
    assert [(r["source"], r["bound_by"]) for r in detail["reports"]] == [
        ("duk", "source"),
        ("mpvnet", "identifier"),
    ]
    assert detail["registry"]["datasets"] == ["vehicles", "duk-register"]
    assert (detail["registry"]["manufacturer"], detail["registry"]["model"]) == (
        "Iveco",
        "Crossway LE LINE 13M",
    )
    found = {a["attribute"]: a for a in detail["attributes"]}
    # Instants stored in jsonb (UTC) are answered in Prague time like every other time.
    stated = [s["observed_at"] for a in found.values() for s in a["statements"]]
    assert stated and all(t is None or t.endswith(("+01:00", "+02:00")) for t in stated)
    # The register says low floor, DÚK live says no: the registry wins, the clash shows.
    assert (found["low_floor"]["value"], found["low_floor"]["conflict"]) == ("true", True)
    assert [s["origin"] for s in found["low_floor"]["statements"]] == ["curated", "live"]
    # Our own list beats the seed on the operator, and states the plate MPVnet reports.
    assert (found["operator"]["value"], found["operator"]["source"]) == ("Arriva", "vehicles")
    assert (found["licence_plate"]["value"], found["licence_plate"]["origin"]) == (
        "4U1 2345",
        "curated",
    )
    assert found["air_conditioning"]["value"] == "true"  # only live states it
    _get(client, "/vehicles/duk:9999", 404)
    _get(client, "/vehicles/nonsense", 404)


def test_boards_and_trips_name_the_vehicle_traits_and_realtime_sources(client: TestClient) -> None:
    (row,) = _get(client, "/stop-places/jdf:stop:1/departures", start="2026-10-06T06:05:00+02:00")[
        "departures"
    ]
    assert row["sources"] == ["duk", "pid"]
    assert (row["vehicle"]["vehicle_id"], row["vehicle"]["traits"]["low_floor"]) == (
        "duk:1001",
        True,
    )
    trip = _get(client, "/trips/jdf:trip:1/2026-10-06")
    sources = trip["realtime"]["sources"]
    assert [(s["source"], s["label"]["cs"], s["leads_position"]) for s in sources] == [
        ("duk", "DÚK (TMD)", True),
        ("pid", "PID", False),
    ]
    # Stored as the worker's UTC instants, answered in Prague time like every other time.
    assert (sources[0]["heard_at"], sources[0]["position_at"]) == (
        "2026-10-06T06:09:00+02:00",
        "2026-10-06T06:09:00+02:00",
    )
    assert [(v["vehicle_id"], v["sources"]) for v in trip["vehicles"]] == [
        ("duk:1001", ["duk", "mpvnet"])
    ]


def test_vehicles_found_by_line_headsign_or_number_nearest_first(client: TestClient) -> None:
    (bus,) = _get(client, "/vehicles", q="1")["vehicles"]  # line 1, exactly
    assert (bus["vehicle_id"], bus["distance_m"]) == ("duk:1001", None)
    # Every word somewhere, in any order, regardless of case and diacritics.
    assert [v["vehicle_id"] for v in _get(client, "/vehicles", q="bor NOVY")["vehicles"]] == [
        "duk:1001"
    ]
    near = _get(client, "/vehicles", q="nový bor", near="50.69,14.54")["vehicles"]
    assert 1000 < near[0]["distance_m"] < 1200  # 0.01° of latitude
    assert _get(client, "/vehicles", q="Liberec")["vehicles"] == []
    _get(client, "/vehicles", 422)
    _get(client, "/vehicles", 422, q="1", bbox="14.5,50.5,14.75,50.75")
    _get(client, "/vehicles", 422, q=",,")


def test_one_marker_per_journey_and_a_stable_trip_per_vehicle(
    client: TestClient, connection: psycopg.Connection
) -> None:
    connection.execute(
        "INSERT INTO rt.vehicle_state_current (feed, source, source_vehicle_id, status, last_seen,"
        " trip_id, service_date, latitude, longitude, bearing, release_id, vehicle_id,"
        " represents) VALUES"
        # The SŽ map's train on a run whose unit's GPS stands for it.
        " ('czptt', 'sz-mapa', 'TR/1154/KASO--100201', 'running', now(), 'czptt:trip:1:1',"
        "  '2026-10-07', 50.65, 14.55, NULL, 'run-a', 'sz-mapa:TR/1154/KASO--100201', false),"
        # One registered bus two sources bind differently: PID to its next trip, DÚK (fresher)
        # to the one after.
        " ('jdf', 'pid', '3:9', 'positioning', now() - interval '20 seconds', 'jdf:trip:1',"
        "  '2026-10-06', 50.66, 14.56, NULL, 'run-a', 'pid:3:9', true),"
        " ('jdf', 'duk', '9', 'layover', now(), 'jdf:trip:2', '2026-10-06',"
        "  50.661, 14.561, 45, 'run-a', 'pid:3:9', true)"
    )
    shown = {
        v["vehicle_id"]: v
        for v in _get(client, "/vehicles", bbox="14.5,50.5,14.75,50.75")["vehicles"]
    }
    assert "sz-mapa:TR/1154/KASO--100201" not in shown
    # Asked by its ID it answers, slashes and all (SŽ train IDs have them).
    train = _get(client, "/vehicles/sz-mapa:TR%2F1154%2FKASO--100201")
    assert train["vehicle"]["trip_id"] == "czptt:trip:1:1"
    bus = shown["pid:3:9"]
    # The trip of the best-ranked report, the position of the freshest.
    assert (bus["trip_id"], bus["state"], bus["source"]) == ("jdf:trip:1", "positioning", "pid")
    assert (bus["latitude"], bus["longitude"], bus["bearing"]) == (50.661, 14.561, 45)


def test_a_cancelled_trip_on_the_board_and_in_its_detail(client: TestClient) -> None:
    board = "/stop-places/jdf:stop:1/departures"
    (row,) = _get(client, board, start="2026-10-07T00:20:00+02:00")["departures"]
    assert (row["trip_id"], row["status"], row["estimated"], row["punctuality"]) == (
        "jdf:trip:2",
        "cancelled",
        None,
        "cancelled",
    )
    trip = _get(client, "/trips/jdf:trip:2/2026-10-06")
    assert trip["realtime"]["lifecycle"] == "cancelled"
    assert {c["status"] for c in trip["calls"]} == {"cancelled"}


def test_alerts_by_scope_and_on_boards_and_trips(client: TestClient) -> None:
    every = _get(client, "/alerts")["alerts"]
    # The infotext is severe: first.
    assert [a["alert_id"] for a in every] == ["pid:infotext-1", "pid:alert-1"]
    infotext, detour = every
    assert infotext["header"] == {"cs": "Zastávka přesunuta.", "en": "Stop moved."}
    assert infotext["details"] == {"display_type": "general"}
    assert infotext["source_label"]["cs"] == "PID"
    # Our IDs; the rail line no key names is left out, never guessed.
    assert detour["informs"] == [
        {
            "kind": "route",
            "id": "jdf:route:000001",
            "feed": "jdf",
            "service_date": None,
            "stop_place": None,
        }
    ]
    assert [a["alert_id"] for a in _get(client, "/alerts", line="jdf:route:000001")["alerts"]] == [
        "pid:alert-1"
    ]
    assert [a["alert_id"] for a in _get(client, "/alerts", stop="jdf:stop:1")["alerts"]] == [
        "pid:infotext-1"
    ]
    board = _get(client, "/stop-places/jdf:stop:1/departures", start="2026-10-06T06:05:00+02:00")
    assert [a["alert_id"] for a in board["alerts"]] == ["pid:infotext-1", "pid:alert-1"]
    (row,) = board["departures"]
    assert row["alert_ids"] == ["pid:infotext-1", "pid:alert-1"]
    # The trip calls at jdf:stop:1: its severe infotext comes along.
    trip = _get(client, "/trips/jdf:trip:1/2026-10-06")
    assert [a["alert_id"] for a in trip["alerts"]] == ["pid:infotext-1", "pid:alert-1"]
    _get(client, "/alerts/pid:nope", 404)
    # The rail line is left unresolved, and shown so.
    (debug,) = [a for a in _get(client, "/debug/alerts")["alerts"] if a["alert_id"] == "alert-1"]
    assert [(e["identifier"], e["targets"]) for e in debug["entities"]] == [
        ("L1", [{"feed": "jdf", "id": "jdf:route:000001"}]),
        ("L1001", []),
    ]


def test_a_trip_has_only_the_severe_alerts_of_its_stops(
    client: TestClient, connection: psycopg.Connection
) -> None:
    minor = replace(
        _INFOTEXT, alert_id="infotext-2", severity="INFO", header={"cs": "Lavička opravena."}
    )
    write_alerts(connection, [_INFOTEXT, minor])
    board = _get(client, "/stop-places/jdf:stop:1/departures", start="2026-10-06T06:05:00+02:00")
    assert [a["alert_id"] for a in board["alerts"]] == [
        "pid:infotext-1",
        "pid:infotext-2",
        "pid:alert-1",
    ]
    # The minor one stays on the stop's board; the line's alert is the trip's whatever its
    # severity.
    trip = _get(client, "/trips/jdf:trip:1/2026-10-06")
    assert [a["alert_id"] for a in trip["alerts"]] == ["pid:infotext-1", "pid:alert-1"]


def test_an_alert_can_name_our_own_stop(client: TestClient, connection: psycopg.Connection) -> None:
    named = ("jdf:stop:1", "jdf:stop:none")
    closure = replace(
        _INFOTEXT,
        source="duk",
        channel="alerts",
        alert_id="lockout-1",
        entities=tuple(("stop", "obehy:location", stop) for stop in named),
    )
    write_alerts(connection, [closure])
    found = _get(client, "/alerts", stop="jdf:stop:1")["alerts"]
    assert "duk:lockout-1" in [a["alert_id"] for a in found]
    debug = _get(client, "/debug/alerts")["alerts"]
    (entities,) = [a["entities"] for a in debug if a["alert_id"] == "lockout-1"]
    assert [e["targets"] for e in entities] == [[{"feed": "jdf", "id": "jdf:stop:1"}], []]


def test_a_withdrawn_alert_leaves_lists_until_the_jobs_delete_it(
    client: TestClient, connection: psycopg.Connection
) -> None:
    assert _get(client, "/alerts/pid:alert-1")["withdrawn_at"] is None
    # Gone from the source's poll: the worker withdraws it.
    connection.execute("UPDATE rt.alert SET withdrawn_at = now() WHERE alert_id = 'alert-1'")
    assert [a["alert_id"] for a in _get(client, "/alerts")["alerts"]] == ["pid:infotext-1"]
    assert _get(client, "/alerts/pid:alert-1")["withdrawn_at"] is not None
    assert prune_alerts(connection, datetime.now(UTC) + timedelta(seconds=1)) == 1
    _get(client, "/alerts/pid:alert-1", 404)


def _unit(sequence: int, kind: str, **values: Any) -> dict[str, Any]:
    return {
        "sequence": sequence,
        "kind": kind,
        "vehicle_type": None,
        "coach_number": None,
        "classes": [],
        "features": [],
        "texts": {},
        "details": {},
        **values,
    }


# ČD's answer for train 6600 from Zákupy (tests/realtime/compositions/cd-607.json, cut short).
_CD_UNITS = [
    _unit(1, "locomotive", details={"type": "#3937", "label": "Lokomotiva"}),
    _unit(
        2,
        "coach",
        vehicle_type="Bdmpz 896",
        coach_number="367",
        classes=[2],
        features=["bicycle_reservation_required", "open_saloon", "wifi", "power_sockets"],
        texts={"2": "Vůz 2. třídy", "povkolo": "Jízdní kolo s povinnou rezervací"},
    ),
    _unit(
        3,
        "coach",
        vehicle_type="Ampz 894",
        coach_number="372",
        classes=[1],
        features=["open_saloon", "wifi", "power_sockets"],
    ),
]


def _composition(
    connection: psycopg.Connection,
    start: tuple[str, int],
    end: tuple[str, int] | None,
    units: list[dict[str, Any]],
    observed: datetime | None = None,
) -> int:
    """A composition of train 6600 on the 7th from ČD, holding from `start` (until `end`), as
    the lookup broker stores an answer."""

    row = connection.execute(
        "INSERT INTO rt.composition (feed, key_namespace, key, service_date, source,"
        " from_location, from_visit, to_location, to_visit, digest, first_seen, observed_at,"
        " fetch_id) VALUES ('czptt', 'czptt:train_number', '6600', '2026-10-07', 'cd', %s, %s,"
        " %s, %s, %s, coalesce(%s, now()), coalesce(%s, now()), 1) RETURNING composition_id",
        (*start, *(end or (None, None)), json.dumps(units, sort_keys=True), observed, observed),
    ).fetchone()
    assert row is not None
    for unit in units:
        connection.execute(
            "INSERT INTO rt.composition_unit (composition_id, sequence, kind, role, vehicle_type,"
            " coach_number, classes, features, texts, details)"
            " VALUES (%s, %s, %s, 'train', %s, %s, %s, %s, %s, %s)",
            (
                row[0],
                unit["sequence"],
                unit["kind"],
                unit["vehicle_type"],
                unit["coach_number"],
                unit["classes"],
                unit["features"],
                Jsonb(unit["texts"]),
                Jsonb(unit["details"]),
            ),
        )
    return int(row[0])


def _answered(connection: psycopg.Connection, trip_id: str, outcomes: dict[str, Any]) -> None:
    """The broker's answer to the API's request for `trip_id`'s composition."""

    connection.execute(
        "UPDATE rt.lookup_request SET pending = false, outcomes = %s, answered_at = now()"
        " WHERE kind = 'composition' AND trip_id = %s",
        (Jsonb(outcomes), trip_id),
    )


def test_a_trip_says_whether_a_composition_can_be_asked(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ČD's train, but the API's today (the database's) is weeks after the 7th.
    assert _get(client, "/trips/czptt:trip:1:2/2026-10-07")["composition"] is False

    def the_7th(_: Snapshot) -> date:
        return date(2026, 10, 7)

    monkeypatch.setattr("obehy.api.lookup_rules.today", the_7th)
    assert _get(client, "/trips/czptt:trip:1:2/2026-10-07")["composition"] is True
    # A bus: no composition source covers its feed.
    assert _get(client, "/trips/jdf:trip:1/2026-10-06")["composition"] is False


def _fresh_for(client: TestClient, seconds: int) -> None:
    app = cast(FastAPI, client.app)
    app.state.limits = replace(app.state.limits, composition_fresh_s=seconds)


def test_a_composition_is_asked_then_shown_once_answered(
    client: TestClient, connection: psycopg.Connection
) -> None:
    path = "/trips/czptt:trip:1:2/2026-10-07/composition"
    response = client.get(f"/api/v1{path}")
    assert response.status_code == 202 and response.headers["Retry-After"] == "3"
    asked = response.json()
    assert (asked["status"], asked["units"], asked["sources"]) == ("pending", [], [])
    _get(client, path, 202)  # still pending: asked once
    assert connection.execute(
        "SELECT feed, trip_id, service_date::text, from_location, pending FROM rt.lookup_request"
    ).fetchall() == [("czptt", "czptt:trip:1:2", "2026-10-07", "", True)]
    # The part runs from Zákupy, which the train has not left: answered from there.
    _composition(connection, ("czptt:location:CZ54002", 1), None, _CD_UNITS)
    _answered(
        connection,
        "czptt:trip:1:2",
        {"cd/composition": {"outcome": "answered", "cache_key": "6600/2026-10-07/5454002"}},
    )
    answer = _get(client, path)
    assert answer["status"] == "fresh"
    assert answer["sources"] == [
        {
            "lookup": "cd/composition",
            "source": "cd",
            "label": {"cs": "České dráhy", "en": "České dráhy"},
            "outcome": "answered",
            "reason": None,
        }
    ]
    units = answer["units"]
    assert [(u["kind"], u["vehicle_type"]) for u in units] == [
        ("locomotive", None),
        ("coach", "Bdmpz 896"),
        ("coach", "Ampz 894"),
    ]
    bicycles = units[1]
    assert (bicycles["coach_number"], bicycles["classes"], bicycles["open"]) == ("367", [2], True)
    assert bicycles["from_call"]["location_id"] == "czptt:location:CZ54002"
    assert bicycles["to_call"]["location_id"] == "czptt:location:CZ54003"
    assert bicycles["features"][0] == {
        "feature": "bicycle_reservation_required",
        "label": {
            "cs": "Jízdní kolo s povinnou rezervací",
            "en": "Bicycle reservation required",
        },
        "icon": "bicycle_reservation",
        "text": None,
    }
    assert [[v["unit"] for v in s["vehicles"]] for s in answer["segments"]] == [[0, 1, 2]]
    # One segment, one stretch; the rider is in it, from Zákupy. The locomotive heads it.
    assert [s["segments"] for s in answer["stretches"]] == [[0]]
    assert (answer["here_segment"], answer["here_stretch"]) == (0, 0)
    assert answer["segments"][0]["vehicles"][0]["cab"] == {"front": True, "rear": False}
    # Older than fresh: served stale and asked again.
    _fresh_for(client, 0)
    stale = _get(client, path)
    assert stale["status"] == "stale" and len(stale["units"]) == 3
    assert connection.execute("SELECT pending FROM rt.lookup_request").fetchall() == [(True,)]
    # A bus: no source answers it.
    _fresh_for(client, 300)
    _get(client, "/trips/jdf:trip:1/2026-10-06/composition", 202)
    _answered(connection, "jdf:trip:1", {})
    bus = _get(client, "/trips/jdf:trip:1/2026-10-06/composition")
    assert (bus["status"], bus["sources"]) == ("not_available", [])
    _get(client, "/trips/czptt:trip:1:1/2026-10-07/composition", 404, **{"from": "jdf:stop:1"})


def test_a_failed_lookup_says_why(client: TestClient, connection: psycopg.Connection) -> None:
    path = "/trips/czptt:trip:1:2/2026-10-07/composition"
    _get(client, path, 202)
    _answered(
        connection,
        "czptt:trip:1:2",
        {
            "cd/composition": {
                "outcome": "failed",
                "cache_key": "6600/2026-10-07/5454002",
                "reason": "HTTP 503 Service Unavailable",
            }
        },
    )
    failed = _get(client, path)
    assert failed["status"] == "not_available"
    assert (failed["sources"][0]["outcome"], failed["sources"][0]["reason"]) == (
        "failed",
        "HTTP 503 Service Unavailable",
    )


def test_answers_from_later_calls_close_earlier_ones_into_segments(
    client: TestClient, connection: psycopg.Connection
) -> None:
    # An answer from the origin, closed where a changed one from the second call holds on.
    observed = datetime(2026, 10, 7, 4, 10, tzinfo=UTC)
    a, b = _unit(1, "coach", vehicle_type="A"), _unit(2, "coach", vehicle_type="B")
    _composition(
        connection,
        ("czptt:location:CZ54000", 1),
        ("czptt:location:CZ54001", 1),
        [a, b],
        observed,
    )
    _composition(connection, ("czptt:location:CZ54001", 1), None, [a], observed)
    answer = _get(client, "/trips/czptt:trip:1:1/2026-10-07/composition")
    assert answer["status"] == "stale"
    spans = [
        (u["vehicle_type"], u["from_call"]["sequence"], u["to_call"]["sequence"], u["open"])
        for u in answer["units"]
    ]
    assert spans == [("A", 1, 2, False), ("B", 1, 2, False), ("A", 2, 3, True)]
    pieces = [
        (s["from_call"]["sequence"], s["to_call"]["sequence"], [v["unit"] for v in s["vehicles"]])
        for s in answer["segments"]
    ]
    assert pieces == [(1, 2, [0, 1]), (2, 3, [2])]
    # The train changes at the second call: two stretches.
    assert [s["segments"] for s in answer["stretches"]] == [[0], [1]]


def _refused(client: TestClient, request: app_releases.Request) -> bool:
    """Whether the API can't be asked this. What it names doesn't exist here: 404 is fine then,
    unless it's the path the API doesn't know."""

    answer = client.request(
        request.method,
        app_releases.PREFIX + request.path,
        params=request.query or None,
        json=request.body,
    )
    unknown = answer.status_code == 404 and answer.json()["detail"] == "Not Found"
    return unknown or answer.status_code in {405, 415, 422} or answer.status_code >= 500


@pytest.mark.parametrize(
    ("path", "query", "refused"),
    [
        ("/stops", {"q": "Praha", "limit": "50"}, False),
        ("/trips/a%253Ab/2026-10-06", {}, False),
        ("/vehicles", {"bbox": "14,50,17,53"}, True),
        ("/nothing", {}, True),
    ],
)
def test_what_counts_as_refused(
    client: TestClient, path: str, query: dict[str, str], refused: bool
) -> None:
    request = app_releases.Request(method="GET", path=path, query=query, answer="string")
    assert _refused(client, request) is refused


def test_no_request_of_a_released_version_of_the_app_is_refused(client: TestClient) -> None:
    """What the OpenAPI document doesn't say, such as a limit lowered below what an old version
    asks for (the rest: tests/unit/test_api_app_releases.py)."""

    refused = [
        f"{contract.version} (build {contract.build}): {request.name} {request.query}"
        for contract in app_releases.released()
        for request in contract.requests
        if not app_releases.broken_on_purpose(contract, request, load_notices())
        and _refused(client, request)
    ]
    assert not refused, "\n".join(refused)
