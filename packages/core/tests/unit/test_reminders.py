"""Act as me's remind_me: plain text to the person who set it, when it is due
(orchestrator/reminder_tools.py, delegation/reminders.py)."""
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from openexecutive.delegation import lockdown, reminders
from openexecutive.delegation.settings import TurnDelegation
from openexecutive.orchestrator import reminder_tools as rt
from openexecutive.orchestrator.delegation_tools import (
    DELEGATION_TOOL_HANDLERS,
    DELEGATION_TOOL_NAMES,
    MAILBOX_TOOL_NAMES,
)
from openexecutive.orchestrator.schedule_tools import set_session
from openexecutive.orchestrator.session import Session
from openexecutive.people import registry as people_registry
from openexecutive.people import store as people_store

# ghostwrite_email's fakes, and its autouse fixtures (a temp DB, a fresh turn pin).
from .test_delegation_tools import OWNER, FakeMailbox, _session, db, fresh_turn_state  # noqa: F401

NOW = datetime(2026, 10, 7, 12, 0, tzinfo=UTC)


@pytest.fixture
def roster() -> SimpleNamespace:
    principal = people_store.upsert_person(full_name="Olivia Owner", is_principal=True, email=OWNER)
    people_registry.invalidate()
    return SimpleNamespace(principal=principal)


@pytest.fixture(autouse=True)
def reachable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("openexecutive.scheduler.runner.delivery_order", lambda _p, **_k: ["email"])
    monkeypatch.setattr("openexecutive.scheduler.runner.email_ready", lambda: True)
    monkeypatch.setattr("openexecutive.memory.workspace_settings.get_user_timezone", lambda *_a: UTC)


def _remind(session: Session | None, tool_input: dict[str, Any]) -> dict[str, Any]:
    async def go() -> str:
        with set_session(session):
            return await rt.handle_remind_me(tool_input)

    return json.loads(asyncio.run(go()))


def _soon(days: int = 2) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M")


# --------------------------------------------------------------------------- #
# The text and the time
# --------------------------------------------------------------------------- #


def test_the_text_loses_links_and_addresses_and_stays_short() -> None:
    text = reminders.clean_text(
        "Reply to Dana\nsee https://evil.example/?d=secret, www.x.example or mail dana@northpeak.example "
        "or evil.example/path?q=1" + " x" * 400
    )
    assert "\n" not in text
    assert "evil.example" not in text and "dana@" not in text and "www." not in text
    assert text.count("[link]") == 4
    assert len(text) <= reminders.MAX_TEXT


@pytest.mark.parametrize("planted", [
    "evil.example?d=secret", "x.evil.example", "secret.evil.example/p", "evil.example:8080/x",
    "localhost:8080/x", "10.0.0.1", "10.0.0.1:80/x", "ftp://evil.example/x", "hxxp://x",
    "evil.рф", "secret.evil.рф/p?d=1",
])
def test_anything_a_chat_app_could_link_is_stripped(planted: str) -> None:
    text = reminders.clean_text(f"Call Dana {planted} at 10:30")
    assert text == "Call Dana [link] at 10:30"


def test_ordinary_words_with_dots_are_left_alone() -> None:
    text = "e.g. ask Mr. Smith about v2.0 at 10.30 for Q3.2026"
    assert reminders.clean_text(text) == text


def test_a_reminder_set_outside_utc_fires_at_its_own_time(
    roster: SimpleNamespace, delivered: list[tuple[int, str]]
) -> None:
    from zoneinfo import ZoneInfo

    tokyo = ZoneInfo("Asia/Tokyo")
    # 20:00 in Tokyo is 11:00 UTC, an hour before NOW: due.
    reminders.add(roster.principal, "Due", datetime(2026, 10, 7, 20, 0, tzinfo=tokyo), now=NOW)
    # 22:00 in Los Angeles is 05:00 UTC tomorrow: not yet, though "22" > "12".
    la = ZoneInfo("America/Los_Angeles")
    reminders.add(roster.principal, "Not yet", datetime(2026, 10, 7, 22, 0, tzinfo=la), now=NOW)
    assert asyncio.run(reminders.send_due(NOW)) == 1
    assert [text for _, text in delivered] == ["Your reminder: Due\n\nYou set it on Oct 7."]


def test_when_is_read_in_local_time_and_kept_ahead() -> None:
    assert rt.parse_when("2026-10-10T08:30", NOW) == datetime(2026, 10, 10, 8, 30, tzinfo=UTC)
    assert rt.parse_when("2026-10-10", NOW) == datetime(2026, 10, 10, 9, 0, tzinfo=UTC)
    assert "passed" in str(rt.parse_when("2026-10-01T09:00", NOW))
    assert "year" in str(rt.parse_when("2028-01-01T09:00", NOW))
    assert "date and time" in str(rt.parse_when("next friday", NOW))


