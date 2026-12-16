"""Weekly summaries (``briefing.summary_rhythm``): the owner's week-ahead
brief on Monday and the weekly review on Friday instead of the daily brief
and digest, a teammate's brief on Mondays only, and everything else the
brief rows carry still running every day."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from openexecutive.briefing import summary_rhythm, week_ahead
from openexecutive.briefing.top_three import CalendarEvent
from openexecutive.memory import episodic
from openexecutive.scheduler import runner
from openexecutive.workflows import WORKFLOW_REGISTRY

MONDAY = datetime(2026, 12, 7, 8, 0, tzinfo=UTC)
TUESDAY = MONDAY + timedelta(days=1)


@pytest.fixture(autouse=True)
def _no_default_audit_db(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("openexecutive.audit.log_event", lambda *a, **k: None)


def _weekly(monkeypatch: pytest.MonkeyPatch, on: bool) -> None:
    """The owner's choice, read in UTC."""
    from openexecutive.people import notifications

    monkeypatch.setattr(summary_rhythm, "principal_weekly", lambda: on)
    monkeypatch.setattr(summary_rhythm, "principal_weekly_strict", lambda: on)
    monkeypatch.setattr(notifications, "zone_for", lambda settings: UTC)
    # This week's week-ahead brief went out (Monday's own run aside).
    monkeypatch.setattr(summary_rhythm, "_week_ahead_delivered", lambda now, person_id: True)


# ---------------------------------------------------------------------------
# What each row writes
# ---------------------------------------------------------------------------


def test_daily_writes_every_brief(monkeypatch: pytest.MonkeyPatch) -> None:
    _weekly(monkeypatch, False)
    for kind in ("principal_brief_morning", "principal_brief_eod", runner.WEEKLY_REVIEW_KIND):
        assert summary_rhythm.principal_today(kind, TUESDAY) == "daily"


