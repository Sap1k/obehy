"""DELFI, Germany's national GTFS, cut down to what the Oběhy package takes from it.

Two subsets come from one download (Mobility Database `mdb-3215`, DELFI's own feed, CC BY 4.0):

- the through runs: the lines the reviewed runs file
  (`jrunify-ext-geodata/through-runs/through-runs-v1.toml`) names by agency and line, from
  which jrutil-rs takes the foreign part of a national trip (`docs/rules/through-runs.md` of
  its checkout);
- the cross-border buses: the trips that call at a Czech stop of the German lines
  `jrunify-ext-geodata/delfi/cross-border-v1.toml` lists. The list is reviewed line by line:
  DELFI also carries the Czech licences and the coaches the CIS export has (and has better),
  and only lines the national data lacks are taken. jrutil-rs adds those trips, for the
  Oběhy package only (OVL-R137).

A stop is Czech when its DHID (or its parent station's) is Czech (``cz:``, ``cz_``), or when it
lies deeper inside Czechia than ``BORDER_MARGIN_METRES`` by the gazetteer's country polygon,
whatever its ID says. The DHID decides at the border, where the polygon is off by up to a
kilometre (Cínovec and Petrovice fall outside it, German Oberwiesenthal inside); the polygon
decides for stops without a Czech DHID deep inside: coach stops numbered by their operator
(Praha Florenc) and Cheb's terminal, which Bavaria numbers ``de:09377:11958``.
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import math
import tomllib
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO

import numpy as np
import shapely
from shapely.geometry import shape

from obehy.pipeline.download import DownloadRecord, download_file
from obehy.pipeline.errors import PipelineError
from obehy.pipeline.files import file_digest, write_json
from obehy.pipeline.reporting import Reporter

DELFI_URL = "https://files.mobilitydatabase.org/mdb-3215/latest.zip"
SOURCE_ID = "delfi-gtfs"
# The prefix of DELFI's keys in the package (contract namespace `delfi:gtfs_trip_id`).
KEY_NAMESPACE = "delfi"
RUNS_FILE = Path("through-runs") / "through-runs-v1.toml"
CROSS_BORDER_FILE = Path("delfi") / "cross-border-v1.toml"
# Reviewed bindings of DELFI stops the overlay cannot place itself (OVL-R040).
STOP_OVERRIDES_FILE = Path("overlay") / "delfi-stop-overrides.csv"
CZECH_PREFIXES = ("cz:", "cz_")
COUNTRIES_FILE = Path("gazetteer") / "eur_countries.json.gz"
# Twice the largest error of the country polygon at the border seen in DELFI (1.2 km).
BORDER_MARGIN_METRES = 2000.0
METRES_PER_DEGREE = 111_320.0

DownloadFn = Callable[[str, Path, str, Reporter | None], DownloadRecord]

REQUIRED = ("agency.txt", "routes.txt", "trips.txt", "stops.txt", "stop_times.txt")
# Copied whole: what the feed says about itself and its licence (CC BY 4.0, DELFI e.V.).
WHOLE = ("feed_info.txt", "attributions.txt")
CALENDARS = ("calendar.txt", "calendar_dates.txt")


@dataclass(frozen=True)
class CrossBorder:
    """The reviewed lines of `delfi/cross-border-v1.toml`."""

    # (agency name, route short name)
    lines: frozenset[tuple[str, str]]
    # Agency name -> the operator to publish it as, where DELFI's name says nothing.
    operators: dict[str, str]
    # (agency name, route short name) -> the line number to publish instead of DELFI's.
    names: dict[tuple[str, str], str]


@dataclass(frozen=True)
class Subsets:
    """What the build takes: each subset only when the geodata asks for it."""

    descriptor: Path
    through_runs: Path | None
    cross_border: Path | None


def foreign_lines(runs_file: Path) -> set[tuple[str, str]]:
    """The (agency name, route short name) pairs the runs file names."""

    with runs_file.open("rb") as stream:
        document = tomllib.load(stream)
    lines: set[tuple[str, str]] = set()
    for run in document.get("run", []):
        foreign = run.get("foreign", {})
        agency, route = foreign.get("agency"), foreign.get("route")
        if not isinstance(agency, str) or not isinstance(route, str):
            raise PipelineError(f"{runs_file}: run {run.get('id')!r} names no foreign line")
        lines.add((agency, route))
    return lines


def _text(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PipelineError(f"{where} needs a non-empty text")
    return value


def cross_border(path: Path) -> CrossBorder:
    """Reads the reviewed lines; every entry states why the national data lacks it."""

    with path.open("rb") as stream:
        document = tomllib.load(stream)
    lines: set[tuple[str, str]] = set()
    operators: dict[str, str | None] = {}
    names: dict[tuple[str, str], str] = {}
    for entry in document.get("line", []):
        _text(entry.get("reason"), f"{path}: line reason")
        line = (
            _text(entry.get("agency"), f"{path}: line agency"),
            _text(entry.get("route"), f"{path}: line route"),
        )
        if line in lines:
            raise PipelineError(f"{path}: line {line} is listed twice")
        lines.add(line)
        name = entry.get("name")
        if name is not None:
            names[line] = _text(name, f"{path}: line name").strip()
        operator = entry.get("operator")
        if operator is not None:
            _text(operator, f"{path}: line operator")
        # The agency is renamed as a whole.
        if operators.setdefault(line[0], operator) != operator:
            raise PipelineError(f"{path}: the lines of {line[0]!r} name different operators")
    return CrossBorder(
        frozenset(lines),
        {agency: name for agency, name in operators.items() if name is not None},
        names,
    )


def czechia(countries: Path) -> shapely.Geometry:
    """Czechia from the gazetteer's country polygons, shrunk by the border margin."""

    with gzip.open(countries, "rt", encoding="utf-8") as stream:
        document = json.load(stream)
    feature = next((f for f in document["features"] if f["properties"].get("code") == "CZ"), None)
    if feature is None:
        raise PipelineError(f"{countries} has no country CZ")
    border = shape(feature["geometry"])
    # Degrees of longitude shrink with latitude; buffer in a plane scaled at Czechia's middle.
    scale = math.cos(math.radians(border.centroid.y))
    plane = shapely.transform(border, lambda xy: xy * np.array([scale, 1.0]))
    inner = shapely.buffer(plane, -BORDER_MARGIN_METRES / METRES_PER_DEGREE)
    inner = shapely.transform(inner, lambda xy: xy / np.array([scale, 1.0]))
    shapely.prepare(inner)
    return inner