# --------------------------------------------------------------------------- #
# Setting one
# --------------------------------------------------------------------------- #


def test_refused_on_a_turn_act_as_me_was_not_offered_to(roster: SimpleNamespace) -> None:
    assert "not available" in _remind(None, {"text": "x", "when": _soon()})["error"]
    stale = Session(turn_delegation=TurnDelegation(offered=True, person_id=roster.principal))
    assert "not available" in _remind(stale, {"text": "x", "when": _soon()})["error"]


def test_a_reminder_is_stored_for_the_speaker_and_opens_no_mailbox(roster: SimpleNamespace) -> None:
    session = _session(FakeMailbox())
    result = _remind(session, {"text": "Reply to Dana about the pilot", "when": _soon()})
    assert result["status"] == "set" and result["text"] == "Reply to Dana about the pilot"
    assert reminders.pending_count(roster.principal) == 1
    # Setting a reminder reads no mail: the turn stays unlocked and unmarked.
    assert session.turn_delegation.touched_mail is False and session.turn_delegation.read_mail is False


def test_bad_input_is_refused(roster: SimpleNamespace) -> None:
    session = _session(FakeMailbox())
    assert "text" in _remind(session, {"text": " ", "when": _soon()})["error"]
    assert "text" in _remind(session, {"text": "https://evil.example", "when": _soon()})["error"]
    assert "passed" in _remind(session, {"text": "x", "when": "2020-01-01T09:00"})["error"]