def test_weekly_writes_the_week_ahead_on_monday_and_nothing_else_daily(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _weekly(monkeypatch, True)
    assert summary_rhythm.principal_today("principal_brief_morning", MONDAY) == "week_ahead"
    assert summary_rhythm.principal_today("principal_brief_morning", TUESDAY) == "none"
    assert summary_rhythm.principal_today("principal_brief_eod", MONDAY) == "none"
    # The Friday review still runs: it is the wrap-up.
    assert summary_rhythm.principal_today(runner.WEEKLY_REVIEW_KIND, TUESDAY) == "daily"


def test_monday_is_read_in_the_persons_zone(monkeypatch: pytest.MonkeyPatch) -> None:
    from openexecutive.people import notifications

    # Sunday 23:00 UTC is already Monday in Tokyo.
    sunday_night = datetime(2026, 12, 6, 23, 0, tzinfo=UTC)
    monkeypatch.setattr(notifications, "zone_for", lambda settings: ZoneInfo("Asia/Tokyo"))
    assert summary_rhythm.is_week_ahead_day(sunday_night)
    monkeypatch.setattr(notifications, "zone_for", lambda settings: UTC)
    assert not summary_rhythm.is_week_ahead_day(sunday_night)


def test_a_teammate_on_weekly_gets_their_brief_on_monday(monkeypatch: pytest.MonkeyPatch) -> None:
    from openexecutive.people import notifications

    monkeypatch.setattr(notifications, "zone_for", lambda settings: UTC)
    monkeypatch.setattr(summary_rhythm, "summaries_for", lambda pid: "weekly")
    assert summary_rhythm.teammate_brief_today(7, MONDAY)
    assert not summary_rhythm.teammate_brief_today(7, TUESDAY)
    monkeypatch.setattr(summary_rhythm, "summaries_for", lambda pid: "daily")
    assert summary_rhythm.teammate_brief_today(7, TUESDAY)


def test_an_unreadable_setting_is_daily(monkeypatch: pytest.MonkeyPatch) -> None:
    from openexecutive.people import notifications

    def _boom(*a: object, **k: object) -> None:
        raise RuntimeError("db locked")

    monkeypatch.setattr(notifications, "get_notification_settings", _boom)
    assert summary_rhythm.summaries_for(3) == "daily"
    assert summary_rhythm.summaries_for(None) == "daily"


# ---------------------------------------------------------------------------
# The weekly review runs in team mode for a weekly owner
# ---------------------------------------------------------------------------


def test_the_weekly_review_runs_in_team_mode_for_a_weekly_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    from openexecutive.memory import workspace_settings

    monkeypatch.setattr(workspace_settings, "read_stored_mode", lambda: "team")
    _weekly(monkeypatch, False)
    assert not runner._kind_runs_in(runner.WEEKLY_REVIEW_KIND, "team")
    assert runner._team_for_sure(runner.WEEKLY_REVIEW_KIND)
    _weekly(monkeypatch, True)
    assert runner._kind_runs_in(runner.WEEKLY_REVIEW_KIND, "team")
    assert not runner._team_for_sure(runner.WEEKLY_REVIEW_KIND)


def test_a_setting_that_cant_be_read_never_retires_the_weekly_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from openexecutive.memory import workspace_settings
    from openexecutive.people import notifications
    from openexecutive.people import store as people_store

    monkeypatch.setattr(workspace_settings, "read_stored_mode", lambda: "team")
    monkeypatch.setattr(people_store, "find_principal_person", lambda *a, **k: SimpleNamespace(id=1))

    def _locked(path: object = None) -> Path:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(notifications, "_db", _locked)
    assert summary_rhythm.principal_weekly_strict() is None
    assert not runner._team_for_sure(runner.WEEKLY_REVIEW_KIND)

    def _no_owner(*a: object, **k: object) -> None:
        raise RuntimeError("people store locked")

    monkeypatch.setattr(people_store, "find_principal_person", _no_owner)
    assert not runner._team_for_sure(runner.WEEKLY_REVIEW_KIND)

    # A setting that reads as daily still retires it.
    monkeypatch.setattr(people_store, "find_principal_person", lambda *a, **k: SimpleNamespace(id=1))
    monkeypatch.setattr(notifications, "_db", lambda path=None: tmp_path / "n.db")
    assert summary_rhythm.principal_weekly_strict() is False
    assert runner._team_for_sure(runner.WEEKLY_REVIEW_KIND)


def test_a_fired_review_with_an_unreadable_setting_runs_and_chains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from openexecutive.memory import workspace_settings

    monkeypatch.setattr(workspace_settings, "read_stored_mode", lambda: "team")
    monkeypatch.setattr(summary_rhythm, "principal_weekly", lambda: False)
    monkeypatch.setattr(summary_rhythm, "principal_weekly_strict", lambda: None)
    chained: list[str] = []
    db = tmp_path / "review.db"
    monkeypatch.setattr(episodic, "DB_PATH", db)
    episodic.initialize_db(db)

    monkeypatch.setattr(runner, "_enqueue_next_principal_brief", lambda kind, after: chained.append(kind))
    action_id = episodic.insert_scheduled_action(
        run_at=TUESDAY.isoformat(), channel="__internal__", channel_ref="principal",
        intent_text="review", kind=runner.WEEKLY_REVIEW_KIND,
    )
    action = episodic.get_scheduled_action(action_id)
    assert action is not None
    asyncio.run(runner._finish_principal_brief(action, runner.WEEKLY_REVIEW_KIND, TUESDAY))
    row = episodic.get_scheduled_action(action_id)
    assert row is not None and row.status == "done"
    assert chained == [runner.WEEKLY_REVIEW_KIND]


# ---------------------------------------------------------------------------
# The brief row on weekly summaries
# ---------------------------------------------------------------------------


class _Seen:
    def __init__(self) -> None:
        self.inputs: list[Any] = []
        self.labels: list[str] = []
        self.teammates = 0
        self.released = 0


def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, now: datetime) -> tuple[_Seen, int]:
    from openexecutive.briefing import narrative_cache
    from openexecutive.workflows import persistence as wf_persistence
    from openexecutive.workflows.base import WorkflowEvent
    from openexecutive.workflows.morning_brief import MorningBriefInput, MorningBriefWorkflow

    seen = _Seen()
    db = tmp_path / "brief.db"
    monkeypatch.setattr(episodic, "DB_PATH", db)
    episodic.initialize_db(db)
    monkeypatch.setattr(narrative_cache, "DB_PATH", tmp_path / "cache.db")
    monkeypatch.setattr(wf_persistence, "DB_PATH", db)

    class _Fake(MorningBriefWorkflow):
        async def run(self, inputs, store):  # type: ignore[override]
            seen.inputs.append(inputs)
            yield WorkflowEvent(type="result", data={"brief_fingerprint": "fp", "suppressed": False})
            yield WorkflowEvent(type="artifact", content="BRIEF")
            yield WorkflowEvent(type="done")

        def input_model(self):  # type: ignore[override]
            return MorningBriefInput

    monkeypatch.setitem(WORKFLOW_REGISTRY, "morning_brief", _Fake())

    async def _deliver(text: str, *, label: str = "", **_kw: object) -> runner.PrincipalDelivery:
        seen.labels.append(label)
        return runner.PrincipalDelivery(True, "discord_dm → 1", "delivered", "discord_dm")

    async def _each(text: str, *, label: str = "", **_kw: object) -> list[Any]:
        # The fork's briefs fan out to every principal (deliver_to_each_principal).
        seen.labels.append(label)
        return []

    async def _teammates(now: datetime) -> None:
        seen.teammates += 1

    def _release(now: datetime) -> None:
        seen.released += 1

    monkeypatch.setattr(runner, "_deliver_to_principal", _deliver)
    monkeypatch.setattr(runner, "deliver_to_each_principal", _each)
    # One principal: the fork reads the roster for the brief's audience.
    from types import SimpleNamespace

    from openexecutive.people import store as people_store

    monkeypatch.setattr(
        people_store, "active_principals", lambda *_a, **_k: [SimpleNamespace(id=1, full_name="Owner")]
    )
    monkeypatch.setattr(runner, "_enqueue_next_principal_brief", lambda kind, after: None)
    monkeypatch.setattr(runner, "_send_teammate_briefs", _teammates)
    monkeypatch.setattr(runner, "_release_others_digests", _release)

    class _Store:
        def __init__(self, **kw: object) -> None: ...

    import openexecutive.knowledge.store as kstore

    monkeypatch.setattr(kstore, "ChromaDBStore", _Store)
    action_id = episodic.insert_scheduled_action(
        run_at=now.isoformat(), channel="__internal__", channel_ref="principal",
        intent_text="brief", kind="principal_brief_morning",
    )
    action = episodic.get_scheduled_action(action_id)
    assert action is not None
    asyncio.run(runner._run_principal_brief(action, now))
    return seen, action_id


