"""How often a person's summaries come: daily or weekly.

Each person picks it on Settings → Notifications (``summaries`` in
``people.notifications``). Daily is today's behaviour. Weekly is for someone
who finds a summary every morning and evening too much when little is
happening:

- **The owner** gets a week-ahead brief on Monday morning (the morning brief
  run with ``week_ahead``) and the weekly review on Friday, in team mode as
  well as solo. Their morning brief on other days and their end-of-day digest
  are not written.
- **A teammate** gets their own morning brief on Mondays only.

Only the summaries change. Reminders, follow-ups, alerts and nudges run on
their own paths and keep coming as they happen. The scheduler's brief rows
keep firing every day, so a teammate on daily still gets their brief and
everyone's "In my briefs" messages are still released with the briefs
(``scheduler.runner._run_principal_brief``).

Every read here fails to daily: a setting that can't be read never stops a
summary.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Literal

logger = logging.getLogger(__name__)

Summaries = Literal["daily", "weekly"]

# The day the week-ahead brief goes (Monday, as ``datetime.weekday``).
WEEK_AHEAD_WEEKDAY = 0

MORNING_KIND = "principal_brief_morning"
EOD_KIND = "principal_brief_eod"

# What the owner's brief row does today: write it as usual, write the
# week-ahead brief, or write nothing.
Today = Literal["daily", "week_ahead", "none"]


def summaries_for(person_id: int | None) -> Summaries:
    """The person's choice; daily when there is no person or it can't be read."""
    if person_id is None:
        return "daily"
    try:
        from openexecutive.people.notifications import get_notification_settings

        return get_notification_settings(person_id).summaries
    except Exception:
        logger.warning("summary_rhythm: couldn't read person %s's summaries", person_id, exc_info=True)
        return "daily"


def principal_weekly() -> bool:
    """Whether the owner chose weekly summaries. False when unreadable."""
    try:
        from openexecutive.people.store import find_principal_person

        principal = find_principal_person()
    except Exception:
        logger.warning("summary_rhythm: couldn't read the owner", exc_info=True)
        return False
    if principal is None or principal.id is None:
        return False
    return summaries_for(principal.id) == "weekly"


def principal_weekly_strict() -> bool | None:
    """Whether the owner chose weekly summaries, or None when that can't be
    read. For a decision a failed read must not make (retiring the owner's
    weekly review in team mode): None counts as "don't know"."""
    try:
        from openexecutive.people.notifications import read_summaries_strict
        from openexecutive.people.store import find_principal_person

        principal = find_principal_person()
        if principal is None or principal.id is None:
            return False
        choice = read_summaries_strict(principal.id)
    except Exception:
        logger.warning("summary_rhythm: couldn't read the owner's summaries", exc_info=True)
        return None
    return None if choice is None else choice == "weekly"


def is_week_ahead_day(now: datetime, person_id: int | None = None) -> bool:
    """Whether ``now`` is a Monday where the person reads it: in their own
    zone when they set one, else the workspace's."""
    try:
        from openexecutive.people.notifications import get_notification_settings, zone_for

        zone = zone_for(get_notification_settings(person_id))
    except Exception:
        from openexecutive.memory.workspace_settings import get_user_timezone

        zone = get_user_timezone()
    return now.astimezone(zone).weekday() == WEEK_AHEAD_WEEKDAY


def principal_today(kind: str, now: datetime) -> Today:
    """What the owner's ``kind`` brief row writes at ``now``.

    Daily for every kind when they chose daily, and for any kind other than
    the morning brief and the end-of-day digest. On weekly: the morning brief
    is the week-ahead brief on Monday, and on a later morning of the week
    through Friday when no brief was written this week (a Monday run that
    failed to write one or didn't run); nothing
    otherwise. The digest is never written."""
    if kind not in (MORNING_KIND, EOD_KIND) or not principal_weekly():
        return "daily"
    if kind == EOD_KIND:
        return "none"
    from openexecutive.people.store import find_principal_person

    try:
        principal = find_principal_person()
    except Exception:
        principal = None
    person_id = principal.id if principal else None
    if is_week_ahead_day(now, person_id) or not _week_ahead_delivered(now, person_id):
        return "week_ahead"
    return "none"


# Delivery outcomes that mean a written brief had nowhere to go, so writing
# it again would not reach the owner either (brief_state.DeliveryReason).
_NOTHING_CARRIES_IT = frozenset({"no_owner", "no_channel"})
# Outcomes that close the week: those, and a send that worked (counted here
# too in case its record_delivered write failed).
_WEEK_DONE = _NOTHING_CARRIES_IT | {"delivered"}

# The last morning (Friday) a missed week-ahead is still written.
CATCH_UP_LAST_WEEKDAY = 4


def _week_ahead_delivered(now: datetime, person_id: int | None) -> bool:
    """Whether a morning brief went to the owner, or was written when no
    chat app reaches them, since the start of this week (Monday 00:00 where
    they read it). A run that wrote nothing or whose send failed, or no run
    at all, leaves the week open (through Friday). True when
    that can't be read, so a failed read never sends a second brief in a
    week."""
    try:
        from openexecutive.alerts.lifecycle import parse_aware
        from openexecutive.briefing import brief_state, narrative_cache
        from openexecutive.people.notifications import get_notification_settings, zone_for

        zone = zone_for(get_notification_settings(person_id))
        local = now.astimezone(zone)
        if local.weekday() > CATCH_UP_LAST_WEEKDAY:
            # Monday's own week-ahead is a day or two away: a catch-up on
            # the weekend would cover almost the same days twice.
            return True
        monday = local.date() - timedelta(days=local.weekday() - WEEK_AHEAD_WEEKDAY)
        week_start = datetime(monday.year, monday.month, monday.day, tzinfo=zone)
        # Read the store directly: last_delivered swallows its own errors and
        # returns None, which would read as "not sent yet" and send twice.
        last = narrative_cache.get(brief_state.scope_for(MORNING_KIND))
        delivered_at = parse_aware(last.generated_at) if last else None
        # A brief written this week that nothing could carry (no chat app
        # reaches them) counts too: it is on the web, and writing it again
        # every morning would not reach them either. A send that failed
        # (gateway down, a channel error) may work tomorrow, so it is tried
        # again, at most through Friday.
        outcome = narrative_cache.get(f"{brief_state.DELIVERY_SCOPE_PREFIX}{MORNING_KIND}")
        written_at = (
            parse_aware(outcome.generated_at)
            if outcome is not None and outcome.input_hash in _WEEK_DONE
            else None
        )
    except Exception:
        logger.warning("summary_rhythm: couldn't read this week's brief", exc_info=True)
        return True
    return any(at is not None and at >= week_start for at in (delivered_at, written_at))


def teammate_brief_today(person_id: int, now: datetime) -> bool:
    """Whether a teammate's own morning brief goes at ``now``: every day on
    daily, Mondays in their zone on weekly."""
    if summaries_for(person_id) != "weekly":
        return True
    return is_week_ahead_day(now, person_id)
