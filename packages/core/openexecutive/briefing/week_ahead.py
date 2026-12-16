"""The week-ahead block of the Monday brief on weekly summaries.

An owner on weekly summaries (``briefing.summary_rhythm``) gets no daily
brief, so Monday's brief covers the whole week: the meetings on their
calendar day by day and what they owe that is due this week. This module
reads the week's calendar and renders that block; the morning brief adds it
to the context the model reads, in the user turn (never a cached system
block), with the line that tells the model this brief covers the week.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

logger = logging.getLogger(__name__)

DAYS = 7
# The most meetings listed for one day, and for the week.
_PER_DAY_MAX = 6
_WEEK_MAX = 30

INSTRUCTION = (
    "THIS IS THE WEEK-AHEAD BRIEF. The reader chose weekly summaries: this is "
    "the only brief they get until Friday's wrap-up. Cover the whole week "
    "below, not only today: the meetings that matter (with what they need to "
    "bring), the deadlines and what they owe this week, follow-ups due, and "
    "the decisions waiting on them. Open with the first thing to do."
)


@dataclass(frozen=True)
class WeekCalendar:
    """The week's events, and the last day every calendar was read through:
    a read that filled its cap stopped there, so a later day is not known to
    be clear (None when no read was cut short)."""

    events: list[Any]
    cut_after: date | None = None


def _cut_day(events: list[Any] | None, cap: int, tz: tzinfo) -> date | None:
    """The last day reached by a read that came back full, or None."""
    if events is None or len(events) < cap:
        return None
    days = [e.start.astimezone(tz).date() for e in events if not e.all_day and e.start is not None]
    return max(days, default=None)


async def read_week_calendar(now: datetime, tz: tzinfo) -> WeekCalendar | None:
    """The principal's events from the start of today for ``DAYS`` days, or
    None when there is no calendar to read. Each calendar is read on its own
    so a busy one that stops early is known by its own last day. Never
    raises."""
    import asyncio

    from openexecutive.briefing import top_three

    cap = top_three.week_read_cap()
    try:
        found = await asyncio.gather(
            top_three._read_executive_calendar(now, tz, days=DAYS),
            top_three._read_own_calendar(now, tz, days=DAYS),
        )
    except Exception:
        logger.exception("week_ahead: calendar read failed")
        return None
    if all(events is None for events in found):
        return None
    cuts = [d for d in (_cut_day(events, cap, tz) for events in found) if d is not None]
    return WeekCalendar(
        events=top_three.merge_events(*(events or [] for events in found)),
        cut_after=min(cuts, default=None),
    )


def _day_label(day: date, today: date) -> str:
    if day == today:
        return f"{day:%A} (today)"
    return f"{day:%A} {day.day} {day:%B}"


def _event_line(event: Any, tz: tzinfo) -> str:
    title = " ".join(str(event.title or "(untitled)").split())[:80]
    start = event.start.astimezone(tz)
    when = f"{start:%H:%M}"
    if event.end is not None and event.end > event.start:
        when += f"–{event.end.astimezone(tz):%H:%M}"
    return f"- {when} {title}"


def render(
    events: list[Any] | None,
    due_soon: list[dict[str, Any]],
    *,
    now: datetime,
    tz: tzinfo,
    with_due: bool,
    cut_after: date | None = None,
) -> str:
    """The block: the instruction, the week's calendar by day (or a line
    that none could be read), and, with ``with_due``, what is due this week
    (a solo context lists that already). ``cut_after`` is the last day the
    calendar reads reached (``WeekCalendar.cut_after``): nothing after it is
    listed, and the block says the list stops there."""
    today = now.astimezone(tz).date()
    lines = [INSTRUCTION, "", "THE WEEK AHEAD"]
    if events is None:
        lines.append("Calendar: not connected, so no meetings are listed.")
    else:
        timed = sorted(
            (e for e in events if not e.all_day and e.start is not None),
            key=lambda e: e.start,
        )
        all_day = [e for e in events if e.all_day]
        by_day: dict[date, list[Any]] = {}
        for event in timed:
            day = event.start.astimezone(tz).date()
            if today <= day < today + timedelta(days=DAYS):
                by_day.setdefault(day, []).append(event)
        shown = 0
        listed: set[date] = set()
        # True when the list stopped at its own size limit after a day it
        # listed in full; a read that stopped early cuts during its day.
        capped = False
        for offset in range(DAYS):
            day = today + timedelta(days=offset)
            day_events = by_day.get(day, [])
            if cut_after is not None and day > cut_after:
                break
            if not day_events:
                continue
            if shown >= _WEEK_MAX:
                cut_after = max(listed, default=day)
                capped = True
                break
            listed.add(day)
            lines.append(f"{_day_label(day, today)}:")
            for event in day_events[:_PER_DAY_MAX]:
                lines.append(_event_line(event, tz))
                shown += 1
            if len(day_events) > _PER_DAY_MAX:
                lines.append(f"- …and {len(day_events) - _PER_DAY_MAX} more")
        if cut_after is not None:
            # A busy week: say where the list stops, so a later day reads as
            # not listed rather than clear.
            label = _day_label(cut_after, today)
            lines.append(
                f"Calendar cut short after {label}: the days after it are not listed."
                if capped
                else f"Calendar cut short during {label}: its later meetings, "
                "and every day after it, are not listed."
            )
        if all_day:
            titles = ", ".join(" ".join(str(e.title).split())[:80] for e in all_day[:5])
            lines.append(f"All-day this week: {titles}")
        if shown == 0 and not all_day:
            lines.append("Calendar: no meetings this week.")
    if with_due and due_soon:
        lines.append("")
        lines.append("DUE THIS WEEK (what the reader owes)")
        for item in due_soon[:10]:
            state = str(item.get("state") or "")
            when = "overdue" if state == "overdue" else str(item.get("due_date") or "")
            lines.append(f"- {item.get('description', '')} ({when})")
    return "\n".join(lines)