def czech_stops(
    stops: dict[str, list[str]], header: list[str], inner: shapely.Geometry
) -> set[str]:
    """The stops in Czechia: a Czech DHID of their own or their parent's, or deep inside."""

    column = {name: index for index, name in enumerate(header)}
    parent = column.get("parent_station")
    ids = list(stops)

    def coordinate(row: list[str], name: str) -> float:
        try:
            return float(row[column[name]])
        except (KeyError, IndexError, ValueError):
            return math.nan

    lat = np.array([coordinate(stops[stop], "stop_lat") for stop in ids])
    lon = np.array([coordinate(stops[stop], "stop_lon") for stop in ids])
    deep = shapely.contains_xy(inner, lon, lat)
    return {
        stop
        for stop, inside in zip(ids, deep, strict=True)
        if inside
        or stop.startswith(CZECH_PREFIXES)
        or (parent is not None and stops[stop][parent].startswith(CZECH_PREFIXES))
    }


def _member(archive: zipfile.ZipFile, name: str) -> str | None:
    return next((n for n in archive.namelist() if n.casefold() == name), None)


def _reader(stream: IO[bytes]) -> Iterator[list[str]]:
    return csv.reader(io.TextIOWrapper(stream, encoding="utf-8-sig", newline=""))


class _Table:
    """One table of a subset: the source's header and the kept rows."""

    def __init__(self, header: list[str]) -> None:
        self.header = header
        self.rows: list[list[str]] = []

    def text(self) -> str:
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(self.header)
        writer.writerows(self.rows)
        return out.getvalue()


