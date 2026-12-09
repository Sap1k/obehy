"""DÚK's stop nodes matched to our stops (`obehy ref match-duk-stops`), for the alerts that name
them (docs/sources/duk.md). The result, `data/realtime/duk-stops.csv`, is reviewed and shipped;
the realtime worker reads its first two columns.

    node,location_id,how,distance_m,name,ours

- A name without a comma is a railway station's, looked for among those first: a bare `Kounov`
  is also near a bus stop's name. Bus stops are found by distance (any of the node's posts to
  any of ours) and name, the closer the looser; the names differ by abbreviation (`n.L.`,
  `nám.`, `žel.st.`).
- `how` is `rail`, `name`, `similar` (a looser name, to be looked at), `near` (nothing else
  around, the name different: to be decided, so without a location) or empty (no match).
- `manual` rows are the reviewer's: kept as they are by the next run, with a location or none."""

from __future__ import annotations

import argparse
import csv
import math
import re
import sys
import unicodedata
import urllib.request
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from xml.etree import ElementTree

import pyarrow.parquet as parquet

SHIPPED = Path(__file__).resolve().parents[1] / "data" / "realtime" / "duk-stops.csv"
COLUMNS = ("node", "location_id", "how", "distance_m", "name", "ours")
MANUAL = "manual"

_URL = "http://provoz.kr-ustecky.cz:7500/Open/Stations"
_HEADERS = {
    "content-type": "text/xml; charset=utf-8",
    "soapaction": '"http://tempuri.org/IStations/GetStations"',
}
_BODY = (
    b'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
    b'<GetStations xmlns="http://tempuri.org/"/></s:Body></s:Envelope>'
)

Point = tuple[float, float]

_SYNONYMS = (
    (r"\bhl\.?\s*n(adr|\.)\.?", "hlavni nadrazi"),
    (r"\bzel\.?\s*st\.?", "zeleznicni stanice"),
    (r"\baut\.?\s*(nadr|st)\w*\.?", "autobusove nadrazi"),
    (r"\baut\.?n\b\.?", "autobusove nadrazi"),
    (r"\bnadr\.", "nadrazi"),
    (r"\bnam\.", "namesti"),
    (r"\brozc\.?\s*1\.0", "rozcesti"),
    (r"\bobu\b|\bou\b", "obecni urad"),
    (r"\bnem\.", "nemocnice"),
    (r"\b(cs|csl)\.", "ceskoslovenske "),
    (r"(\d)\.", r"\1 "),
)
_FILLER = frozenset({"u", "v", "na", "ve", "nad", "pod", "k"})


@dataclass(frozen=True, slots=True)
class Node:
    """A stop of TMD's, at its posts with coordinates."""

    node: str
    name: str
    posts: tuple[Point, ...]


@dataclass(frozen=True, slots=True)
class Stop:
    """A stop place of ours, at its own point and its posts'."""

    location_id: str
    name: str
    points: tuple[Point, ...]


@dataclass(frozen=True, slots=True)
class Match:
    node: str
    location_id: str
    how: str
    distance_m: str
    name: str
    ours: str


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def _words(name: str) -> tuple[str, ...]:
    text = _fold(name)
    for pattern, replacement in _SYNONYMS:
        text = re.sub(pattern, replacement, text)
    return tuple(w for w in re.findall(r"[a-z0-9]+", text) if w not in _FILLER)


def _same_word(a: str, b: str) -> bool:
    """Equal, one abbreviating the other, or differing in the ending."""

    abbreviates = min(len(a), len(b)) >= 2 and (a.startswith(b) or b.startswith(a))
    return a == b or abbreviates or (min(len(a), len(b)) >= 5 and a[:-2] == b[:-2])


def similarity(a: tuple[str, ...], b: tuple[str, ...]) -> float:
    """The share of both names' words that have a counterpart: 0 to 1."""

    if not a or not b:
        return 0.0
    left = list(b)
    for word in a:
        found = next((w for w in left if _same_word(word, w)), None)
        if found is not None:
            left.remove(found)
    return 2 * (len(b) - len(left)) / (len(a) + len(b))