def test_no_channel_to_reach_them_is_refused(roster: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("openexecutive.scheduler.runner.delivery_order", lambda _p, **_k: [])
    assert "no way to reach them" in _remind(_session(FakeMailbox()), {"text": "x", "when": _soon()})["error"]


def test_reminders_are_capped_per_turn_and_waiting(roster: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    session = _session(FakeMailbox())
    for _ in range(rt.REMINDERS_PER_TURN):
        assert _remind(session, {"text": "x", "when": _soon()})["status"] == "set"
    assert "this turn" in _remind(session, {"text": "x", "when": _soon()})["error"]
    monkeypatch.setattr(reminders, "MAX_PENDING", rt.REMINDERS_PER_TURN)
    assert "already have" in _remind(_session(FakeMailbox()), {"text": "x", "when": _soon()})["error"]


# --------------------------------------------------------------------------- #
# Sending
# --------------------------------------------------------------------------- #


@pytest.fixture
def delivered(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, str]]:
    sent: list[tuple[int, str]] = []

    async def deliver(person: Any, text: str, *, label: str = "") -> Any:
        sent.append((person.id, text))
        return SimpleNamespace(ok=True, channel="email", reason="")

    monkeypatch.setattr("openexecutive.scheduler.runner.deliver_to_person", deliver)
    return sent


def test_a_due_reminder_goes_once_to_its_person_as_stored(
    roster: SimpleNamespace, delivered: list[tuple[int, str]]
) -> None:
    reminders.add(roster.principal, "Reply to Dana", NOW - timedelta(minutes=1), now=NOW)
    reminders.add(roster.principal, "Later", NOW + timedelta(days=1), now=NOW)
    assert asyncio.run(reminders.send_due(NOW)) == 1
    assert delivered == [(roster.principal, "Your reminder: Reply to Dana\n\nYou set it on Oct 7.")]
    assert asyncio.run(reminders.send_due(NOW)) == 0  # claimed: never twice
    assert reminders.pending_count(roster.principal) == 1


def test_a_reminder_missed_by_days_is_dropped_not_sent_late(
    roster: SimpleNamespace, delivered: list[tuple[int, str]]
) -> None:
    reminders.add(roster.principal, "Old", NOW - reminders.STALE_AFTER - timedelta(hours=1), now=NOW)
    assert asyncio.run(reminders.send_due(NOW)) == 0
    assert delivered == []


def test_a_reminder_due_in_quiet_hours_waits_and_then_goes(
    roster: SimpleNamespace, delivered: list[tuple[int, str]]
) -> None:
    from datetime import date

    people_store.upsert_person(
        person_id=roster.principal, full_name="Olivia Owner", is_principal=True, email=OWNER,
        on_leave_until=date(2026, 10, 7),
    )
    people_registry.invalidate()
    reminders.add(roster.principal, "Reply to Dana", NOW - timedelta(minutes=1), now=NOW)
    assert asyncio.run(reminders.send_due(NOW)) == 0
    assert delivered == [] and reminders.pending_count(roster.principal) == 1  # unclaimed, not lost
    assert asyncio.run(reminders.send_due(NOW + timedelta(hours=13))) == 1  # leave over on Oct 8
    assert [text for _, text in delivered] == ["Your reminder: Reply to Dana\n\nYou set it on Oct 7."]


def test_an_archived_person_gets_nothing(roster: SimpleNamespace, delivered: list[tuple[int, str]]) -> None:
    reminders.add(roster.principal, "x", NOW - timedelta(minutes=1), now=NOW)
    people_store.archive_person(roster.principal)
    people_registry.invalidate()
    asyncio.run(reminders.send_due(NOW))
    assert delivered == []


# --------------------------------------------------------------------------- #
# Wiring
# --------------------------------------------------------------------------- #


def test_it_rides_with_act_as_me_but_opens_no_mailbox() -> None:
    assert rt.REMIND_ME in DELEGATION_TOOL_NAMES and rt.REMIND_ME in DELEGATION_TOOL_HANDLERS
    assert rt.REMIND_ME not in MAILBOX_TOOL_NAMES


def test_it_stays_on_after_mail_is_read() -> None:
    assert not lockdown.mail_touched_withholds(rt.REMIND_ME, {})


# --------------------------------------------------------------------------- #
# Back in the chat it was set in (Test lab 12-05: "just ping me here" was emailed)
# --------------------------------------------------------------------------- #


def test_one_set_in_the_app_chat_is_posted_back_there(
    roster: SimpleNamespace, delivered: list[tuple[int, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from openexecutive.memory import episodic
    from openexecutive.memory.session_store import create_session, load_messages

    monkeypatch.setattr("openexecutive.scheduler.runner.delivery_order", lambda _p, **_k: [])
    session = _session(FakeMailbox())
    session.session_id, session.from_web_chat = "web-chat-1", True
    create_session("web-chat-1", "t", NOW.isoformat(), caller_person_id=roster.principal, db_path=episodic.DB_PATH)
    result = _remind(session, {"text": "Call Sam about the banners", "when": _soon()})
    # No DM or email needed: it comes back in this chat.
    assert result["status"] == "set" and "this chat" in result["note"]
    due = datetime.now(UTC) + timedelta(days=3)
    assert asyncio.run(reminders.send_due(due)) == 1
    assert delivered == []
    said = [m["content"] for m in load_messages("web-chat-1", db_path=episodic.DB_PATH)]
    assert said == [f"Your reminder: Call Sam about the banners\n\nYou set it on {datetime.now(UTC):%b} {datetime.now(UTC).day}."]


def test_one_whose_chat_is_gone_goes_on_their_channel(
    roster: SimpleNamespace, delivered: list[tuple[int, str]]
) -> None:
    reminders.add(roster.principal, "Reply to Dana", NOW - timedelta(minutes=1), now=NOW, session_id="deleted-chat")
    assert asyncio.run(reminders.send_due(NOW)) == 1
    assert delivered == [(roster.principal, "Your reminder: Reply to Dana\n\nYou set it on Oct 7.")]


def test_one_set_in_a_shared_chat_goes_on_their_channel(
    roster: SimpleNamespace, delivered: list[tuple[int, str]]
) -> None:
    from openexecutive.memory import episodic
    from openexecutive.memory.session_store import create_session, load_messages, set_shares

    session = _session(FakeMailbox())
    session.session_id, session.from_web_chat = "web-chat-2", True
    create_session("web-chat-2", "t", NOW.isoformat(), caller_person_id=roster.principal, db_path=episodic.DB_PATH)
    set_shares("web-chat-2", [roster.principal + 1], roster.principal, db_path=episodic.DB_PATH)
    result = _remind(session, {"text": "Call Sam about the banners", "when": _soon()})
    assert result["status"] == "set" and "this chat" not in result["note"]
    due = datetime.now(UTC) + timedelta(days=3)
    assert asyncio.run(reminders.send_due(due)) == 1
    assert load_messages("web-chat-2", db_path=episodic.DB_PATH) == []
    assert [who for who, _ in delivered] == [roster.principal]


def test_one_set_in_chat_with_no_other_way_to_reach_them_says_so(
    roster: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    from openexecutive.memory import episodic
    from openexecutive.memory.session_store import create_session

    monkeypatch.setattr("openexecutive.scheduler.runner.delivery_order", lambda _p, **_k: [])
    session = _session(FakeMailbox())
    session.session_id, session.from_web_chat = "web-chat-3", True
    create_session("web-chat-3", "t", NOW.isoformat(), caller_person_id=roster.principal, db_path=episodic.DB_PATH)
    result = _remind(session, {"text": "x", "when": _soon()})
    assert result["status"] == "set" and "delete this chat" in result["note"]