@dataclass
class _Selection:
    through_runs: set[str]
    cross_border: set[str]


def _select_routes(
    archive: zipfile.ZipFile,
    member: Callable[[str], str],
    run_lines: set[tuple[str, str]],
    reviewed: CrossBorder | None,
) -> tuple[set[str], set[str], dict[str, str]]:
    """The routes of the through-run lines and of the reviewed cross-border lines, and the
    reviewed lines' published numbers by route."""

    with archive.open(member("agency.txt")) as stream:
        rows = _reader(stream)
        header = next(rows)
        agency_id, agency_name = header.index("agency_id"), header.index("agency_name")
        agencies = {row[agency_id]: row[agency_name] for row in rows if row}
    through: set[str] = set()
    eligible: set[str] = set()
    renamed: dict[str, str] = {}
    with archive.open(member("routes.txt")) as stream:
        rows = _reader(stream)
        header = next(rows)
        column = {name: index for index, name in enumerate(header)}
        for row in rows:
            if not row:
                continue
            route = row[column["route_id"]]
            agency = agencies.get(row[column["agency_id"]] if "agency_id" in column else "", "")
            short = row[column["route_short_name"]]
            if (agency, short) in run_lines:
                through.add(route)
            if reviewed is not None and (agency, short) in reviewed.lines:
                eligible.add(route)
                if (agency, short) in reviewed.names:
                    renamed[route] = reviewed.names[agency, short]
    return through, eligible, renamed


