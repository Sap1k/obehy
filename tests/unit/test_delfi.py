from __future__ import annotations

import gzip
import json
import zipfile
from pathlib import Path

import pytest

from obehy import delfi
from obehy.pipeline.download import DownloadRecord
from obehy.pipeline.errors import PipelineError

RUNS = """
[[run]]
id = "001398-360"
line = "001398"
join = "Altenberg,Bahnhof"
[run.foreign]
agency = "RVD-Busverkehr"
route = "360"
join = "Altenberg Bahnhof"
country = "DE"
"""

CROSS_BORDER = """
[[line]]
agency = "RVD-Busverkehr"
route = "398"
operator = "České dráhy, a.s."
reason = "test"

[[line]]
agency = "Regionalbus Ostbayern"
route = "6"
name = "x6"
reason = "test"

[[line]]
agency = "Regionalbus Ostbayern"
route = "360"
reason = "test: listed, but never calls in Czechia"
"""

# Czechia as a box east of the fixture's German stops: 13.9-19.0 E, 48.5-51.0 N.
COUNTRIES = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"name": "Czechia", "code": "CZ"},
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[13.9, 48.5], [19, 48.5], [19, 51], [13.9, 51], [13.9, 48.5]]],
            },
        }
    ],
}

FEED = {
    "agency.txt": "agency_id,agency_name,agency_url,agency_timezone\n"
    "1,RVD-Busverkehr,https://www.vvo-online.de,Europe/Berlin\n"
    "2,Regionalbus Ostbayern,https://www.bahn.de,Europe/Berlin\n"
    "3,FlixBus-de,https://flixbus.de,Europe/Berlin\n"
    "4,DB Regio,https://www.bahn.de,Europe/Berlin\n",
    # 360 and 398 of RVD; another agency's 360; a coach and a line nobody listed; a train.
    "routes.txt": "route_long_name,route_short_name,agency_id,route_type,route_id\n"
    ",360,1,3,r360\n,398,1,3,r398\n,360,2,3,x360\n,N60,3,201,flix\n,399,1,3,r399\n"
    ",RB,4,2,rail\n,6,2,700,cheb\n",
    "trips.txt": "route_id,service_id,trip_id\n"
    "r360,s1,t360\nr398,s2,t398\nx360,s3,tx\nflix,s1,tflix\nr399,s1,t399\nrail,s1,train\n"
    "cheb,s3,tcheb\n",
    "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
    "t360,10:40:00,10:40:00,de:alt:1,0\nt360,11:30:00,11:30:00,de:hbf,1\n"
    "t398,10:44:00,10:44:00,de:alt:2,0\nt398,11:30:00,11:30:00,cz:tep:1,1\n"
    "tx,10:00:00,10:00:00,de:cham,0\ntx,11:00:00,11:00:00,de:hbf,1\n"
    "tflix,10:00:00,10:00:00,de:hbf,0\ntflix,12:00:00,12:00:00,000000010319,1\n"
    "t399,10:00:00,10:00:00,de:alt:1,0\nt399,11:00:00,11:00:00,cz:tep:1,1\n"
    "train,10:00:00,10:00:00,de:hbf,0\ntrain,12:00:00,12:00:00,000000010319,1\n"
    "tcheb,10:00:00,10:00:00,de:wald,0\ntcheb,10:30:00,10:30:00,de:09377:11958,1\n",
    "stops.txt": "stop_name,parent_station,stop_id,stop_lat,stop_lon,location_type\n"
    "Altenberg Bahnhof,,de:alt,50.76,13.75,1\nAltenberg Bahnhof,de:alt,de:alt:1,50.76,13.75,0\n"
    "Altenberg Bahnhof,de:alt,de:alt:2,50.76,13.75,0\n"
    '"Dresden Hauptbahnhof, Bussteig",,de:hbf,51.04,13.73,0\n'
    "Teplice,cz:tep,cz:tep:1,50.64,13.82,0\nTeplice,,cz:tep,50.64,13.82,1\n"
    "Cham,,de:cham,49.2,12.6,0\nPraha Florenc,,000000010319,50.09,14.44,0\n"
    "Waldsassen,,de:wald,50.0,12.3,0\nEger Verkehrsterminal,,de:09377:11958,50.07,14.5,0\n",
    "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,"
    "start_date,end_date\ns1,1,1,1,1,1,0,0,20261214,20270113\n"
    "s2,1,1,1,1,1,0,0,20261214,20270113\ns3,1,1,1,1,1,0,0,20261214,20270113\n",
    "calendar_dates.txt": "service_id,date,exception_type\ns1,20261224,2\ns3,20261224,2\n",
    "feed_info.txt": "feed_publisher_name,feed_version\nDELFI e.V.,20261212\n",
    "attributions.txt": "attribution_id,organization_name,is_producer\n1,DELFI e.V,1\n",
}


