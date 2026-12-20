"""Static mirror DDL generated from the serving contract.

Every contract relation becomes ``static.<relation>`` with a leading ``load_id`` and is
LIST-partitioned by it; each package load is one partition. Derived helpers follow the same
layout. ``active.<table>`` views expose the active release (see :mod:`obehy.release.activate`).

Run ``python -m obehy.release.ddl`` to regenerate the checked-in migration.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, LiteralString

from obehy.release.contract import Contract, load_contract

MIGRATION = Path(__file__).resolve().parent / "migrations" / "0003_static.sql"
_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]*$")


@dataclass(frozen=True)
class Column:
    name: str
    sql_type: str
    not_null: bool
    generated: str | None = None


@dataclass(frozen=True)
class Table:
    name: str
    columns: tuple[Column, ...]
    primary_key: tuple[str, ...]
    derived: bool = False

    @property
    def view_columns(self) -> tuple[str, ...]:
        return tuple(column.name for column in self.columns)


@dataclass(frozen=True)
class Index:
    name: str
    table: str
    columns: tuple[LiteralString, ...]
    method: Literal["btree", "gist", "gin"] = "btree"


LOCATION_GEOM = Column(
    "geom",
    "geometry(Point, 4326)",
    not_null=False,
    generated=(
        "CASE WHEN longitude IS NOT NULL AND latitude IS NOT NULL "
        "THEN ST_SetSRID(ST_MakePoint(longitude, latitude), 4326) END"
    ),
)

BASE_DERIVED_TABLES = (
    Table(
        "service_date",
        (
            Column("service_id", "text", not_null=True),
            Column("service_date", "date", not_null=True),
        ),
        primary_key=("service_date", "service_id"),
        derived=True,
    ),
    Table(
        "shape_line",
        (
            Column("shape_id", "text", not_null=True),
            Column("geom", "geometry(LineString, 4326)", not_null=True),
        ),
        primary_key=("shape_id",),
        derived=True,
    ),
)
DERIVED_TABLES = (
    *BASE_DERIVED_TABLES,
    # Migrations 0023 and 0030: the modes of the lines with a passenger call at each location,
    # but a station's replacement buses where it has trains; and how many such calls.
    Table(
        "location_mode",
        (
            Column("location_id", "text", not_null=True),
            Column("mode", "text", not_null=True),
            Column("calls", "integer", not_null=True),
        ),
        primary_key=("location_id", "mode"),
        derived=True,
    ),
    # Migration 0034: which trip a trip goes on as (load._derive, docs/TRIP_LINKS.md). A run
    # is a chain of them, as the API shows it and the realtime worker follows it.
    Table(
        "trip_link",
        (
            Column("from_trip_id", "text", not_null=True),
            Column("to_trip_id", "text", not_null=True),
            Column("kind", "text", not_null=True),
            Column("source", "text", not_null=True),
            Column("rank", "smallint", not_null=True),
        ),
        primary_key=("from_trip_id", "to_trip_id"),
        derived=True,
    ),
)

# Lookup indexes beyond the primary keys, built on every load's partitions before ATTACH. The
# base ones are in the generated 0003 migration; later ones come with a migration of their own.
# Columns are trusted SQL: a name or a function-call expression.
BASE_INDEXES = (
    Index("trip_call_location", "trip_call", ("load_id", "location_id")),
    Index("trip_route", "trip", ("load_id", "route_id")),
    Index("location_geom", "location", ("geom",), "gist"),
    Index("service_date_service", "service_date", ("load_id", "service_id")),
)
INDEXES = (
    *BASE_INDEXES,
    # The realtime index loader's lookups (realtime/index_sql.py), migration 0010.
    Index("trip_run", "trip", ("load_id", "run_key")),
    Index("source_key_public", "source_key", ("load_id", "namespace", "public_id")),
    Index(
        "source_key_prefix",
        "source_key",
        ("load_id", "namespace", "split_part(identifier, ':', 1)"),
    ),
    # The project API's lookups (src/obehy/api), migration 0011.
    Index("location_name_fold", "location", ("control.obehy_fold(name) gin_trgm_ops",), "gin"),
    Index("location_parent", "location", ("load_id", "parent_location_id")),
    Index("assignment_trip", "assignment", ("load_id", "trip_id")),
    Index("assignment_route", "assignment", ("load_id", "route_id")),
    Index("assignment_service", "assignment", ("load_id", "service_id")),
    # Migration 0012.
    Index("assignment_location", "assignment", ("load_id", "location_id")),
    Index("connection_origin", "connection_claim", ("load_id", "origin_trip_id")),
    Index(
        "route_name_fold",
        "route",
        (
            "control.obehy_fold(coalesce(short_name, '') || ' ' || coalesce(long_name, ''))"
            " gin_trgm_ops",
        ),
        "gin",
    ),
    # Migration 0017: a board's calls at its stops by scheduled time.
    Index(
        "trip_call_location_departure",
        "trip_call",
        ("load_id", "location_id", "scheduled_departure"),
    ),
    Index(
        "trip_call_location_arrival", "trip_call", ("load_id", "location_id", "scheduled_arrival")
    ),
    # Migration 0025: a trip's static block, for its circulation.
    Index("trip_block", "trip", ("load_id", "block_key")),
    # Migration 0034: the links reaching a trip (those leaving it are its primary key).
    Index("trip_link_to", "trip_link", ("load_id", "to_trip_id")),
)


def static_tables(contract: Contract, *, base: bool = False) -> tuple[Table, ...]:
    """The mirror's tables; `base` leaves out the fields later minors added (MINOR_FIELDS) and
    the derived tables later migrations added."""

    tables: list[Table] = []
    for relation in contract.relations:
        columns = tuple(
            Column(field.name, field.sql_type, not_null=not field.nullable)
            for field in relation.fields
            if not (base and field.since_minor)
        )
        if relation.name == "location":
            columns = (*columns, LOCATION_GEOM)
        tables.append(Table(relation.name, columns, relation.primary_key))
    tables.extend(BASE_DERIVED_TABLES if base else DERIVED_TABLES)
    for table in tables:
        for name in (table.name, *table.view_columns):
            if not _IDENTIFIER.match(name):
                raise ValueError(f"Unsafe SQL identifier in the contract: {name!r}")
    return tuple(tables)


def column_definition(column: Column) -> str:
    text = f"{column.name} {column.sql_type}"
    if column.not_null:
        text += " NOT NULL"
    if column.generated is not None:
        text += f" GENERATED ALWAYS AS ({column.generated}) STORED"
    return text


def primary_key_columns(table: Table) -> tuple[str, ...]:
    return ("load_id", *table.primary_key)


def index_columns(index: Index) -> LiteralString:
    return ", ".join(index.columns)


def active_view(table: Table, load_ids: Sequence[int]) -> str:
    predicate = f"load_id IN ({', '.join(str(int(value)) for value in load_ids)})"
    if not load_ids:
        predicate = "false"
    return (
        f"CREATE OR REPLACE VIEW active.{table.name} AS\n"
        f"    SELECT {', '.join(table.view_columns)}\n"
        f"    FROM static.{table.name}\n"
        f"    WHERE {predicate};\n"
    )


def _lines(contract: Contract, tables: Iterable[Table]) -> Iterable[str]:
    # The mirror's DDL is that of the major's first version: a minor adding only namespaces or
    # enumeration values leaves it unchanged, so the applied migration keeps its checksum, and
    # a minor adding relations or fields gets a migration of its own.
    yield (
        f"-- Generated by `python -m obehy.release.ddl` from serving contract "
        f"{contract.version.split('.')[0]}.0. Do not edit.\n"
    )
    tables = tuple(tables)
    for table in tables:
        body = [
            "    load_id integer NOT NULL",
            *(f"    {column_definition(column)}" for column in table.columns),
            f"    PRIMARY KEY ({', '.join(primary_key_columns(table))})",
        ]
        yield f"\nCREATE TABLE static.{table.name} (\n"
        yield ",\n".join(body)
        yield "\n) PARTITION BY LIST (load_id);\n"
    yield "\n"
    for index in BASE_INDEXES:
        yield (
            f"CREATE INDEX {index.name} ON static.{index.table} "
            f"USING {index.method} ({index_columns(index)});\n"
        )
    for table in tables:
        yield "\n"
        yield active_view(table, ())


def static_ddl(contract: Contract | None = None) -> str:
    contract = contract or load_contract()
    return "".join(_lines(contract, static_tables(contract, base=True)))


def main() -> int:
    MIGRATION.write_text(static_ddl(), encoding="utf-8", newline="\n")
    print(MIGRATION)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