def _distance(a: Point, b: Point) -> float:
    east = (a[1] - b[1]) * math.cos(math.radians(a[0]))
    return 111_200 * math.hypot(a[0] - b[0], east)


def _apart(a: Iterable[Point], b: Iterable[Point]) -> float:
    others = tuple(b)
    return min((_distance(p, q) for p in a for q in others), default=math.inf)


def read_nodes(body: bytes) -> list[Node]:
    """The nodes of a GetStations answer, whose entries are posts."""

    names: dict[str, str] = {}
    posts: dict[str, list[Point]] = defaultdict(list)
    for element in ElementTree.fromstring(body).iter():
        if not element.tag.endswith("}Stations.Member"):
            continue
        field = {c.tag.rpartition("}")[2]: (c.text or "").strip() for c in element}
        node = field["Node"]
        names.setdefault(node, field.get("Name", ""))
        point = float(field.get("Latitude") or 0), float(field.get("Longitude") or 0)
        if point[0] > 1:
            posts[node].append(point)
    if not names:
        raise ValueError("GetStations: no stations")
    return [Node(n, names[n], tuple(posts[n])) for n in sorted(names, key=int)]


def read_stops(release: Path, feed: str) -> list[Stop]:
    """The stop places of a release's `jdf` or `czptt` package."""

    path = release / feed / "serving" / "location.parquet"
    columns = ["location_id", "parent_location_id", "name", "latitude", "longitude"]
    table = parquet.ParquetFile(path).read(columns)  # pyright: ignore[reportUnknownMemberType]
    rows = table.to_pylist()
    points: dict[str, list[Point]] = defaultdict(list)
    for row in rows:
        if row["latitude"] is not None:
            place = row["parent_location_id"] or row["location_id"]
            points[place].append((row["latitude"], row["longitude"]))
    return [
        Stop(row["location_id"], row["name"], tuple(points[row["location_id"]]))
        for row in rows
        if row["parent_location_id"] is None and row["location_id"].startswith(f"{feed}:stop:")
    ]


class _Places:
    """Stop places by grid cell and by name."""

    def __init__(self, stops: Iterable[Stop]) -> None:
        self.cells: dict[tuple[int, int], set[Stop]] = defaultdict(set)
        self.named: dict[tuple[str, ...], list[Stop]] = defaultdict(list)
        self.words: dict[str, tuple[str, ...]] = {}
        for stop in stops:
            self.words[stop.location_id] = _words(stop.name)
            self.named[self.words[stop.location_id]].append(stop)
            for lat, lon in stop.points:
                self.cells[int(lat * 100), int(lon * 100)].add(stop)

    def around(self, node: Node) -> list[tuple[float, float, Stop]]:
        """The stops within a few kilometres: name similarity and distance, best name first."""

        words = _words(node.name)
        found = {
            stop
            for lat, lon in node.posts
            for i in range(-2, 3)
            for j in range(-2, 3)
            for stop in self.cells.get((int(lat * 100) + i, int(lon * 100) + j), ())
        }
        rated = [
            (similarity(words, self.words[s.location_id]), _apart(node.posts, s.points), s)
            for s in found
        ]
        return sorted(rated, key=lambda r: (-r[0], r[1], r[2].location_id))


def _station_words(name: str) -> str:
    text = re.sub(r"\b(zastavka|zast|zst|nadrazi|st|gr)\b", "", _fold(name))
    return re.sub(r"[^a-z0-9]", "", text)


def _matched(node: Node, stop: Stop, how: str, distance: float) -> Match:
    metres = "" if math.isinf(distance) else str(round(distance))
    return Match(node.node, stop.location_id, how, metres, node.name, stop.name)


