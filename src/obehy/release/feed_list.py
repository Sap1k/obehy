"""``obehy release feed-list``: the public list of the active release's feeds.

nginx serves each static feed under a stable name straight from ``releases/active``
(``deploy/nginx.conf``), so the URLs never change; this writes the page that lists them, with
sizes and the release they come from, as ``index.html`` and ``feeds.json``. The realtime sources
it names come from the connector manifests (`title`, `covers` and the channels' live feeds).

A static feed holding other publishers' timetables is CC BY; rail and the realtime feeds are CC0,
which waives Oběhy's own rights only. Each static feed names whom to credit, OpenStreetMap once
for them all; the feed's own `attributions.txt` has the full list (jrutil-rs `policy/publish.toml`).
"""

from __future__ import annotations

import html
import json
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo

from obehy.pipeline.files import atomic_output_path
from obehy.realtime_config import Source, load_sources


@dataclass(frozen=True)
class Licence:
    name: str
    url: str


CC0 = Licence("CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/")
CC_BY = Licence("CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/")


@dataclass(frozen=True)
class Credit:
    name: str
    url: str


PID = Credit("PID (ROPID)", "https://pid.cz/o-systemu/opendata/")
IDS_JMK = Credit("IDS JMK (KORDIS JMK)", "https://www.idsjmk.cz/")
DELFI = Credit("DELFI e.V.", "https://www.delfi.de/")
OSM = Credit("OpenStreetMap", "https://www.openstreetmap.org/copyright")


@dataclass(frozen=True)
class Feed:
    name: str  # the published file name, served next to the list
    source: str  # path inside the release directory
    title: str
    licence: Licence
    credits: tuple[Credit, ...] = ()  # whose data it holds besides the national exports and OSM


# The names the MOTIS node's /get-feeds/ directory used, so its URLs keep working when it points
# here.
STATIC_FEEDS = (
    Feed(
        "cz-jdf-gtfs.zip",
        "jdf/gtfs.zip",
        "Buses (JDF), national",
        licence=CC_BY,
        credits=(PID, IDS_JMK, DELFI),
    ),
    # Copied off before the overlay, but after the cross-border through runs from DELFI.
    Feed(
        "cz-jdf-filtered-gtfs.zip",
        "jdf-filtered/gtfs.zip",
        "Buses (JDF), filtered",
        licence=CC_BY,
        credits=(DELFI,),
    ),
    Feed("cz-czptt-gtfs.zip", "czptt/gtfs.zip", "Rail (CZPTT), national", licence=CC0),
)


@dataclass(frozen=True)
class RealtimeFeed:
    feed: str  # the core feed that writes it (a manifest's `feeds`)
    name: str
    title: str


REALTIME_FEEDS = (
    RealtimeFeed("jdf", "cz-jdf-gtfs-rt.pb", "Buses (JDF), GTFS-RT, updated every 10 s"),
    RealtimeFeed("czptt", "cz-czptt-gtfs-rt.pb", "Rail (CZPTT), GTFS-RT, updated every 10 s"),
)


def _built(completed_at: object) -> str:
    """The build time in Prague, as people read it; the raw value if it is not a timestamp."""

    try:
        when = datetime.fromisoformat(str(completed_at))
    except ValueError:
        return str(completed_at)
    local = when.astimezone(ZoneInfo("Europe/Prague"))
    return f"{local.day}. {local.month}. {local.year} {local:%H:%M}"


def _size(size: int) -> str:
    value = float(size)
    for unit in ("B", "kB", "MB", "GB"):
        if value < 1000 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1000
    raise AssertionError("unreachable")


def _realtime_sources(sources: Sequence[Source]) -> list[dict[str, Any]]:
    """The sources live on at least one feed, with the GTFS-RT files they feed."""

    files = {feed.feed: feed.name for feed in REALTIME_FEEDS}
    return [
        {
            "source": source.source,
            "name": source.title,
            "feeds": [files[feed] for feed in source.live_feeds],
            "covers": source.covers,
        }
        for source in sources
        if source.live_feeds
    ]