def _write(path: Path, members: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in members.items():
            archive.writestr(name, text)
    return path


def _read(path: Path) -> dict[str, list[str]]:
    with zipfile.ZipFile(path) as archive:
        return {
            name: archive.read(name).decode("utf-8").splitlines()[1:] for name in archive.namelist()
        }


def _geodata(root: Path, *, runs: bool = True, cross_border: bool = True) -> Path:
    if runs:
        (root / delfi.RUNS_FILE).parent.mkdir(parents=True)
        (root / delfi.RUNS_FILE).write_text(RUNS, encoding="utf-8")
    if cross_border:
        (root / delfi.CROSS_BORDER_FILE).parent.mkdir(parents=True)
        (root / delfi.CROSS_BORDER_FILE).write_text(CROSS_BORDER, encoding="utf-8")
    (root / delfi.COUNTRIES_FILE).parent.mkdir(parents=True)
    with gzip.open(root / delfi.COUNTRIES_FILE, "wt", encoding="utf-8") as stream:
        json.dump(COUNTRIES, stream)
    return root


def _subset(tmp_path: Path, feed: dict[str, str]) -> tuple[dict[str, dict[str, int]], Path, Path]:
    geodata = _geodata(tmp_path / "geodata")
    through, crossing = tmp_path / "through.zip", tmp_path / "crossing.zip"
    counts = delfi.subset(
        _write(tmp_path / "full.zip", feed),
        through,
        crossing,
        delfi.foreign_lines(geodata / delfi.RUNS_FILE),
        delfi.cross_border(geodata / delfi.CROSS_BORDER_FILE),
        delfi.czechia(geodata / delfi.COUNTRIES_FILE),
    )
    return counts, through, crossing


def test_the_through_run_subset_keeps_only_the_named_agencys_line(tmp_path: Path) -> None:
    counts, through, _ = _subset(tmp_path, FEED)

    out = _read(through)
    assert out["routes.txt"] == [",360,1,3,r360"]
    assert out["trips.txt"] == ["r360,s1,t360"]
    assert [line.split(",")[0] for line in out["stop_times.txt"]] == ["t360", "t360"]
    # The used stops, their parent station, quoted where a field needs it.
    assert out["stops.txt"] == [
        "Altenberg Bahnhof,,de:alt,50.76,13.75,1",
        "Altenberg Bahnhof,de:alt,de:alt:1,50.76,13.75,0",
        '"Dresden Hauptbahnhof, Bussteig",,de:hbf,51.04,13.73,0',
    ]
    assert out["agency.txt"] == ["1,RVD-Busverkehr,https://www.vvo-online.de,Europe/Berlin"]
    assert out["calendar_dates.txt"] == ["s1,20261224,2"]
    assert out["attributions.txt"] == FEED["attributions.txt"].splitlines()[1:]
    assert counts["through_runs"]["stop_times.txt"] == 2


def test_the_cross_border_subset_keeps_buses_calling_in_czechia(tmp_path: Path) -> None:
    _, _, crossing = _subset(tmp_path, FEED)

    out = _read(crossing)
    # The 398 calls at a Czech DHID; Cheb's terminal is Czech by position, its DHID German.
    # Not taken: the listed 360 (Germany only), the coach, the unlisted 399, the train.
    assert [line.split(",")[2] for line in out["trips.txt"]] == ["t398", "tcheb"]
    # Line 6 under the number the reviewed line names.
    assert out["routes.txt"] == [",398,1,3,r398", ",x6,2,700,cheb"]
    assert sorted(line.split(",")[2] for line in out["stops.txt"]) == [
        "cz:tep",
        "cz:tep:1",
        "de:09377:11958",
        "de:alt",
        "de:alt:2",
        "de:wald",
    ]
    # RVD under the operator the reviewed line names.
    assert out["agency.txt"] == [
        '1,"České dráhy, a.s.",https://www.vvo-online.de,Europe/Berlin',
        "2,Regionalbus Ostbayern,https://www.bahn.de,Europe/Berlin",
    ]


def test_a_stop_without_a_czech_dhid_is_czech_only_deep_inside(tmp_path: Path) -> None:
    inner = delfi.czechia(_geodata(tmp_path, runs=False, cross_border=False) / delfi.COUNTRIES_FILE)
    header = ["stop_id", "stop_lat", "stop_lon", "parent_station"]
    stops = {
        # 1 km inside the box: within the margin, the DHID decides.
        "de:near": ["de:near", "50.991", "14.0", ""],
        "cz:near": ["cz:near", "50.991", "14.0", ""],
        "cz_55206:1": ["cz_55206:1", "50.991", "14.0", ""],
        "near": ["near", "50.991", "14.0", "cz:parent"],
        # 10 km inside: Czech whatever the ID.
        "de:deep": ["de:deep", "50.91", "14.0", ""],
        "outside": ["outside", "51.2", "14.0", ""],
    }
    assert delfi.czech_stops(stops, header, inner) == {"cz:near", "cz_55206:1", "near", "de:deep"}


def test_stop_times_not_grouped_by_trip_are_read_twice(tmp_path: Path) -> None:
    feed = dict(FEED)
    rows = FEED["stop_times.txt"].splitlines(keepends=True)
    # The 398's Czech call comes after another trip's rows.
    feed["stop_times.txt"] = "".join([rows[0], rows[3], rows[1], rows[2], *rows[5:], rows[4]])
    _, _, crossing = _subset(tmp_path, feed)

    out = _read(crossing)
    assert [line.split(",")[0] for line in out["stop_times.txt"]] == [
        "t398",
        "tcheb",
        "tcheb",
        "t398",
    ]


def test_a_feed_without_the_through_run_line_fails(tmp_path: Path) -> None:
    feed = dict(FEED)
    feed["routes.txt"] = FEED["routes.txt"].replace(",360,1,3,r360", ",361,1,3,r360")
    with pytest.raises(PipelineError, match="no trip of the through-run lines"):
        _subset(tmp_path, feed)


def test_a_reviewed_line_states_its_reason_once(tmp_path: Path) -> None:
    path = tmp_path / "cross-border.toml"
    path.write_text('[[line]]\nagency = "Bus"\nroute = "599"\n', encoding="utf-8")
    with pytest.raises(PipelineError, match="reason"):
        delfi.cross_border(path)
    entry = '[[line]]\nagency = "Bus"\nroute = "599"\nreason = "x"\n'
    path.write_text(entry * 2, encoding="utf-8")
    with pytest.raises(PipelineError, match="twice"):
        delfi.cross_border(path)
    path.write_text(entry + 'operator = "A"\n' + entry.replace("599", "600"), encoding="utf-8")
    with pytest.raises(PipelineError, match="different operators"):
        delfi.cross_border(path)


def _download(url: str, destination: Path, name: str, _reporter: object) -> DownloadRecord:
    destination.parent.mkdir(parents=True, exist_ok=True)
    _write(destination, FEED)
    return DownloadRecord(
        name=name,
        url=url,
        retrieved_at="2026-12-17T08:00:00+00:00",
        bytes=destination.stat().st_size,
        sha256="a" * 64,
        etag=None,
        last_modified=None,
    )


def test_fetch_describes_the_download_and_both_subsets(tmp_path: Path) -> None:
    geodata = _geodata(tmp_path / "geodata")

    subsets = delfi.fetch(geodata, tmp_path / "delfi", None, _download)

    assert subsets is not None
    assert subsets.through_runs is not None and subsets.through_runs.is_file()
    assert subsets.cross_border is not None and subsets.cross_border.is_file()
    record = json.loads(subsets.descriptor.read_text(encoding="utf-8"))
    assert record["source_id"] == "delfi-gtfs"
    assert record["source_uri"] == delfi.DELFI_URL
    assert record["payload_sha256"] == "a" * 64
    assert record["subsets"]["through_runs"]["lines"] == [["RVD-Busverkehr", "360"]]
    assert record["subsets"]["cross_border"]["lines"] == [
        ["RVD-Busverkehr", "398"],
        ["Regionalbus Ostbayern", "360"],
        ["Regionalbus Ostbayern", "6"],
    ]
    assert record["subsets"]["cross_border"]["rows"]["trips.txt"] == 2


def test_fetch_takes_only_what_the_geodata_asks_for(tmp_path: Path) -> None:
    only_runs = delfi.fetch(
        _geodata(tmp_path / "a", cross_border=False), tmp_path / "out-a", None, _download
    )
    assert only_runs is not None and only_runs.cross_border is None
    neither = _geodata(tmp_path / "b", runs=False, cross_border=False)
    assert delfi.fetch(neither, tmp_path / "out-b", None, _download) is None
    assert not (tmp_path / "out-b").exists()
    # A cross-border file listing no line asks for nothing.
    unlisted = _geodata(tmp_path / "c", runs=False, cross_border=False)
    (unlisted / delfi.CROSS_BORDER_FILE).parent.mkdir(parents=True)
    (unlisted / delfi.CROSS_BORDER_FILE).write_text("# none yet\n", encoding="utf-8")
    assert delfi.fetch(unlisted, tmp_path / "out-c", None, _download) is None
