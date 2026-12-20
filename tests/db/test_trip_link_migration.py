"""Migration 0034: the trip links of the loads already loaded, and their active view."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest

from obehy.release import activate as activation
from obehy.release.contract import load_contract
from obehy.release.load import load_release
from obehy.release.migrate import MIGRATIONS
from tests.db.serving_fixture import Rows, czptt_rows, jdf_rows, write_release

pytestmark = pytest.mark.postgres

CONTRACT = load_contract()
RUN = "Pa:0054:KT----06600A:00:2026"
LINKS = "SELECT from_trip_id, to_trip_id, kind, source, rank FROM active.trip_link ORDER BY 1, 2"


def _jdf() -> Rows:
    rows = jdf_rows()
    rows["trip"].append(rows["trip"][0] | {"trip_id": "jdf:trip:2"})
    rows["transfer"].append(
        rows["transfer"][0]
        | {
            "transfer_key": "jdf:transfer:2",
            "from_trip_id": "jdf:trip:1",
            "to_trip_id": "jdf:trip:2",
            "transfer_type": 4,
        }
    )
    return rows


def _czptt() -> Rows:
    rows = czptt_rows()
    first = rows["trip"][0]
    rows["trip"] += [
        first | {"trip_id": "czptt:trip:1:2", "run_part": 2},
        first | {"trip_id": "czptt:trip:1:3", "run_part": 3},
    ]
    return rows


def test_the_links_of_loads_already_loaded_are_derived(
    connection: psycopg.Connection, tmp_path: Path
) -> None:
    release = write_release(tmp_path, "run-a", jdf=_jdf(), czptt=_czptt())
    load_release(connection, release, CONTRACT, report=lambda _: None)
    activation.activate(connection, CONTRACT, "run-a")
    expected = [
        ("czptt:trip:1:1", "czptt:trip:1:2", "in_seat", "run", 1),
        ("czptt:trip:1:1", "czptt:trip:1:3", "in_seat", "run", 2),
        ("czptt:trip:1:2", "czptt:trip:1:3", "in_seat", "run", 1),
        ("jdf:trip:1", "jdf:trip:2", "in_seat", "transfer", 0),
    ]
    assert connection.execute(LINKS).fetchall() == expected

    # The database as it was before 0034, with these loads loaded.
    connection.execute(
        "DROP VIEW active.trip_link; DROP TABLE static.trip_link;"
        "CREATE INDEX transfer_from_trip ON static.transfer (load_id, from_trip_id);"
        "CREATE INDEX transfer_to_trip ON static.transfer (load_id, to_trip_id)"
    )
    connection.execute((MIGRATIONS / "0034_trip_link.sql").read_bytes())

    assert connection.execute(LINKS).fetchall() == expected
    partitions = connection.execute(
        "SELECT count(*) FROM pg_inherits WHERE inhparent = 'static.trip_link'::regclass"
    ).fetchone()
    assert partitions == (2,)