def subset(
    source: Path,
    through_runs: Path | None,
    cross_border_feed: Path | None,
    run_lines: set[tuple[str, str]],
    reviewed: CrossBorder | None,
    inner: shapely.Geometry | None = None,
) -> dict[str, dict[str, int]]:
    """Write the asked subsets of ``source``; returns each subset's row count per table.

    ``inner`` is Czechia less the border margin (:func:`czechia`); the cross-border subset
    needs it.

    One pass over stop_times, whose rows DELFI groups by trip; a trip calling in Czechia is
    known once its last row is read. Feeds not grouped so take a second pass.
    """

    with zipfile.ZipFile(source) as archive:
        members = {name: _member(archive, name) for name in (*REQUIRED, *WHOLE, *CALENDARS)}
        missing = [name for name in REQUIRED if members[name] is None]
        if not any(members[name] for name in CALENDARS):
            missing.append("calendar.txt")
        if missing:
            raise PipelineError(f"DELFI GTFS is missing required files: {missing}")

        def member(name: str) -> str:
            found = members[name]
            assert found is not None
            return found

        through_routes, eligible_routes, renamed = _select_routes(
            archive, member, run_lines, reviewed
        )
        through_trips: set[str] = set()
        eligible_trips: set[str] = set()
        with archive.open(member("trips.txt")) as stream:
            rows = _reader(stream)
            header = next(rows)
            route_column, trip_column = header.index("route_id"), header.index("trip_id")
            for row in rows:
                if not row:
                    continue
                if through_runs is not None and row[route_column] in through_routes:
                    through_trips.add(row[trip_column])
                if row[route_column] in eligible_routes:
                    eligible_trips.add(row[trip_column])

        stop_rows: dict[str, list[str]] = {}
        with archive.open(member("stops.txt")) as stream:
            rows = _reader(stream)
            stops_header = next(rows)
            stop_id = stops_header.index("stop_id")
            parent = (
                stops_header.index("parent_station") if "parent_station" in stops_header else None
            )
            for row in rows:
                if row:
                    stop_rows[row[stop_id]] = row
        if cross_border_feed is not None and inner is None:
            raise PipelineError("the cross-border subset needs the country polygon")
        czech = czech_stops(stop_rows, stops_header, inner) if inner is not None else set[str]()

        selection = _Selection(set(), set())
        times_header, kept = _stop_times(
            archive, member("stop_times.txt"), through_trips, eligible_trips, czech, selection
        )

        def write(
            destination: Path,
            trips: set[str],
            times: list[list[str]],
            operators: dict[str, str],
            names: dict[str, str],
        ) -> dict[str, int]:
            tables: dict[str, _Table] = {}

            def keep(name: str, column: str, wanted: set[str]) -> list[list[str]]:
                with archive.open(member(name)) as stream:
                    rows = _reader(stream)
                    table = _Table(next(rows))
                    index = table.header.index(column)
                    table.rows = [row for row in rows if row and row[index] in wanted]
                tables[name] = table
                return table.rows

            trip_rows = keep("trips.txt", "trip_id", trips)
            trips_header = tables["trips.txt"].header
            routes = {row[trips_header.index("route_id")] for row in trip_rows}
            services = {row[trips_header.index("service_id")] for row in trip_rows}
            route_rows = keep("routes.txt", "route_id", routes)
            routes_header = tables["routes.txt"].header
            route_id, short_name = (
                routes_header.index("route_id"),
                routes_header.index("route_short_name"),
            )
            for row in route_rows:
                row[short_name] = names.get(row[route_id], row[short_name])
            agencies = (
                {row[routes_header.index("agency_id")] for row in route_rows}
                if "agency_id" in routes_header
                else None
            )
            with archive.open(member("agency.txt")) as stream:
                rows = _reader(stream)
                table = _Table(next(rows))
                index = table.header.index("agency_id") if "agency_id" in table.header else None
                table.rows = [
                    row
                    for row in rows
                    if row and (agencies is None or index is None or row[index] in agencies)
                ]
                name_column = table.header.index("agency_name")
                for row in table.rows:
                    row[name_column] = operators.get(row[name_column], row[name_column])
                tables["agency.txt"] = table
            times_table = _Table(times_header)
            times_table.rows = times
            tables["stop_times.txt"] = times_table
            used = {row[times_header.index("stop_id")] for row in times}
            if parent is not None:
                used |= {stop_rows[s][parent] for s in list(used) if s in stop_rows} - {""}
            stops = _Table(stops_header)
            stops.rows = [row for stop, row in stop_rows.items() if stop in used]
            tables["stops.txt"] = stops
            for name in CALENDARS:
                if members[name]:
                    keep(name, "service_id", services)
            output_whole: dict[str, bytes] = {
                name: archive.read(member(name)) for name in WHOLE if members[name]
            }
            destination.parent.mkdir(parents=True, exist_ok=True)
            with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as output:
                for name, table in tables.items():
                    output.writestr(name, table.text())
                for name, data in output_whole.items():
                    output.writestr(name, data)
            return {name: len(table.rows) for name, table in tables.items()}

        counts: dict[str, dict[str, int]] = {}
        if through_runs is not None:
            if not selection.through_runs:
                raise PipelineError(
                    f"DELFI GTFS has no trip of the through-run lines {sorted(run_lines)}"
                )
            counts["through_runs"] = write(
                through_runs, selection.through_runs, kept["through_runs"], {}, {}
            )
        if cross_border_feed is not None:
            if not selection.cross_border:
                raise PipelineError(
                    "DELFI GTFS has no trip of the reviewed lines calling in Czechia"
                )
            counts["cross_border"] = write(
                cross_border_feed,
                selection.cross_border,
                kept["cross_border"],
                reviewed.operators if reviewed is not None else {},
                renamed,
            )
    return counts


