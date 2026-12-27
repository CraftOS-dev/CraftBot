"""Schedules of other apps as CraftBot's recurring tasks.

A recurring task runs hourly, daily, weekly or monthly at one time. A schedule
that needs a few of them becomes a few tasks; one that cannot be expressed
stays behind, with the reason.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Mapping, Optional

from app.proactive.types import WEEKDAYS

Slot = Dict[str, Optional[str]]  # frequency, time, day

#: More tasks than this for one schedule would clutter the list.
MAX_SLOTS = 7

_DAY = 24 * 60
# cron counts from Sunday = 0 (7 is Sunday as well).
_CRON_DAYS = {name[:3]: (index + 1) % 7 for index, name in enumerate(WEEKDAYS)}


class NotRecurring(ValueError):
    """Why a schedule stays behind: "often" (more often than a recurring task
    can), "once", "event" (something starts it), "script" (it runs no
    instruction) or "unclear"."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _slot(frequency: str, hour: int, minute: int, day: Optional[str] = None) -> Slot:
    return {"frequency": frequency, "time": f"{hour:02d}:{minute:02d}", "day": day}


def _values(text: str, low: int, high: int, names: Mapping[str, int]) -> List[int]:
    """The values of one cron field: "*", "5", "1-5", "*/6", "mon,fri"."""

    def number(word: str) -> int:
        value = names[word] if word in names else int(word)
        if not low <= value <= high:
            raise NotRecurring("unclear")
        return value

    values = set()
    for part in text.lower().split(","):
        span, _, step = part.partition("/")
        first, dash, last = span.partition("-")
        if span in ("*", "?"):
            start, end = low, high
        else:
            start = number(first)
            end = number(last) if dash else (high if step else start)
        if end < start or (step and int(step) < 1):
            raise NotRecurring("unclear")
        values.update(range(start, end + 1, int(step) if step else 1))
    return sorted(values)


def cron_slots(expression: str) -> List[Slot]:
    fields = expression.split()
    if len(fields) == 6:  # with seconds
        fields = fields[1:]
    if len(fields) != 5:
        raise NotRecurring("unclear")
    try:
        minutes = _values(fields[0], 0, 59, {})
        hours = _values(fields[1], 0, 23, {})
        month_days = _values(fields[2], 1, 31, {})
        months = _values(fields[3], 1, 12, {})
        week_days = {day % 7 for day in _values(fields[4], 0, 7, _CRON_DAYS)}
    except (ValueError, KeyError) as exc:
        if isinstance(exc, NotRecurring):
            raise
        raise NotRecurring("unclear") from None
    if len(minutes) > 1:
        raise NotRecurring("often")
    every_month_day, every_week_day = len(month_days) == 31, len(week_days) == 7
    if len(months) != 12 or not (every_month_day or every_week_day):
        raise NotRecurring("unclear")
    minute = minutes[0]
    if len(hours) == 24 and every_month_day and every_week_day:
        return [_slot("hourly", 0, minute)]
    slots = []
    for hour in hours:
        if not every_month_day:
            slots += [_slot("monthly", hour, minute, str(day)) for day in month_days]
        elif not every_week_day:
            days = sorted((day - 1) % 7 for day in week_days)  # from Monday
            slots += [_slot("weekly", hour, minute, WEEKDAYS[day]) for day in days]
        else:
            slots.append(_slot("daily", hour, minute))
    if len(slots) > MAX_SLOTS:
        raise NotRecurring("often")
    return slots


def interval_slots(minutes: float, start: Optional[datetime]) -> List[Slot]:
    """Every so many minutes, counted from ``start`` (a local time)."""
    if minutes < 60:
        raise NotRecurring("often")
    hour, minute = (start.hour, start.minute) if start else (9, 0)
    if minutes == 60:
        return [_slot("hourly", 0, minute)]
    if minutes == 7 * _DAY:
        day = WEEKDAYS[start.weekday()] if start else WEEKDAYS[0]
        return [_slot("weekly", hour, minute, day)]
    runs = _DAY / minutes
    if runs != int(runs) or minutes % 60:
        raise NotRecurring("often" if minutes < _DAY else "unclear")
    if runs > MAX_SLOTS:
        raise NotRecurring("often")
    step = int(minutes) // 60
    hours = sorted((hour + step * index) % 24 for index in range(int(runs)))
    return [_slot("daily", at, minute) for at in hours]


def to_local(slots: List[Slot], zone: Optional[str], now: datetime) -> List[Slot]:
    """Slots of another time zone in this computer's."""
    if not zone:
        return slots
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        there = now.astimezone(ZoneInfo(zone)).utcoffset()
    except (ZoneInfoNotFoundError, ValueError):
        raise NotRecurring("unclear") from None
    shift = now.astimezone().utcoffset() - there
    if not shift:
        return slots
    moved = []
    for slot in slots:
        hour, minute = (int(part) for part in slot["time"].split(":"))
        at = timedelta(hours=hour, minutes=minute) + shift
        day = slot["day"]
        if at.days and slot["frequency"] == "weekly":
            day = WEEKDAYS[(WEEKDAYS.index(day) + at.days) % 7]
        elif at.days and slot["frequency"] == "monthly":
            raise NotRecurring("unclear")  # another day of the month
        moved.append(
            _slot(slot["frequency"], at.seconds // 3600, at.seconds % 3600 // 60, day)
        )
    return moved


def _time(value: Any) -> Optional[datetime]:
    """A stored moment (milliseconds or ISO text) as local time."""
    try:
        if isinstance(value, (int, float)) and value > 0:
            return datetime.fromtimestamp(value / 1000)
        if isinstance(value, str):
            moment = datetime.fromisoformat(value)
            return moment.astimezone().replace(tzinfo=None) if moment.tzinfo else moment
    except (ValueError, OverflowError, OSError):
        pass
    return None


def job_slots(job: Mapping[str, Any], now: datetime) -> List[Slot]:
    """When a job of another app runs. Raises NotRecurring."""
    schedule = job.get("schedule")
    if isinstance(schedule, str):
        schedule = {"kind": "cron", "expr": schedule}
    if not isinstance(schedule, dict):
        raise NotRecurring("unclear")
    kind = schedule.get("kind")
    if kind == "cron":
        expression = schedule.get("expr") or schedule.get("expression")
        zone = schedule.get("tz") or schedule.get("timezone") or job.get("timezone")
        return to_local(cron_slots(str(expression or "")), zone, now)
    if kind == "every" and isinstance(schedule.get("everyMs"), (int, float)):
        return interval_slots(
            schedule["everyMs"] / 60_000, _time(schedule.get("anchorMs"))
        )
    if kind == "interval" and isinstance(schedule.get("minutes"), (int, float)):
        return interval_slots(schedule["minutes"], _time(job.get("next_run_at")))
    if kind in ("at", "once"):
        raise NotRecurring("once")
    raise NotRecurring("event" if kind in ("event", "on-exit", "stream") else "unclear")