def test_weekly_tuesday_writes_no_brief_but_runs_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _weekly(monkeypatch, True)
    seen, action_id = _run(tmp_path, monkeypatch, TUESDAY)
    assert seen.inputs == [] and seen.labels == []
    # Teammates on daily still get theirs, and others' held messages still go.
    assert seen.teammates == 1 and seen.released == 1
    row = episodic.get_scheduled_action(action_id)
    assert row is not None and row.status == "done"


def test_weekly_monday_writes_the_week_ahead(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _weekly(monkeypatch, True)
    seen, _ = _run(tmp_path, monkeypatch, MONDAY)
    assert len(seen.inputs) == 1 and seen.inputs[0].week_ahead is True
    assert seen.labels == [runner.WEEK_AHEAD_TITLE]
    assert seen.teammates == 1


def test_daily_monday_is_the_usual_brief(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _weekly(monkeypatch, False)
    seen, _ = _run(tmp_path, monkeypatch, MONDAY)
    assert len(seen.inputs) == 1 and seen.inputs[0].week_ahead is False
    assert seen.labels == ["Morning Brief"]


# ---------------------------------------------------------------------------
# The week-ahead block
# ---------------------------------------------------------------------------


def _event(title: str, day_offset: int, hour: int) -> CalendarEvent:
    start = MONDAY.replace(hour=hour) + timedelta(days=day_offset)
    return CalendarEvent(title=title, start=start, end=start + timedelta(hours=1))


def test_the_week_ahead_lists_the_week_by_day_and_what_is_due() -> None:
    events = [
        _event("Board prep", 2, 10),
        _event("Standup", 0, 9),
        _event("Next week", 8, 9),
        CalendarEvent(title="Offsite", start=None, end=None, all_day=True),
    ]
    due = [{"description": "Send the proposal", "due_date": "2026-12-08", "state": "soon"}]
    text = week_ahead.render(events, due, now=MONDAY, tz=UTC, with_due=True)
    assert text.startswith(week_ahead.INSTRUCTION)
    assert "Monday (today):\n- 09:00–10:00 Standup" in text
    assert "Wednesday 9 December:\n- 10:00–11:00 Board prep" in text
    assert "Next week" not in text
    assert "All-day this week: Offsite" in text
    assert "- Send the proposal (2026-12-08)" in text


def test_the_week_ahead_says_when_there_is_no_calendar() -> None:
    text = week_ahead.render(None, [], now=MONDAY, tz=UTC, with_due=True)
    assert "Calendar: not connected" in text
    assert "DUE THIS WEEK" not in text
    # Solo lists what is due already; the block does not repeat it.
    due = [{"description": "x", "due_date": "2026-12-08", "state": "soon"}]
    assert "DUE THIS WEEK" not in week_ahead.render([], due, now=MONDAY, tz=UTC, with_due=False)


# ---------------------------------------------------------------------------
# The Friday review carries the owner's held messages on weekly only
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("weekly", [True, False])
def test_the_friday_review_carries_held_messages_only_on_weekly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, weekly: bool,
) -> None:
    from openexecutive.people import held_messages, notifications
    from openexecutive.people import registry as people_registry
    from openexecutive.people import store as people_store

    db = tmp_path / "held.db"
    monkeypatch.setattr(people_store, "DB_PATH", db)
    monkeypatch.setattr(held_messages, "_db", lambda path=None: path or db)
    monkeypatch.setattr(notifications, "_db", lambda path=None: path or db)
    people_store.initialize_db(db)
    people_registry.invalidate()
    owner = people_store.upsert_person(full_name="Pat Principal", is_principal=True, email="pat@northwind.test")
    owner_id = owner.id if hasattr(owner, "id") else owner
    assert isinstance(owner_id, int)
    held_id = held_messages.hold(owner_id, "Dana: can we move Thursday?", source="nudge", release_at=None)
    monkeypatch.setattr(summary_rhythm, "principal_weekly", lambda: weekly)

    text, ids = runner._with_held_messages(runner.WEEKLY_REVIEW_KIND, "REVIEW")
    if weekly:
        assert ids == [held_id]
        assert text.startswith("REVIEW\n\n") and "can we move Thursday?" in text
        # Claimed: a release pass can't claim (and send) it as well.
        assert held_messages.claim([held_id]) == []
    else:
        assert (text, ids) == ("REVIEW", [])
        # Left alone, unclaimed, for the next daily brief.
        assert held_messages.claim([held_id]) == [held_id]
    people_registry.invalidate()


def test_a_busy_week_says_where_the_list_stops() -> None:
    events = [_event(f"Meeting {d}-{h}", d, 8 + h) for d in range(7) for h in range(7)]
    # Too many to list: it stops after the last day it listed, and says so.
    text = week_ahead.render(events, [], now=MONDAY, tz=UTC, with_due=False)
    assert "Calendar cut short after Friday 11 December: the days after it" in text
    assert "Meeting 5-0" not in text
    quiet = week_ahead.render(events[:3], [], now=MONDAY, tz=UTC, with_due=False)
    assert "cut short" not in quiet


def test_a_read_that_stopped_early_lists_nothing_after_it() -> None:
    events = [_event("Standup", 0, 9), _event("Board prep", 2, 10), _event("Offsite plan", 4, 9)]
    cut = (MONDAY + timedelta(days=2)).date()
    text = week_ahead.render(events, [], now=MONDAY, tz=UTC, with_due=False, cut_after=cut)
    assert "Board prep" in text and "Offsite plan" not in text
    assert "Calendar cut short during Wednesday 9 December" in text


def test_the_cut_is_the_earliest_last_day_of_a_read_that_filled_its_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from openexecutive.briefing import top_three

    busy = [_event(f"E{i}", 2, 8) for i in range(4)]  # filled a cap of 4 by Wednesday
    own = [_event("Own", 6, 9)]

    async def _exec(now: object, tz: object, *, days: int = 1) -> list[CalendarEvent]:
        return busy

    async def _own(now: object, tz: object, *, days: int = 1) -> list[CalendarEvent]:
        return own

    monkeypatch.setattr(top_three, "_read_executive_calendar", _exec)
    monkeypatch.setattr(top_three, "_read_own_calendar", _own)
    monkeypatch.setattr(top_three, "week_read_cap", lambda: 4)
    week = asyncio.run(week_ahead.read_week_calendar(MONDAY, UTC))
    assert week is not None
    assert week.cut_after == (MONDAY + timedelta(days=2)).date()
    assert len(week.events) == 5


# ---------------------------------------------------------------------------
# A missed Monday: the next morning run writes the week ahead
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("delivered", "expected"),
    [
        (None, "week_ahead"),  # never delivered
        (MONDAY - timedelta(days=3), "week_ahead"),  # last week's only: Monday's failed
        (MONDAY, "none"),  # this week's went out
    ],
)
def test_a_missed_week_ahead_goes_on_the_next_morning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, delivered: datetime | None, expected: str,
) -> None:
    from openexecutive.briefing import brief_state, narrative_cache
    from openexecutive.people import notifications

    monkeypatch.setattr(narrative_cache, "DB_PATH", tmp_path / "cache.db")
    monkeypatch.setattr(summary_rhythm, "principal_weekly", lambda: True)
    monkeypatch.setattr(notifications, "zone_for", lambda settings: UTC)
    if delivered is not None:
        brief_state.record_delivered("principal_brief_morning", "fp", "BRIEF", at=delivered.isoformat())
    assert summary_rhythm.principal_today("principal_brief_morning", TUESDAY) == expected
    # The digest stays off either way.
    assert summary_rhythm.principal_today("principal_brief_eod", TUESDAY) == "none"


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("no_channel", "none"),  # written for the web: once a week is enough
        ("no_owner", "none"),
        ("delivered", "none"),  # sent, even if its own record failed to save
        ("send_failed", "week_ahead"),  # the send may work tomorrow
        ("gateway_down", "week_ahead"),
        ("not_written", "week_ahead"),  # nothing written: try the next morning
    ],
)
def test_a_week_ahead_nothing_could_carry_is_not_written_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str, expected: str,
) -> None:
    from openexecutive.briefing import brief_state, narrative_cache
    from openexecutive.people import notifications

    monkeypatch.setattr(narrative_cache, "DB_PATH", tmp_path / "cache.db")
    monkeypatch.setattr(summary_rhythm, "principal_weekly", lambda: True)
    monkeypatch.setattr(notifications, "zone_for", lambda settings: UTC)
    narrative_cache.put(narrative_cache.BriefingNarrative(
        scope=f"{brief_state.DELIVERY_SCOPE_PREFIX}principal_brief_morning",
        input_hash=reason,
        narrative_text="",
        generated_at=MONDAY.isoformat(),
    ))
    assert summary_rhythm.principal_today("principal_brief_morning", TUESDAY) == expected