def _station(node: Node, stations: _Places, named: dict[str, list[Stop]]) -> Match | None:
    if "," in node.name:
        return None
    first = _words(node.name)[:1]
    close = [
        r
        for r in stations.around(node)
        if r[0] >= 0.5 and r[1] < 600 and first == stations.words[r[2].location_id][:1]
    ]
    if close:
        _, distance, stop = min(close, key=lambda r: (r[1], r[2].location_id))
        return _matched(node, stop, "rail", distance)
    same = [
        (stop, _apart(node.posts, stop.points))
        for stop in named.get(_station_words(node.name), ())
        if not node.posts or not stop.points or _apart(node.posts, stop.points) < 3000
    ]
    return _matched(node, same[0][0], "rail", same[0][1]) if len(same) == 1 else None


def _bus_stop(node: Node, places: _Places) -> Match:
    none = Match(node.node, "", "", "", node.name, "")
    if not node.posts:
        same = places.named.get(_words(node.name), [])
        return _matched(node, same[0], "name", math.inf) if len(same) == 1 else none
    around = places.around(node)
    good = [
        (score, distance, stop)
        for score, distance, stop in around
        if distance < (1500 if score >= 0.99 else 300 if score >= 0.75 else 60) and score >= 0.5
    ]
    if good:
        score, distance, stop = good[0]
        tie = len(good) > 1 and score - good[1][0] < 0.01 and good[1][1] - distance < 30
        if not tie:
            return _matched(node, stop, "name" if score >= 0.99 else "similar", distance)
        return none
    nearest = sorted(around, key=lambda r: r[1])
    if nearest and nearest[0][1] < 40 and (len(nearest) == 1 or nearest[1][1] > 120):
        found = _matched(node, nearest[0][2], "near", nearest[0][1])
        return Match(found.node, "", "near", found.distance_m, found.name, found.ours)
    return none


def match(
    nodes: Iterable[Node], bus_stops: Iterable[Stop], stations: Iterable[Stop]
) -> list[Match]:
    rail = list(stations)
    named: dict[str, list[Stop]] = defaultdict(list)
    for stop in rail:
        named[_station_words(stop.name)].append(stop)
    rail_places, places = _Places(rail), _Places(bus_stops)
    return [_station(n, rail_places, named) or _bus_stop(n, places) for n in nodes]


def read(path: Path) -> list[Match]:
    with path.open(encoding="utf-8", newline="") as source:
        return [Match(**{c: row[c] for c in COLUMNS}) for row in csv.DictReader(source)]


def write(path: Path, rows: Iterable[Match]) -> None:
    with path.open("w", encoding="utf-8", newline="") as target:
        writer = csv.writer(target, lineterminator="\n")
        writer.writerow(COLUMNS)
        for row in rows:
            writer.writerow([getattr(row, c) for c in COLUMNS])


def _fetch() -> bytes:
    request = urllib.request.Request(_URL, data=_BODY, headers=_HEADERS, method="POST")
    with urllib.request.urlopen(request, timeout=60) as response:
        return cast(bytes, response.read())


def run(args: argparse.Namespace) -> int:
    release, output = cast(Path, args.release), cast(Path, args.output)
    saved = cast(Path | None, args.stations)
    try:
        nodes = read_nodes(saved.read_bytes() if saved else _fetch())
        rows = match(nodes, read_stops(release, "jdf"), read_stops(release, "czptt"))
        kept = {r.node: r for r in read(output) if r.how == MANUAL} if output.exists() else {}
        rows = [kept.get(r.node, r) for r in rows]
        write(output, rows)
    except (OSError, ValueError, ElementTree.ParseError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    counts: dict[str, int] = defaultdict(int)
    for row in rows:
        counts[row.how or "unmatched"] += 1
    shown = ", ".join(f"{how} {n}" for how, n in sorted(counts.items()))
    print(f"{len(rows)} nodes, {sum(bool(r.location_id) for r in rows)} matched: {shown}")
    return 0
