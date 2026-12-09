"""DÚK's stop nodes matched to our stops (`reference/duk_stops.py`)."""

from __future__ import annotations

from obehy.reference.duk_stops import Match, Node, Stop, match, read_nodes

_HERE = (50.5, 13.5)


def _north(metres: float) -> tuple[float, float]:
    return _HERE[0] + metres / 111_200, _HERE[1]


def _match(name: str, stops: list[Stop], stations: list[Stop] | None = None) -> Match:
    (found,) = match([Node("1", name, (_HERE,))], stops, stations or [])
    return found


def _stop(name: str, metres: float, number: int = 1) -> Stop:
    return Stop(f"jdf:stop:{number}", name, (_north(metres),))


def test_a_bare_name_is_a_station_first() -> None:
    station = Stop("czptt:stop:CZ:1", "Kounov", (_north(80),))
    bus = _stop("Kounov", 10)
    assert _match("Kounov", [bus], [station]).location_id == "czptt:stop:CZ:1"
    assert _match("Kounov,nám.", [_stop("Kounov,náměstí", 10)], [station]).how == "name"
    # A neighbour sharing only its suffix is another station.
    other = Stop("czptt:stop:CZ:2", "Chlumčany u Loun", (_north(400),))
    assert _match("Blšany u Loun", [], [other]).location_id == ""


def test_names_differ_by_abbreviation_and_the_closer_the_looser() -> None:
    assert _match("Ústí n.L.,hl.nádr.", [_stop("Ústí nad Labem,Hlavní nádraží", 10)]).location_id
    assert _match("Most,Alfa,škola", [_stop("Most,Alfa", 50)]).how == "similar"
    assert not _match("Most,Alfa,škola", [_stop("Most,Beta", 50)]).location_id
    assert not _match("Most,Alfa", [_stop("Most,Alfa", 2000)]).location_id


def test_two_equal_stops_and_a_mere_neighbour_are_the_reviewers() -> None:
    twins = [_stop("Most,Alfa", 10), _stop("Most,Alfa", 20, 2)]
    assert not _match("Most,Alfa", twins).location_id
    near = _match("Meziboří,radnice", [_stop("Litvínov,náměstí", 5)])
    assert (near.how, near.location_id, near.ours) == ("near", "", "Litvínov,náměstí")


def test_a_node_is_all_its_posts() -> None:
    post = (
        "<a:Stations.Member><a:Name>Most,Alfa</a:Name><a:Node>7</a:Node>"
        "<a:Latitude>{}</a:Latitude><a:Longitude>13.5</a:Longitude></a:Stations.Member>"
    )
    body = f'<r xmlns:a="x">{post.format(50.5)}{post.format(50.6)}{post.format(0)}</r>'
    assert read_nodes(body.encode()) == [Node("7", "Most,Alfa", ((50.5, 13.5), (50.6, 13.5)))]
