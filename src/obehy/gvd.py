"""Czech timetable year (GVD) boundaries in Europe/Prague."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

PRAGUE = ZoneInfo("Europe/Prague")
# Within this many days before the cutover, a build also covers the start of the next GVD.
BRIDGE_WINDOW_DAYS = 7
# How many days of the next GVD a bridged build covers.
BRIDGE_EXTEND_DAYS = 7


def second_sunday(year: int) -> date:
    """Return the second Sunday of December, the first day of the next GVD."""
    value = date(year, 12, 1)
    return value + timedelta(days=(6 - value.weekday()) % 7 + 7)


def prague_today(now: datetime | None = None) -> date:
    return (now or datetime.now(PRAGUE)).astimezone(PRAGUE).date()


def automatic_timetable_year(now: datetime | None = None) -> int:
    """Return the GVD year active in Europe/Prague at *now*."""
    today = prague_today(now)
    return today.year + 1 if today >= second_sunday(today.year) else today.year


def bridge_extend_days(now: datetime | None = None) -> int:
    """Days of the next GVD a build at *now* covers besides the current one.

    `BRIDGE_EXTEND_DAYS` while the cutover is at most `BRIDGE_WINDOW_DAYS` Prague days away,
    otherwise 0. From the cutover day on, the build covers the new GVD only.
    """

    today = prague_today(now)
    remaining = (second_sunday(today.year) - today).days
    return BRIDGE_EXTEND_DAYS if 0 < remaining <= BRIDGE_WINDOW_DAYS else 0


def resolve_timetable_year(value: int | Literal["auto"], now: datetime | None = None) -> int:
    return automatic_timetable_year(now) if value == "auto" else value
