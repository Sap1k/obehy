from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest

from obehy import curated_jdf, through_runs
from obehy.pipeline.download import DownloadRecord
from obehy.pipeline.errors import PipelineError

RUNS = """
[[run]]
id = "001398-360"
line = "001398"
join = "Altenberg,Bahnhof"
[run.foreign]
agency = "Verkehrsverbund Oberelbe"
route = "360"
join = "Altenberg Bahnhof"
country = "DE"
"""

FEED = {
    "agency.txt": "agency_id,agency_name,agency_url,agency_timezone\n"
    "13,Verkehrsverbund Oberelbe,https://www.bahn.de,Europe/Berlin\n"
    "14,Regionalbus Ostbayern,https://www.bahn.de,Europe/Berlin\n",
    # 360 of another agency and 398 of the named one are not the run's line.
    "routes.txt": "route_long_name,route_short_name,agency_id,route_type,route_id\n"
    ",360,13,3,bfc\n,398,13,3,386\n,360,14,3,x\n",
    "trips.txt": "route_id,service_id,trip_id\nbfc,s1,t1\n386,s2,t2\nx,s3,t3\n",
    "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
    "t1,10:40:00,10:40:00,alt,0\nt1,11:30:00,11:30:00,hbf,1\n"
    "t2,10:44:00,10:44:00,alt2,0\nt2,11:30:00,11:30:00,tep,1\n"
    "t3,10:00:00,10:00:00,cham,0\nt3,11:00:00,11:00:00,hbf,1\n",
    "stops.txt": "stop_name,parent_station,stop_id,stop_lat,stop_lon,location_type\n"
    "Altenberg Bahnhof,,altp,50.76,13.75,1\nAltenberg Bahnhof,altp,alt,50.76,13.75,0\n"
    "Altenberg Bahnhof,altp,alt2,50.76,13.75,0\n"
    '"Dresden Hauptbahnhof, Bussteig",,hbf,51.04,13.73,0\n'
    "Teplice,,tep,50.64,13.82,0\nCham,,cham,49.2,12.6,0\n",
    "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,"
    "start_date,end_date\ns1,1,1,1,1,1,0,0,20261214,20270113\n"
    "s2,1,1,1,1,1,0,0,20261214,20270113\ns3,1,1,1,1,1,0,0,20261214,20270113\n",
    "calendar_dates.txt": "service_id,date,exception_type\ns1,20261224,2\ns3,20261224,2\n",
    "feed_info.txt": "feed_publisher_name,feed_version\ngtfs.de,latest-free-20261214\n",
    "attributions.txt": "attribution_id,organization_name,is_producer\n1,DELFI e.V,1\n",
}


def _write(path: Path, members: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in members.items():
            archive.writestr(name, text)
    return path


def _read(path: Path) -> dict[str, str]:
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name).decode("utf-8") for name in archive.namelist()}


def test_the_subset_keeps_only_the_named_agencys_line(tmp_path: Path) -> None:
    runs = tmp_path / "runs.toml"
    runs.write_text(RUNS, encoding="utf-8")
    lines = through_runs.foreign_lines(runs)
    assert lines == {("Verkehrsverbund Oberelbe", "360")}

    counts = through_runs.subset(_write(tmp_path / "full.zip", FEED), tmp_path / "out.zip", lines)

    out = _read(tmp_path / "out.zip")
    assert out["routes.txt"].splitlines()[1:] == [",360,13,3,bfc"]
    assert out["trips.txt"].splitlines()[1:] == ["bfc,s1,t1"]
    assert [line.split(",")[0] for line in out["stop_times.txt"].splitlines()[1:]] == ["t1", "t1"]
    # The used stops, their parent station, quoting kept as written.
    assert out["stops.txt"].splitlines()[1:] == [
        "Altenberg Bahnhof,,altp,50.76,13.75,1",
        "Altenberg Bahnhof,altp,alt,50.76,13.75,0",
        '"Dresden Hauptbahnhof, Bussteig",,hbf,51.04,13.73,0',
    ]
    assert out["calendar_dates.txt"].splitlines()[1:] == ["s1,20261224,2"]
    assert out["attributions.txt"] == FEED["attributions.txt"]
    assert out["feed_info.txt"] == FEED["feed_info.txt"]
    assert counts["stop_times.txt"] == 2


def test_a_feed_without_the_line_fails(tmp_path: Path) -> None:
    feed = _write(tmp_path / "full.zip", FEED)
    with pytest.raises(PipelineError, match="no trip"):
        through_runs.subset(feed, tmp_path / "out.zip", {("Verkehrsverbund Oberelbe", "999")})


def test_fetch_describes_the_download_and_the_subset(tmp_path: Path) -> None:
    runs = tmp_path / "runs.toml"
    runs.write_text(RUNS, encoding="utf-8")

    def download(url: str, destination: Path, name: str, _reporter: object) -> DownloadRecord:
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

    feed, descriptor = through_runs.fetch(runs, tmp_path / "delfi", None, download)

    record = json.loads(descriptor.read_text(encoding="utf-8"))
    assert record["source_id"] == "delfi-gtfs"
    assert record["source_uri"] == through_runs.DELFI_URL
    assert record["payload_sha256"] == "a" * 64
    assert record["subset_lines"] == [["Verkehrsverbund Oberelbe", "360"]]
    assert feed.is_file()


def _curated(geodata: Path, licence: str) -> None:
    batch = geodata / curated_jdf.CURATED_DIRECTORY / licence
    batch.mkdir(parents=True)
    (batch / "Linky.txt").write_text(f'"{licence}","Teplice-Dubí","99000001";\n', "utf-8")
    (batch / "Zastavky.txt").write_text('"1","Dubí","","žel.st.","","CZ";\n', "utf-8")


def _export(path: Path, licences: list[str]) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        for index, licence in enumerate(licences):
            batch = io.BytesIO()
            with zipfile.ZipFile(batch, "w") as inner:
                inner.writestr("Linky.txt", f'"{licence}","Linka","1";\r\n'.encode("cp1250"))
            archive.writestr(f"JDF/{index}.zip", batch.getvalue())
    return path


def test_curated_batches_are_packed_as_cis_writes_them(tmp_path: Path) -> None:
    geodata = tmp_path / "geodata"
    _curated(geodata, "001398")
    export = _export(tmp_path / "JDF_VLD.zip", ["100001"])

    packed = curated_jdf.pack(geodata, tmp_path / "batches", [export])

    assert packed == tmp_path / "batches"
    with zipfile.ZipFile(tmp_path / "batches" / "curated-001398.zip") as archive:
        stops = archive.read("Zastavky.txt")
        assert sorted(archive.namelist()) == ["Linky.txt", "Zastavky.txt"]
    assert stops == '"1","Dubí","","žel.st.","","CZ";\r\n'.encode("cp1250")


def test_a_curated_batch_the_export_has_is_left_out(tmp_path: Path) -> None:
    geodata = tmp_path / "geodata"
    _curated(geodata, "001398")
    export = _export(tmp_path / "JDF_VLD.zip", ["001398"])

    assert curated_jdf.pack(geodata, tmp_path / "batches", [export]) is None
    assert curated_jdf.pack(tmp_path / "empty", tmp_path / "batches", [export]) is None