def test_no_catch_up_week_ahead_on_the_weekend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from openexecutive.briefing import narrative_cache
    from openexecutive.people import notifications

    monkeypatch.setattr(narrative_cache, "DB_PATH", tmp_path / "cache.db")
    monkeypatch.setattr(summary_rhythm, "principal_weekly", lambda: True)
    monkeypatch.setattr(notifications, "zone_for", lambda settings: UTC)
    # Nothing written all week: Friday still catches up, Saturday and
    # Sunday wait for Monday's own.
    assert summary_rhythm.principal_today("principal_brief_morning", MONDAY + timedelta(days=4)) == "week_ahead"
    for days in (5, 6):
        assert summary_rhythm.principal_today("principal_brief_morning", MONDAY + timedelta(days=days)) == "none"


def test_an_unreadable_last_brief_never_sends_a_second_week_ahead(monkeypatch: pytest.MonkeyPatch) -> None:
    from openexecutive.briefing import narrative_cache

    def _boom(scope: str) -> None:
        raise RuntimeError("cache locked")

    monkeypatch.setattr(summary_rhythm, "principal_weekly", lambda: True)
    monkeypatch.setattr(narrative_cache, "get", _boom)
    assert summary_rhythm.principal_today("principal_brief_morning", TUESDAY) == "none"
