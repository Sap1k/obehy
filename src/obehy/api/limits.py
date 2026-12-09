"""The API's versioned limits (`src/obehy/data/api/api-v1.toml`)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from obehy.api.params import BBox

LIMITS = Path(__file__).resolve().parents[1] / "data" / "api" / "api-v1.toml"


@dataclass(frozen=True, slots=True)
class Limits:
    version: str
    statement_timeout_s: int
    search_min_chars: int
    search_limit: int
    search_limit_max: int
    rank_just: float
    rank_whole: float
    rank_start: float
    rank_order: float
    rank_near: float
    rank_near_km: float
    stops_bbox_max_deg2: float
    stops_bbox_limit: int
    near_radius_m: int
    near_radius_max_m: int
    near_limit: int
    lookback_min: int
    departures_minutes: int
    departures_minutes_max: int
    departures_limit: int
    departures_limit_max: int
    board_stops_max: int
    board_via: int
    lines_search_limit: int
    lines_search_limit_max: int
    line_patterns: int
    history_max_days: int
    history_default_days: int
    passed_after_s: int
    early_max_min: int
    on_time_max_min: int
    late_max_min: int
    alerts_limit: int
    composition_fresh_s: int
    composition_retry_after_s: int
    enrich_legs_max: int
    debug_window_min: int
    debug_limit: int
    vehicle_max_age_s: int
    vehicles_grid: BBox
    vehicles_limit: int
    vehicles_search_limit: int
    vehicles_search_limit_max: int
    cache_realtime_s: int
    cache_static_s: int


def load_limits(path: Path = LIMITS) -> Limits:
    with path.open("rb") as stream:
        document = tomllib.load(stream)

    def table(name: str) -> dict[str, Any]:
        return cast(dict[str, Any], document[name])

    stops, departures, vehicles, cache = (
        table("stops"),
        table("departures"),
        table("vehicles"),
        table("cache"),
    )
    lines, history, debug = table("lines"), table("history"), table("debug")
    alerts, compositions, journeys = table("alerts"), table("compositions"), table("journeys")
    punctuality = table("punctuality")
    return Limits(
        version=str(document["api_version"]),
        statement_timeout_s=int(table("queries")["statement_timeout_s"]),
        search_min_chars=int(stops["search_min_chars"]),
        search_limit=int(stops["search_limit"]),
        search_limit_max=int(stops["search_limit_max"]),
        rank_just=float(stops["rank_just"]),
        rank_whole=float(stops["rank_whole"]),
        rank_start=float(stops["rank_start"]),
        rank_order=float(stops["rank_order"]),
        rank_near=float(stops["rank_near"]),
        rank_near_km=float(stops["rank_near_km"]),
        stops_bbox_max_deg2=float(stops["bbox_max_deg2"]),
        stops_bbox_limit=int(stops["bbox_limit"]),
        near_radius_m=int(stops["near_radius_m"]),
        near_radius_max_m=int(stops["near_radius_max_m"]),
        near_limit=int(stops["near_limit"]),
        lookback_min=int(departures["lookback_min"]),
        departures_minutes=int(departures["minutes"]),
        departures_minutes_max=int(departures["minutes_max"]),
        departures_limit=int(departures["limit"]),
        departures_limit_max=int(departures["limit_max"]),
        board_stops_max=int(departures["stops_max"]),
        board_via=int(departures["via"]),
        lines_search_limit=int(lines["search_limit"]),
        lines_search_limit_max=int(lines["search_limit_max"]),
        line_patterns=int(lines["patterns"]),
        history_max_days=int(history["max_days"]),
        history_default_days=int(history["default_days"]),
        passed_after_s=int(table("trips")["passed_after_s"]),
        early_max_min=int(punctuality["early_max_min"]),
        on_time_max_min=int(punctuality["on_time_max_min"]),
        late_max_min=int(punctuality["late_max_min"]),
        alerts_limit=int(alerts["limit"]),
        composition_fresh_s=int(compositions["fresh_s"]),
        composition_retry_after_s=int(compositions["retry_after_s"]),
        enrich_legs_max=int(journeys["enrich_legs_max"]),
        debug_window_min=int(debug["window_min"]),
        debug_limit=int(debug["limit"]),
        vehicle_max_age_s=int(vehicles["max_age_s"]),
        vehicles_grid=BBox(*(float(v) for v in vehicles["grid"])),
        vehicles_limit=int(vehicles["limit"]),
        vehicles_search_limit=int(vehicles["search_limit"]),
        vehicles_search_limit_max=int(vehicles["search_limit_max"]),
        cache_realtime_s=int(cache["realtime_s"]),
        cache_static_s=int(cache["static_s"]),
    )
