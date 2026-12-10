"""Moment.js date formats, as Obsidian uses them.

Daily notes, periodic notes and the Templates plugin name files and fill
``{{date}}`` with Moment.js format strings (``YYYY-MM-DD``,
``gggg-[W]ww``, ``YYYY/MMMM/YYYY-MMM-DD`` ...). This renders those strings
for the English locale Obsidian ships by default: weeks start on Sunday
and week 1 holds January 1st (``w``/``ww``/``gggg``); ``W``/``WW``/``GGGG``
are ISO weeks.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Tuple, Union

MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
DAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")

# Longest token first at each position; ``[...]`` is literal text.
_TOKEN = re.compile(
    r"\[[^\]]*\]|YYYYYY|YYYY|YY|Y|Qo|Q|MMMM|MMM|MM|Mo|M|DDDD|DDDo|DDD|DD|Do|D|"
    r"dddd|ddd|dd|do|d|E|e|wo|ww|w|Wo|WW|W|gggg|gg|GGGG|GG|HH|H|hh|h|kk|k|"
    r"mm|m|ss|s|SSS|SS|S|A|a|X|x|ZZ|Z"
)

# English locale: week starts Sunday (dow 0), week 1 contains Jan 1 (doy 6).
LOCALE_DOW, LOCALE_DOY = 0, 6
ISO_DOW, ISO_DOY = 1, 4


def ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _js_day(d: date) -> int:
    """0 = Sunday, as JavaScript's getDay()."""
    return (d.weekday() + 1) % 7


def _first_week_offset(year: int, dow: int, doy: int) -> int:
    fwd = 7 + dow - doy
    fwdlw = (7 + _js_day(date(year, 1, fwd)) - dow) % 7
    return -fwdlw + fwd - 1


def _days_in_year(year: int) -> int:
    return 366 if (year % 4 == 0 and year % 100 != 0) or year % 400 == 0 else 365


def _weeks_in_year(year: int, dow: int, doy: int) -> int:
    offset = _first_week_offset(year, dow, doy)
    nxt = _first_week_offset(year + 1, dow, doy)
    return (_days_in_year(year) - offset + nxt) // 7


def week_of_year(
    d: date, dow: int = LOCALE_DOW, doy: int = LOCALE_DOY
) -> Tuple[int, int]:
    """(week, week-year), Moment's weekOfYear."""
    offset = _first_week_offset(d.year, dow, doy)
    week = (d.timetuple().tm_yday - offset - 1) // 7 + 1
    if week < 1:
        year = d.year - 1
        return week + _weeks_in_year(year, dow, doy), year
    total = _weeks_in_year(d.year, dow, doy)
    if week > total:
        return week - total, d.year + 1
    return week, d.year


def start_of_week(d: date, dow: int = LOCALE_DOW) -> date:
    return d - timedelta(days=(_js_day(d) - dow) % 7)


def _as_datetime(value: Union[date, datetime]) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime(value.year, value.month, value.day)


def _offset(dt: datetime, colon: bool) -> str:
    aware = dt if dt.tzinfo else dt.astimezone()
    delta = aware.utcoffset() or timedelta(0)
    minutes = int(delta.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    hours, mins = divmod(abs(minutes), 60)
    return f"{sign}{hours:02d}:{mins:02d}" if colon else f"{sign}{hours:02d}{mins:02d}"


def _render(token: str, dt: datetime) -> str:
    d = dt.date()
    if token.startswith("["):
        return token[1:-1]
    if token == "YYYYYY":
        return f"{dt.year:+07d}" if dt.year > 9999 else f"{dt.year:06d}"
    if token == "YYYY":
        return f"{dt.year:04d}"
    if token == "YY":
        return f"{dt.year % 100:02d}"
    if token == "Y":
        return str(dt.year)
    if token in ("Q", "Qo"):
        q = (dt.month - 1) // 3 + 1
        return ordinal(q) if token == "Qo" else str(q)
    if token == "MMMM":
        return MONTHS[dt.month - 1]
    if token == "MMM":
        return MONTHS[dt.month - 1][:3]
    if token == "MM":
        return f"{dt.month:02d}"
    if token == "Mo":
        return ordinal(dt.month)
    if token == "M":
        return str(dt.month)
    yday = d.timetuple().tm_yday
    if token == "DDDD":
        return f"{yday:03d}"
    if token == "DDDo":
        return ordinal(yday)
    if token == "DDD":
        return str(yday)
    if token == "DD":
        return f"{dt.day:02d}"
    if token == "Do":
        return ordinal(dt.day)
    if token == "D":
        return str(dt.day)
    wd = _js_day(d)
    if token == "dddd":
        return DAYS[wd]
    if token == "ddd":
        return DAYS[wd][:3]
    if token == "dd":
        return DAYS[wd][:2]
    if token == "do":
        return ordinal(wd)
    if token in ("d", "e"):
        return str(wd)
    if token == "E":
        return str(d.isoweekday())
    if token in ("w", "ww", "wo", "gggg", "gg"):
        week, year = week_of_year(d)
        return {
            "w": str(week),
            "ww": f"{week:02d}",
            "wo": ordinal(week),
            "gggg": f"{year:04d}",
            "gg": f"{year % 100:02d}",
        }[token]
    if token in ("W", "WW", "Wo", "GGGG", "GG"):
        week, year = week_of_year(d, ISO_DOW, ISO_DOY)
        return {
            "W": str(week),
            "WW": f"{week:02d}",
            "Wo": ordinal(week),
            "GGGG": f"{year:04d}",
            "GG": f"{year % 100:02d}",
        }[token]
    if token == "HH":
        return f"{dt.hour:02d}"
    if token == "H":
        return str(dt.hour)
    hour12 = dt.hour % 12 or 12
    if token == "hh":
        return f"{hour12:02d}"
    if token == "h":
        return str(hour12)
    if token == "kk":
        return f"{dt.hour or 24:02d}"
    if token == "k":
        return str(dt.hour or 24)
    if token == "mm":
        return f"{dt.minute:02d}"
    if token == "m":
        return str(dt.minute)
    if token == "ss":
        return f"{dt.second:02d}"
    if token == "s":
        return str(dt.second)
    if token in ("SSS", "SS", "S"):
        return f"{dt.microsecond // 1000:03d}"[: len(token)]
    if token == "A":
        return "AM" if dt.hour < 12 else "PM"
    if token == "a":
        return "am" if dt.hour < 12 else "pm"
    stamp = (dt if dt.tzinfo else dt.astimezone()).astimezone(timezone.utc).timestamp()
    if token == "X":
        return str(int(stamp))
    if token == "x":
        return str(int(stamp * 1000))
    if token == "ZZ":
        return _offset(dt, colon=False)
    if token == "Z":
        return _offset(dt, colon=True)
    return token


def format_moment(value: Union[date, datetime], fmt: str) -> str:
    """Render a Moment.js format string."""
    dt = _as_datetime(value)
    return _TOKEN.sub(lambda m: _render(m.group(0), dt), fmt or "")