def feed_list(release_dir: Path, sources: Sequence[Source] | None = None) -> dict[str, Any]:
    release = cast(
        dict[str, Any], json.loads((release_dir / "release.json").read_text(encoding="utf-8"))
    )
    feeds: list[dict[str, Any]] = []
    for feed in STATIC_FEEDS:
        path = release_dir / feed.source
        if path.is_file():
            stat = path.stat()
            feeds.append(
                {
                    "name": feed.name,
                    "title": feed.title,
                    "size_bytes": stat.st_size,
                    "modified": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(
                        timespec="seconds"
                    ),
                    "licence": asdict(feed.licence),
                    "credits": [asdict(credit) for credit in feed.credits],
                }
            )
    feeds.extend(
        {"name": feed.name, "title": feed.title, "licence": asdict(CC0)} for feed in REALTIME_FEEDS
    )
    return {
        "run_id": release["run_id"],
        "completed_at": release.get("completed_at"),
        "credits": [asdict(OSM)],  # for every static feed, besides its own
        "feeds": feeds,
        "realtime_sources": _realtime_sources(load_sources() if sources is None else sources),
    }


def _link(target: dict[str, str]) -> str:
    return f'<a href="{html.escape(target["url"], quote=True)}">{html.escape(target["name"])}</a>'


def _credits(listing: dict[str, Any]) -> str:
    """Whom to credit, for each static feed that holds more than everyone's."""

    return "\n".join(
        "<li><strong>{name}</strong> ({licence}): {credits}</li>".format(
            name=html.escape(feed["name"]),
            licence=_link(feed["licence"]),
            credits=", ".join(_link(credit) for credit in feed["credits"]),
        )
        for feed in listing["feeds"]
        if feed.get("credits")
    )


def _html(listing: dict[str, Any]) -> str:
    rows = "\n".join(
        '<tr><td><a href="{href}">{name}</a></td><td>{title}</td>'
        "<td>{licence}</td><td>{size}</td></tr>".format(
            href=html.escape(feed["name"], quote=True),
            name=html.escape(feed["name"]),
            title=html.escape(feed["title"]),
            licence=_link(feed["licence"]),
            size=_size(feed["size_bytes"]) if "size_bytes" in feed else "live",
        )
        for feed in listing["feeds"]
    )
    sources = "\n".join(
        "<li><strong>{name}</strong> → {feeds}: {covers}</li>".format(
            name=html.escape(source["name"]),
            feeds=", ".join(
                f'<a href="{html.escape(feed, quote=True)}">{html.escape(feed)}</a>'
                for feed in source["feeds"]
            ),
            covers=html.escape(source["covers"]),
        )
        for source in listing["realtime_sources"]
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Oběhy feeds</title>
<style>
:root {{ color-scheme: light dark; font-family: system-ui, sans-serif; }}
body {{ max-width: 44rem; margin: 2rem auto; padding: 0 1rem; line-height: 1.5; }}
table {{ border-collapse: collapse; width: 100%; }}
td, th {{ padding: .35rem .6rem; border-bottom: 1px solid #8884; text-align: left; }}
td:last-child, th:last-child {{ text-align: right; white-space: nowrap; }}
small {{ opacity: .7; }}
h2 {{ font-size: 1.1rem; margin-top: 2rem; }}
</style>
</head>
<body>
<h1>Oběhy feeds</h1>
<p><small>Release {html.escape(listing["run_id"])}, built {
        html.escape(_built(listing["completed_at"]))
    }. File names stay the same across releases. Machine-readable:
<a href="feeds.json">feeds.json</a>.</small></p>
<table>
<thead><tr><th>File</th><th>Feed</th><th>Licence</th><th>Size</th></tr></thead>
<tbody>
{rows}
</tbody>
</table>
<h2>Attribution</h2>
<p>Oběhy merges and modifies the data it takes from the sources below. Credit them when you use a
feed, and Oběhy too when the feed is CC BY. CC0 waives Oběhy's own rights only; the sources' terms
still apply.</p>
<ul>
{_credits(listing)}
</ul>
<p>All static feeds also use {_link(asdict(OSM))} data. If you don't credit OpenStreetMap already,
you need to now.</p>
<h2>Realtime sources</h2>
<p>Most of these sources publish no licence. Oběhy, which processes their data, waives its own
rights to the realtime feeds under {_link(asdict(CC0))}; it cannot speak for the sources.</p>
<ul>
{sources}
</ul>
</body>
</html>
"""


def write_feed_list(release_dir: Path, out_dir: Path) -> dict[str, Any]:
    """Write ``index.html`` and ``feeds.json`` for the release into ``out_dir``."""

    listing = feed_list(release_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    with atomic_output_path(out_dir / "feeds.json") as path:
        path.write_text(json.dumps(listing, indent=2) + "\n", encoding="utf-8")
    with atomic_output_path(out_dir / "index.html") as path:
        path.write_text(_html(listing), encoding="utf-8")
    return listing