def _stop_times(
    archive: zipfile.ZipFile,
    name: str,
    through_trips: set[str],
    eligible_trips: set[str],
    czech: set[str],
    selection: _Selection,
) -> tuple[list[str], dict[str, list[list[str]]]]:
    """The rows of the through-run trips and of the eligible trips calling in Czechia."""

    kept: dict[str, list[list[str]]] = {"through_runs": [], "cross_border": []}
    with archive.open(name) as stream:
        rows = _reader(stream)
        header = next(rows)
        trip_column, stop_column = header.index("trip_id"), header.index("stop_id")
        current: str | None = None
        group: list[list[str]] = []
        crosses = False
        seen: set[str] = set()
        grouped = True

        def close() -> None:
            if current is None:
                return
            if current in through_trips:
                selection.through_runs.add(current)
                kept["through_runs"].extend(group)
            if crosses:
                selection.cross_border.add(current)
                kept["cross_border"].extend(group)

        for row in rows:
            if not row:
                continue
            trip = row[trip_column]
            if trip != current:
                close()
                if trip in seen:
                    grouped = False
                seen.add(trip)
                current, group, crosses = trip, [], False
            if trip in through_trips or trip in eligible_trips:
                group.append(row)
                if trip in eligible_trips and row[stop_column] in czech:
                    crosses = True
        close()
    if grouped:
        return header, kept
    # Rows of one trip apart: the selection stands (a trip crosses on any of its rows), the
    # rows are read again.
    kept = {"through_runs": [], "cross_border": []}
    with archive.open(name) as stream:
        rows = _reader(stream)
        next(rows)
        for row in rows:
            if not row:
                continue
            trip = row[trip_column]
            if trip in selection.through_runs:
                kept["through_runs"].append(row)
            if trip in selection.cross_border:
                kept["cross_border"].append(row)
    return header, kept


def fetch(
    geodata: Path,
    directory: Path,
    reporter: Reporter | None = None,
    download: DownloadFn = download_file,
) -> Subsets | None:
    """Download DELFI into ``directory`` and cut the subsets ``geodata`` asks for.

    Nothing is downloaded when the geodata checkout has neither a runs file nor a reviewed
    cross-border line.
    """

    runs_file = geodata / RUNS_FILE
    cross_file = geodata / CROSS_BORDER_FILE
    lines: set[tuple[str, str]] = foreign_lines(runs_file) if runs_file.is_file() else set()
    reviewed = cross_border(cross_file) if cross_file.is_file() else None
    if reviewed is not None and not reviewed.lines:
        reviewed = None
    if not runs_file.is_file() and reviewed is None:
        return None
    full = directory / "delfi-gtfs.zip"
    record = download(DELFI_URL, full, SOURCE_ID, reporter)
    through = directory / "delfi-through-runs.zip" if runs_file.is_file() else None
    crossing = directory / "delfi-cross-border.zip" if reviewed is not None else None
    inner = czechia(geodata / COUNTRIES_FILE) if reviewed is not None else None
    counts = subset(full, through, crossing, lines, reviewed, inner)
    descriptor = directory / f"{SOURCE_ID}-descriptor.json"
    subsets: dict[str, object] = {}
    if through is not None:
        subsets["through_runs"] = {
            "sha256": file_digest(through),
            "lines": sorted([agency, route] for agency, route in lines),
            "rows": counts["through_runs"],
        }
    if crossing is not None and reviewed is not None:
        subsets["cross_border"] = {
            "sha256": file_digest(crossing),
            "lines": sorted([agency, route] for agency, route in reviewed.lines),
            "rows": counts["cross_border"],
        }
    write_json(
        descriptor,
        {
            "schema_version": 2,
            "source_id": SOURCE_ID,
            "retrieved_at": record.retrieved_at,
            "source_uri": DELFI_URL,
            "payload_sha256": record.sha256,
            "subsets": subsets,
        },
    )
    return Subsets(descriptor, through, crossing)
