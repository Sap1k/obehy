"""The foreign feed of the through runs: DELFI cut down to the lines the runs file names.

Some cross-border buses change their public line at a stop abroad (001398 runs as DÚK 398 to
Altenberg and on as VVO 360 to Dresden). jrutil-rs cuts such a national trip at the join and
takes the other part from DELFI (`docs/rules/through-runs.md` of its checkout). The reviewed
runs file (`jrunify-ext-geodata/through-runs/through-runs-v1.toml`) names the foreign agency and
line by name, because gtfs.de regenerates its IDs with every release; this module keeps only
those lines, so the compiler reads a few hundred trips instead of the whole of Germany.
"""

from __future__ import annotations

import csv
import io
import tomllib
import zipfile
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

from obehy.pipeline.download import DownloadRecord, download_file
from obehy.pipeline.errors import PipelineError
from obehy.pipeline.files import file_digest, write_json
from obehy.pipeline.reporting import Reporter

DELFI_URL = "https://download.gtfs.de/germany/nv_free/latest.zip"
SOURCE_ID = "delfi-gtfs"
RUNS_FILE = Path("through-runs") / "through-runs-v1.toml"

DownloadFn = Callable[[str, Path, str, Reporter | None], DownloadRecord]

REQUIRED = ("agency.txt", "routes.txt", "trips.txt", "stops.txt", "stop_times.txt")
# Copied whole: what the feed says about itself and its licence (CC BY 4.0, DELFI e.V.).
WHOLE = ("feed_info.txt", "attributions.txt")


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


def _lines(archive: zipfile.ZipFile, name: str) -> Iterator[str]:
    with archive.open(name) as stream:
        yield from io.TextIOWrapper(stream, encoding="utf-8-sig", newline="")


def _rows(text_lines: Iterable[str]) -> Iterator[tuple[str, dict[str, str]]]:
    """Each data line with its parsed row; the header line is not yielded."""

    iterator = iter(text_lines)
    header = next(csv.reader([next(iterator)]))
    for line in iterator:
        if line.strip():
            yield line, dict(zip(header, next(csv.reader([line])), strict=False))


def _member(archive: zipfile.ZipFile, name: str) -> str | None:
    return next((n for n in archive.namelist() if n.casefold() == name), None)


def subset(source: Path, destination: Path, lines: set[tuple[str, str]]) -> dict[str, int]:
    """Write the GTFS of the trips of ``lines`` (agency name, short name) from ``source``.

    Rows are copied as written, header included, so the subset reads as the feed does.
    Returns the row count of each written table.
    """

    with zipfile.ZipFile(source) as archive:
        members = {name: _member(archive, name) for name in (*REQUIRED, *WHOLE)}
        missing = [name for name in REQUIRED if members[name] is None]
        if not (_member(archive, "calendar.txt") or _member(archive, "calendar_dates.txt")):
            missing.append("calendar.txt")
        if missing:
            raise PipelineError(f"DELFI GTFS is missing required files: {missing}")

        def member(name: str) -> str:
            found = members.get(name) or _member(archive, name)
            assert found is not None
            return found

        written: dict[str, list[str]] = {}

        def keep(name: str, wanted: Callable[[dict[str, str]], bool]) -> list[dict[str, str]]:
            text = _lines(archive, member(name))
            header = next(text)
            kept_lines = [header]
            kept_rows: list[dict[str, str]] = []
            for line, row in _rows([header, *text]):
                if wanted(row):
                    kept_lines.append(line)
                    kept_rows.append(row)
            written[name] = kept_lines
            return kept_rows

        agency_names = {agency for agency, _ in lines}
        agencies = {
            row.get("agency_id", ""): row["agency_name"]
            for row in keep("agency.txt", lambda row: row.get("agency_name") in agency_names)
        }
        routes = {
            row["route_id"]
            for row in keep(
                "routes.txt",
                lambda row: (
                    row.get("agency_id", "") in agencies
                    and (agencies[row.get("agency_id", "")], row.get("route_short_name", ""))
                    in lines
                ),
            )
        }
        trip_rows = keep("trips.txt", lambda row: row["route_id"] in routes)
        trips = {row["trip_id"] for row in trip_rows}
        services = {row["service_id"] for row in trip_rows}

        # stop_times is most of the feed: test the trip ID before parsing the line.
        text = _lines(archive, member("stop_times.txt"))
        header = next(text)
        columns = next(csv.reader([header]))
        trip_column = columns.index("trip_id")
        stop_column = columns.index("stop_id")
        kept_times = [header]
        stops: set[str] = set()
        for line in text:
            if trip_column == 0:
                first = line.split(",", 1)[0].strip('"')
                if first not in trips:
                    continue
            row = next(csv.reader([line]))
            if len(row) > trip_column and row[trip_column] in trips:
                kept_times.append(line)
                stops.add(row[stop_column])
        written["stop_times.txt"] = kept_times

        stop_rows = list(_rows(_lines(archive, member("stops.txt"))))
        parents = {row.get("parent_station", "") for _, row in stop_rows if row["stop_id"] in stops}
        stops |= parents - {""}
        keep("stops.txt", lambda row: row["stop_id"] in stops)
        for name in ("calendar.txt", "calendar_dates.txt"):
            if _member(archive, name):
                keep(name, lambda row: row["service_id"] in services)
        for name in WHOLE:
            if members[name]:
                written[name] = list(_lines(archive, member(name)))

    if not trips:
        raise PipelineError(f"DELFI GTFS has no trip of the through-run lines {sorted(lines)}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as output:
        for name, text_lines in written.items():
            output.writestr(name, "".join(text_lines))
    return {name: len(text_lines) - 1 for name, text_lines in written.items()}


def fetch(
    runs_file: Path,
    directory: Path,
    reporter: Reporter | None = None,
    download: DownloadFn = download_file,
) -> tuple[Path, Path]:
    """Download DELFI into ``directory``, cut it to the runs file's lines and describe both.

    Returns the subset feed and its descriptor.
    """

    lines = foreign_lines(runs_file)
    full = directory / "delfi-nv-free.zip"
    record = download(DELFI_URL, full, SOURCE_ID, reporter)
    feed = directory / "delfi-through-runs.zip"
    counts = subset(full, feed, lines)
    descriptor = directory / f"{SOURCE_ID}-descriptor.json"
    write_json(
        descriptor,
        {
            "schema_version": 1,
            "source_id": SOURCE_ID,
            "retrieved_at": record.retrieved_at,
            "source_uri": DELFI_URL,
            "payload_sha256": record.sha256,
            "subset_sha256": file_digest(feed),
            "subset_lines": sorted([agency, route] for agency, route in lines),
            "subset_rows": counts,
        },
    )
    return feed, descriptor
