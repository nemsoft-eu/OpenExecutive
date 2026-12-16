"""An hourly check keeps going and its news comes back where it was asked
(Test lab 12-05).

- "Move my Saturday call to 10:30" was read as moving the hourly inbox check
  set an hour before, so the check went quiet until Saturday. Whether a
  follow-up still goes is read with the setter's other plans beside it
  (``runner._other_plans``), and a move past the end of a series is no move
  (``runner._within_series``).
- "Tell me here" from the app's chat was emailed: a follow-up can now come
  back into the chat it was asked in (channel ``chat``,
  ``runner.post_in_chat``).
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from openexecutive.audit import logger as audit_logger
from openexecutive.audit.logger import AuditLogger
from openexecutive.memory import episodic
from openexecutive.memory.session_store import (
    create_session,
    load_messages,
    save_message,
    set_shares,
)
from openexecutive.orchestrator.schedule_tools import current_session, handle_schedule_followup
from openexecutive.orchestrator.session import Session
from openexecutive.people import registry as people_registry
from openexecutive.people import store as people_store
from openexecutive.scheduler import runner


@pytest.fixture(autouse=True)
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    path = tmp_path / "episodic.db"
    monkeypatch.setattr(episodic, "DB_PATH", path)
    monkeypatch.setattr(people_store, "DB_PATH", path)
    episodic.initialize_db(path)
    people_store.initialize_db(path)
    monkeypatch.setattr(audit_logger, "_default_logger", AuditLogger(db_path=path))
    monkeypatch.setattr("openexecutive.audit.log_event", lambda *a, **k: None)
    people_registry.invalidate()
    yield path
    people_registry.invalidate()


@pytest.fixture
def roster() -> SimpleNamespace:
    owner = people_store.upsert_person(full_name="Olivia Owner", is_principal=True, email="olivia@co.example")
    emerson = people_store.upsert_person(full_name="Emerson Cole", email="emerson@co.example")
    people_registry.invalidate()
    return SimpleNamespace(owner=people_store.get_person(owner), emerson=people_store.get_person(emerson))


def _iso(delta: timedelta) -> str:
    return (datetime.now(UTC) + delta).isoformat()


def _hourly(person_id: int, *, channel: str = "email", ref: str = "emerson@co.example",
            until: timedelta = timedelta(hours=3), session_id: str = "web-1") -> int:
    return episodic.insert_scheduled_action(
        run_at=_iso(timedelta(minutes=30)), channel=channel, channel_ref=ref,
        intent_text="Check the shared inbox for mail from Pat Kim and tell Emerson what came in.",
        originating_session_id=session_id, created_by_person_id=person_id,
        repeat="every@1h", repeat_until=_iso(until), title="Hourly check for Pat Kim's mail",
    )


def _decision(decision: str, **more: str) -> SimpleNamespace:
    return SimpleNamespace(content=[SimpleNamespace(type="tool_use", name="record_followup_decision",
                                                    input={"decision": decision, **more})])


def _said_since(db: Path, person_id: int, text: str) -> None:
    create_session("web-2", "t", _iso(-timedelta(days=1)), caller_person_id=person_id, db_path=db)
    save_message("web-2", "user", text, db_path=db, sender_person_id=person_id)


# --------------------------------------------------------------------------- #
# A message about another plan doesn't move the hourly check
# --------------------------------------------------------------------------- #


def test_a_move_past_the_end_of_the_series_is_sent_as_set(db: Path, roster: SimpleNamespace) -> None:
    action_id = _hourly(roster.emerson.id)
    _said_since(db, roster.emerson.id, "Can you move my Saturday call to 10:30?")
    action = episodic.get_scheduled_action(action_id)
    assert action is not None
    saturday = (datetime.now(UTC) + timedelta(days=1)).replace(microsecond=0)
    within = (datetime.now(UTC) + timedelta(hours=2)).replace(microsecond=0)
    provider = MagicMock()
    with patch("openexecutive.providers.get_provider", return_value=provider), \
            patch("openexecutive.audit.usage.log_model_usage"):
        provider.messages_create = AsyncMock(return_value=_decision("moved", run_at=saturday.isoformat()))
        assert asyncio.run(runner._setter_decision(action, roster.emerson)) == (runner.PAST_END, None)
        # A move inside the series stands.
        provider.messages_create = AsyncMock(return_value=_decision("moved", run_at=within.isoformat()))
        assert asyncio.run(runner._setter_decision(action, roster.emerson)) == ("moved", within)


def test_a_one_time_follow_up_still_moves_anywhere(db: Path, roster: SimpleNamespace) -> None:
    action_id = episodic.insert_scheduled_action(
        run_at=_iso(timedelta(hours=1)), channel="email", channel_ref="emerson@co.example",
        intent_text="Remind Emerson to call Sam.", originating_session_id="web-1",
        created_by_person_id=roster.emerson.id,
    )
    _said_since(db, roster.emerson.id, "Push that reminder to Saturday")
    action = episodic.get_scheduled_action(action_id)
    assert action is not None
    saturday = (datetime.now(UTC) + timedelta(days=2)).replace(microsecond=0)
    provider = MagicMock()
    provider.messages_create = AsyncMock(return_value=_decision("moved", run_at=saturday.isoformat()))
    with patch("openexecutive.providers.get_provider", return_value=provider), \
            patch("openexecutive.audit.usage.log_model_usage"):
        assert asyncio.run(runner._setter_decision(action, roster.emerson)) == ("moved", saturday)


def test_the_decision_sees_their_other_plans(db: Path, roster: SimpleNamespace) -> None:
    action_id = _hourly(roster.emerson.id)
    episodic.insert_scheduled_action(
        run_at=_iso(timedelta(days=1)), channel="email", channel_ref="emerson@co.example",
        intent_text="Call Emerson's cell about the <supply list>.", originating_session_id="web-1",
        created_by_person_id=roster.emerson.id, title="Call about the <supply list>",
    )
    # Someone else's plan is not theirs to weigh.
    episodic.insert_scheduled_action(
        run_at=_iso(timedelta(days=1)), channel="email", channel_ref="olivia@co.example",
        intent_text="Olivia's own check.", originating_session_id="web-9",
        created_by_person_id=roster.owner.id, title="Olivia's board prep",
    )
    _said_since(db, roster.emerson.id, "move my Saturday call to 10:30")
    action = episodic.get_scheduled_action(action_id)
    assert action is not None
    provider = MagicMock()
    provider.messages_create = AsyncMock(return_value=_decision("send"))
    with patch("openexecutive.providers.get_provider", return_value=provider), \
            patch("openexecutive.audit.usage.log_model_usage"):
        assert asyncio.run(runner._setter_decision(action, roster.emerson)) == ("", None)
    kwargs = provider.messages_create.call_args.kwargs
    content = kwargs["messages"][0]["content"]
    assert "<their_other_plans>\n- Call about the (supply list)\n</their_other_plans>" in content
    assert "Hourly check" not in content.split("<their_other_plans>")[1]
    assert "board prep" not in content
    assert "is about that plan, not this one: answer send" in kwargs["system"]


# --------------------------------------------------------------------------- #
# Back into the chat it was asked in
# --------------------------------------------------------------------------- #


def _schedule(session: Session | None, **more: Any) -> dict[str, Any]:
    token = current_session.set(session)
    try:
        return json.loads(asyncio.run(handle_schedule_followup({
            "run_at": _iso(timedelta(hours=1)), "channel": "chat", "channel_ref": "",
            "intent": "Check the inbox for Pat Kim and say what came in.", "repeat": "every@1h",
            "until": _iso(timedelta(hours=5)), **more,
        })))
    finally:
        current_session.reset(token)


def test_chat_is_kept_as_the_chat_it_was_asked_in(db: Path, roster: SimpleNamespace) -> None:
    create_session("web-chat-7", "t", _iso(-timedelta(hours=1)), caller_person_id=roster.emerson.id, db_path=db)
    session = Session(session_id="web-chat-7", from_web_chat=True, caller_person_id=roster.emerson.id)
    out = _schedule(session, channel_ref="someone@else.example")
    assert out["status"] == "scheduled" and out["channel"] == "chat"
    row = episodic.get_scheduled_action(out["id"])
    assert row is not None and row.channel == "chat" and row.channel_ref == "web-chat-7"
    assert row.created_by_person_id == roster.emerson.id


@pytest.mark.parametrize("session", [
    None,
    Session(session_id="slack:dm:U1", caller_person_id=2),
    Session(session_id="web-chat-7", from_web_chat=True),
])
def test_chat_needs_someone_asking_in_the_apps_chat(roster: SimpleNamespace, session: Session | None) -> None:
    assert "only for someone asking in the app's chat" in _schedule(session)["error"]


def test_a_shared_chat_is_not_used_for_a_follow_up_meant_for_them_alone(
    db: Path, roster: SimpleNamespace
) -> None:
    create_session("web-chat-7", "t", _iso(-timedelta(hours=1)), caller_person_id=roster.emerson.id, db_path=db)
    set_shares("web-chat-7", [roster.owner.id], roster.emerson.id, db_path=db)
    session = Session(session_id="web-chat-7", from_web_chat=True, caller_person_id=roster.emerson.id)
    assert "isn't theirs alone" in _schedule(session)["error"]


def test_a_teammate_in_someone_elses_shared_chat_cant_use_it(db: Path, roster: SimpleNamespace) -> None:
    create_session("web-chat-8", "t", _iso(-timedelta(hours=1)), caller_person_id=roster.owner.id, db_path=db)
    set_shares("web-chat-8", [roster.emerson.id], roster.owner.id, db_path=db)
    session = Session(session_id="web-chat-8", from_web_chat=True, caller_person_id=roster.emerson.id)
    assert "isn't theirs alone" in _schedule(session)["error"]


def _fire(action_id: int, chat: Any, *, deliver: AsyncMock | None = None) -> AsyncMock:
    [action] = [a for a in episodic.claim_due_actions(datetime.now(UTC) + timedelta(hours=2)) if a.id == action_id]
    deliver = deliver or AsyncMock(return_value=SimpleNamespace(ok=True, detail="", channel="email"))
    with patch("openexecutive.orchestrator.executive.Executive.chat", new=chat), patch(
        "openexecutive.onboarding.profile_builder.load_or_create_profile",
        return_value=MagicMock(is_empty=lambda: True),
    ), patch("openexecutive.knowledge.retriever.retrieve", return_value=""), patch.object(runner, "_setter_decision", new_callable=AsyncMock, return_value=("", None)), patch.object(
        runner, "deliver_to_person", new=deliver,
    ), patch.object(runner, "_send_on_plan", new_callable=AsyncMock) as plan:
        asyncio.run(runner._execute_action(action, gateway=None))
    plan.assert_not_called()
    return deliver


@pytest.mark.parametrize("who", ["emerson", "owner"])
def test_it_comes_back_in_that_chat_and_keeps_repeating(db: Path, roster: SimpleNamespace, who: str) -> None:
    person = getattr(roster, who)
    create_session("web-chat-7", "Pat Kim", _iso(-timedelta(hours=1)), caller_person_id=person.id, db_path=db)
    action_id = _hourly(person.id, channel="chat", ref="web-chat-7", session_id="web-chat-7")
    seen: list[Session] = []

    async def chat(self: Any, *, user_message: str, session: Session, **_: Any) -> str:
        seen.append(session)
        return "Nothing new from Pat Kim this hour."

    deliver = _fire(action_id, chat)
    deliver.assert_not_called()
    if who == "owner":
        # The owner's runs as their follow-ups always do, with every tool:
        # only where it is said changes (a send to them is kept as the message).
        assert seen[0].run_for_person_id is None and seen[0].message_for_person_id == person.id
    else:
        assert seen[0].message_for_person_id == person.id
    assert [m["content"] for m in load_messages("web-chat-7", db_path=db)] == ["Nothing new from Pat Kim this hour."]
    assert episodic.get_scheduled_action(action_id).status == "done"  # type: ignore[union-attr]
    # The next hour is queued, back to the same chat.
    nxt = [a for a in episodic.list_scheduled_actions(status="pending") if a.id != action_id]
    assert len(nxt) == 1 and nxt[0].channel == "chat" and nxt[0].channel_ref == "web-chat-7"


def test_a_chat_that_is_gone_sends_it_on_their_channel(db: Path, roster: SimpleNamespace) -> None:
    action_id = _hourly(roster.emerson.id, channel="chat", ref="deleted-chat", session_id="deleted-chat")
    deliver = _fire(action_id, AsyncMock(return_value="Pat wrote back about pickup."))
    deliver.assert_called_once()
    assert deliver.call_args.args[0].id == roster.emerson.id
    assert deliver.call_args.args[1] == "Pat wrote back about pickup."


def test_someone_elses_chat_never_gets_it(db: Path, roster: SimpleNamespace) -> None:
    create_session("web-chat-9", "t", _iso(-timedelta(hours=1)), caller_person_id=roster.owner.id, db_path=db)
    action_id = _hourly(roster.emerson.id, channel="chat", ref="web-chat-9", session_id="web-chat-9")
    deliver = _fire(action_id, AsyncMock(return_value="Pat wrote back."))
    assert load_messages("web-chat-9", db_path=db) == []
    deliver.assert_called_once()
    assert deliver.call_args.args[0].id == roster.emerson.id


def test_a_chat_shared_since_it_was_set_sends_it_on_their_channel(db: Path, roster: SimpleNamespace) -> None:
    create_session("web-chat-7", "t", _iso(-timedelta(hours=1)), caller_person_id=roster.owner.id, db_path=db)
    action_id = _hourly(roster.owner.id, channel="chat", ref="web-chat-7", session_id="web-chat-7")
    set_shares("web-chat-7", [roster.emerson.id], roster.owner.id, db_path=db)
    deliver = _fire(action_id, AsyncMock(return_value="Your bank statement came in."))
    assert load_messages("web-chat-7", db_path=db) == []
    deliver.assert_called_once()
    assert deliver.call_args.args[0].id == roster.owner.id


@pytest.mark.parametrize(("who", "kept"), [("owner", ""), ("emerson", "finance")])
def test_solo_chat_follow_up_for_the_principal_drops_its_department(
    db: Path, roster: SimpleNamespace, who: str, kept: str
) -> None:
    """A chat follow-up goes to whoever asks there: in solo mode the
    principal's own isn't sent through a department (a card asking them to
    approve a message to themselves); anyone else's keeps it."""
    person = getattr(roster, who)
    create_session("web-chat-5", "t", _iso(-timedelta(hours=1)), caller_person_id=person.id, db_path=db)
    session = Session(session_id="web-chat-5", from_web_chat=True, caller_person_id=person.id, workspace_mode="solo")
    out = _schedule(session, department="finance", repeat="", until="")
    assert out["status"] == "scheduled"
    row = episodic.get_scheduled_action(out["id"])
    assert row is not None and (row.department or "") == kept


def test_a_chat_follow_up_set_aside_says_so_in_that_chat(db: Path, roster: SimpleNamespace) -> None:
    create_session("web-chat-7", "t", _iso(-timedelta(hours=1)), caller_person_id=roster.emerson.id, db_path=db)
    action_id = _hourly(roster.emerson.id, channel="chat", ref="web-chat-7", session_id="web-chat-7")
    action = episodic.get_scheduled_action(action_id)
    assert action is not None
    deliver = AsyncMock(return_value=SimpleNamespace(ok=True, detail="", channel="email"))
    with patch.object(runner, "deliver_to_person", new=deliver):
        asyncio.run(runner._as_setter_said(action, roster.emerson, "dropped"))
    deliver.assert_not_called()
    said = [m["content"] for m in load_messages("web-chat-7", db_path=db)]
    assert len(said) == 1 and "Pat Kim" in said[0]


def test_the_owners_chat_follow_up_with_no_message_is_not_counted_as_sent(
    db: Path, roster: SimpleNamespace
) -> None:
    create_session("web-chat-7", "t", _iso(-timedelta(hours=1)), caller_person_id=roster.owner.id, db_path=db)
    action_id = _hourly(roster.owner.id, channel="chat", ref="web-chat-7", session_id="web-chat-7")
    _fire(action_id, AsyncMock(return_value="  "))
    assert load_messages("web-chat-7", db_path=db) == []
    row = episodic.get_scheduled_action(action_id)
    assert row is not None and row.status != "done"


def test_the_principals_plans_include_ones_queued_with_no_known_caller(db: Path, roster: SimpleNamespace) -> None:
    create_session("web-owner", "t", _iso(-timedelta(hours=1)), db_path=db)  # no caller: the principal's
    hourly = episodic.insert_scheduled_action(
        run_at=_iso(timedelta(minutes=30)), channel="email", channel_ref="olivia@co.example",
        intent_text="Check the inbox.", originating_session_id="web-owner", title="Hourly inbox check",
        repeat="every@1h",
    )
    episodic.insert_scheduled_action(
        run_at=_iso(timedelta(days=1)), channel="email", channel_ref="olivia@co.example",
        intent_text="Saturday follow-up.", originating_session_id="web-owner", title="Saturday follow-up",
    )
    action = episodic.get_scheduled_action(hourly)
    assert action is not None
    assert runner._other_plans(action, roster.owner) == "- Saturday follow-up"
    # A teammate never sees them as theirs.
    assert "Saturday" not in runner._other_plans(action, roster.emerson)


def test_chat_is_never_for_someone_else(db: Path, roster: SimpleNamespace) -> None:
    create_session("web-chat-7", "t", _iso(-timedelta(hours=1)), caller_person_id=roster.owner.id, db_path=db)
    session = Session(session_id="web-chat-7", from_web_chat=True, caller_person_id=roster.owner.id)
    assert "for someone else" in _schedule(session, assigned_to_person_id=roster.emerson.id)["error"]


def test_a_chat_row_with_no_one_to_tell_is_not_counted_as_sent(db: Path, roster: SimpleNamespace) -> None:
    action_id = episodic.insert_scheduled_action(
        run_at=_iso(timedelta(minutes=30)), channel="chat", channel_ref="web-chat-x",
        intent_text="Check the inbox.", originating_session_id="gone-chat",
    )
    [action] = [a for a in episodic.claim_due_actions(datetime.now(UTC) + timedelta(hours=2)) if a.id == action_id]
    chat = AsyncMock(return_value="Something")
    with patch("openexecutive.orchestrator.executive.Executive.chat", new=chat), patch(
        "openexecutive.onboarding.profile_builder.load_or_create_profile",
        return_value=MagicMock(is_empty=lambda: True),
    ), patch("openexecutive.knowledge.retriever.retrieve", return_value=""):
        asyncio.run(runner._execute_action(action, gateway=None))
    chat.assert_not_called()
    row = episodic.get_scheduled_action(action_id)
    assert row is not None and row.status != "done"


def test_a_post_in_chat_moves_it_to_the_top_of_their_chats(db: Path, roster: SimpleNamespace) -> None:
    from openexecutive.memory.session_store import get_session_metadata

    create_session("web-chat-7", "t", _iso(-timedelta(days=7)), caller_person_id=roster.emerson.id, db_path=db)
    before = (get_session_metadata("web-chat-7", db_path=db) or {}).get("updated_at")
    asyncio.run(runner.post_in_chat(roster.emerson, "web-chat-7", "Pat wrote back."))
    after = (get_session_metadata("web-chat-7", db_path=db) or {}).get("updated_at")
    assert after and after != before


def test_a_move_past_the_end_still_runs_and_they_hear_it_wasnt_moved(db: Path, roster: SimpleNamespace) -> None:
    create_session("web-chat-7", "t", _iso(-timedelta(hours=1)), caller_person_id=roster.emerson.id, db_path=db)
    action_id = _hourly(roster.emerson.id, channel="chat", ref="web-chat-7", session_id="web-chat-7")
    [action] = [a for a in episodic.claim_due_actions(datetime.now(UTC) + timedelta(hours=2)) if a.id == action_id]
    with patch("openexecutive.orchestrator.executive.Executive.chat", new=AsyncMock(return_value="Nothing new.")), \
            patch("openexecutive.onboarding.profile_builder.load_or_create_profile",
                  return_value=MagicMock(is_empty=lambda: True)), \
            patch("openexecutive.knowledge.retriever.retrieve", return_value=""), \
            patch.object(runner, "_setter_decision", new_callable=AsyncMock, return_value=(runner.PAST_END, None)):
        asyncio.run(runner._execute_action(action, gateway=None))
    said = [m["content"] for m in load_messages("web-chat-7", db_path=db)]
    assert said[0].startswith("I didn't move this follow-up past when it's set to end")
    assert said[1:] == ["Nothing new."]
    row = episodic.get_scheduled_action(action_id)
    assert row is not None and row.status == "done"
    # Their words count from the notice on, so a retry wouldn't tell them again.
    assert row.read_since and row.read_since > row.created_at


def test_the_owners_chat_follow_up_sent_to_them_anyway_is_posted_once(db: Path, roster: SimpleNamespace) -> None:
    create_session("web-chat-7", "t", _iso(-timedelta(hours=1)), caller_person_id=roster.owner.id, db_path=db)
    action_id = _hourly(roster.owner.id, channel="chat", ref="web-chat-7", session_id="web-chat-7")

    async def chat(self: Any, *, user_message: str, session: Session, **_: Any) -> str:
        assert session.message_for_person_id == roster.owner.id
        session.messages_for_person.append("Dana hasn't replied yet.")
        return "I've sent you a note."

    _fire(action_id, chat)
    assert [m["content"] for m in load_messages("web-chat-7", db_path=db)] == ["Dana hasn't replied yet."]


@pytest.mark.parametrize("chat_id", ["telegram:42", "slack:dm:U1"])
def test_a_chat_apps_conversation_carried_on_here_is_never_the_address(
    db: Path, roster: SimpleNamespace, chat_id: str
) -> None:
    create_session(chat_id, "t", _iso(-timedelta(hours=1)), caller_person_id=roster.emerson.id, db_path=db)
    session = Session(session_id=chat_id, from_web_chat=True, caller_person_id=roster.emerson.id)
    assert "isn't theirs alone" in _schedule(session)["error"]
    deliver = AsyncMock(return_value=SimpleNamespace(ok=True, detail="", channel="email"))
    with patch.object(runner, "deliver_to_person", new=deliver):
        asyncio.run(runner.post_in_chat(roster.emerson, chat_id, "Pat wrote back."))
    deliver.assert_called_once()
    assert load_messages(chat_id, db_path=db) == []


def test_a_chat_with_no_owner_sends_it_on_their_channel(db: Path, roster: SimpleNamespace) -> None:
    create_session("web-old", "t", _iso(-timedelta(days=7)), db_path=db)  # no owner: no one sees it as new
    deliver = AsyncMock(return_value=SimpleNamespace(ok=True, detail="", channel="email"))
    with patch.object(runner, "deliver_to_person", new=deliver):
        asyncio.run(runner.post_in_chat(roster.owner, "web-old", "Pat wrote back."))
    deliver.assert_called_once()
    assert load_messages("web-old", db_path=db) == []


def test_a_move_it_couldnt_make_is_not_shown_to_the_run(db: Path, roster: SimpleNamespace) -> None:
    create_session("web-chat-7", "t", _iso(-timedelta(hours=1)), caller_person_id=roster.owner.id, db_path=db)
    action_id = _hourly(roster.owner.id, channel="chat", ref="web-chat-7", session_id="web-chat-7")
    _said_since(db, roster.owner.id, "move my Saturday call to 10:30")
    [action] = [a for a in episodic.claim_due_actions(datetime.now(UTC) + timedelta(hours=2)) if a.id == action_id]
    prompts: list[str] = []

    async def chat(self: Any, *, user_message: str, **_: Any) -> str:
        prompts.append(user_message)
        return "Nothing new."

    with patch("openexecutive.orchestrator.executive.Executive.chat", new=chat), \
            patch("openexecutive.onboarding.profile_builder.load_or_create_profile",
                  return_value=MagicMock(is_empty=lambda: True)), \
            patch("openexecutive.knowledge.retriever.retrieve", return_value=""), \
            patch.object(runner, "_setter_decision", new_callable=AsyncMock, return_value=(runner.PAST_END, None)):
        asyncio.run(runner._execute_action(action, gateway=None))
    assert prompts and "Saturday" not in prompts[0]


def test_a_retry_after_a_move_it_couldnt_make_still_doesnt_see_the_ask(db: Path, roster: SimpleNamespace) -> None:
    action_id = _hourly(roster.emerson.id)
    _said_since(db, roster.emerson.id, "move my Saturday call to 10:30")
    action = episodic.get_scheduled_action(action_id)
    assert action is not None and "Saturday" in runner._since_lines(action, roster.emerson)
    assert episodic.mark_read_since(action_id, datetime.now(UTC) + timedelta(seconds=1))
    retry = episodic.get_scheduled_action(action_id)
    assert retry is not None
    assert runner._since_lines(retry, roster.emerson) == ""
    assert runner._since_lines(retry, roster.emerson, for_decision=True) == ""


def test_a_post_in_chat_tells_its_listeners(
    db: Path, roster: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """"Notify me" from the app's chat: a deployment hears each message a
    follow-up or reminder posts there, so it can let the person know."""
    heard: list[runner.ChatPost] = []

    async def listener(post: runner.ChatPost) -> None:
        heard.append(post)

    async def broken(post: runner.ChatPost) -> None:
        raise RuntimeError("no phone today")

    monkeypatch.setattr(runner, "_chat_post_listeners", [])
    runner.on_posted_in_chat(broken)
    runner.on_posted_in_chat(listener)
    create_session("web-chat-7", "t", _iso(-timedelta(hours=1)), caller_person_id=roster.emerson.id, db_path=db)
    async def post_and_settle() -> Any:
        result = await runner.post_in_chat(roster.emerson, "web-chat-7", "Storms moved up.", label="Reminder")
        await asyncio.gather(*runner._chat_post_tasks)
        return result

    assert asyncio.run(post_and_settle()).ok
    assert heard == [
        runner.ChatPost(person_id=roster.emerson.id, session_id="web-chat-7", text="Storms moved up.", label="Reminder")
    ]


def test_a_post_that_goes_on_their_channel_instead_tells_no_listener(
    db: Path, roster: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    listener = AsyncMock()
    monkeypatch.setattr(runner, "_chat_post_listeners", [listener])
    create_session("web-old", "t", _iso(-timedelta(days=7)), db_path=db)
    deliver = AsyncMock(return_value=SimpleNamespace(ok=True, detail="", channel="email"))
    with patch.object(runner, "deliver_to_person", new=deliver):
        asyncio.run(runner.post_in_chat(roster.owner, "web-old", "Pat wrote back."))
    listener.assert_not_called()


def test_the_chat_channel_says_it_notifies_only_where_a_deployment_does(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import copy

    from openexecutive.orchestrator import schedule_tools

    monkeypatch.setattr(
        schedule_tools, "SCHEDULE_FOLLOWUP_TOOL", copy.deepcopy(schedule_tools.SCHEDULE_FOLLOWUP_TOOL)
    )

    def words() -> str:
        return str(schedule_tools.SCHEDULE_FOLLOWUP_TOOL["input_schema"]["properties"]["channel"]["description"])

    assert "notify me" not in words()
    schedule_tools.chat_follow_ups_notify()
    schedule_tools.chat_follow_ups_notify()
    assert words().count("notify me") == 1
    assert "never make a card just to notify them" in words()


def test_a_slow_listener_never_holds_the_post(
    db: Path, roster: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The post returns before a slow notifier finishes, so the follow-up is
    marked done at once; one that hangs is given up on."""
    finished: list[str] = []

    async def slow(post: runner.ChatPost) -> None:
        await asyncio.sleep(0.2)
        finished.append("slow")

    async def hangs(post: runner.ChatPost) -> None:
        await asyncio.sleep(60)

    monkeypatch.setattr(runner, "CHAT_POST_LISTENER_TIMEOUT_S", 0.5)
    monkeypatch.setattr(runner, "_chat_post_listeners", [hangs, slow])
    create_session("web-chat-7", "t", _iso(-timedelta(hours=1)), caller_person_id=roster.emerson.id, db_path=db)

    async def post() -> None:
        assert (await runner.post_in_chat(roster.emerson, "web-chat-7", "Storms moved up.")).ok
        assert finished == []
        await asyncio.gather(*runner._chat_post_tasks)
        assert finished == ["slow"]

    asyncio.run(post())


# --------------------------------------------------------------------------- #
# Their phone hears of a follow-up for them, once (scheduler.notices)
# --------------------------------------------------------------------------- #


def _fire_to_self(action_id: int, text: str, *, held: bool = False) -> list[Any]:
    """Run ``action_id`` with the Executive saying ``text``; what reached
    ``notices.to_devices_soon``."""
    from openexecutive.scheduler import notices

    [action] = [a for a in episodic.claim_due_actions(datetime.now(UTC) + timedelta(hours=2)) if a.id == action_id]
    from openexecutive.people import held_messages

    told: list[Any] = []
    ok = SimpleNamespace(ok=True, detail="", channel="email")

    async def send(*args: Any, **kwargs: Any) -> SimpleNamespace:
        if held:
            # The DM handler kept it for their quiet hours.
            held_messages._tracked.get().append(7)
        return ok

    with patch("openexecutive.orchestrator.executive.Executive.chat", new=AsyncMock(return_value=text)), patch(
        "openexecutive.onboarding.profile_builder.load_or_create_profile",
        return_value=MagicMock(is_empty=lambda: True),
    ), patch("openexecutive.knowledge.retriever.retrieve", return_value=""), patch.object(
        runner, "_setter_decision", new_callable=AsyncMock, return_value=("", None),
    ), patch.object(runner, "_send_on_plan", new=send), patch.object(
        notices, "to_devices_soon", new=lambda person, note: told.append((person.id, note)),
    ):
        asyncio.run(runner._execute_action(action, gateway=None))
    return told


def test_a_follow_up_for_them_in_a_chat_app_reaches_their_phone_once(db: Path, roster: SimpleNamespace) -> None:
    # Set by Emerson to their own Telegram: a follow-up for them.
    people_store.upsert_person(
        full_name="Emerson Cole", email="emerson@co.example", telegram_chat_id="555", person_id=roster.emerson.id,
    )
    people_registry.invalidate()
    action_id = _hourly(roster.emerson.id, channel="telegram", ref="555")
    told = _fire_to_self(action_id, "Pat wrote back about pickup.")
    assert len(told) == 1
    person_id, note = told[0]
    assert person_id == roster.emerson.id and note.detail == "Pat wrote back about pickup."


def test_a_follow_up_back_in_the_apps_chat_isnt_sent_to_the_phone_again(db: Path, roster: SimpleNamespace) -> None:
    # The chat post tells the phone itself (on_posted_in_chat); not twice.
    create_session("web-chat-7", "t", _iso(-timedelta(hours=1)), caller_person_id=roster.emerson.id, db_path=db)
    action_id = _hourly(roster.emerson.id, channel="chat", ref="web-chat-7", session_id="web-chat-7")
    assert _fire_to_self(action_id, "Nothing new from Pat Kim.") == []


def test_a_chat_that_is_gone_reaches_their_phone_and_goes_as_written(db: Path, roster: SimpleNamespace) -> None:
    from openexecutive.scheduler import notices

    took: list[str] = []

    async def devices(person: Any, note: Any, line: str) -> int:
        took.append(note.detail)
        return 1

    notices.plug(devices=devices)
    try:
        deliver = AsyncMock(return_value=SimpleNamespace(ok=True, detail="", channel="email"))
        with patch.object(runner, "deliver_to_person", new=deliver):
            asyncio.run(runner.post_in_chat(roster.emerson, "deleted-chat", "Your reminder: call Sam\n\nYou set it on Dec 4."))
    finally:
        notices.unplug()
    assert took == ["Your reminder: call Sam\n\nYou set it on Dec 4."]
    deliver.assert_called_once()
    assert deliver.call_args.args[1] == "Your reminder: call Sam\n\nYou set it on Dec 4."


def test_a_follow_up_held_for_their_quiet_hours_doesnt_reach_their_phone_now(
    db: Path, roster: SimpleNamespace,
) -> None:
    people_store.upsert_person(
        full_name="Emerson Cole", email="emerson@co.example", telegram_chat_id="555", person_id=roster.emerson.id,
    )
    people_registry.invalidate()
    action_id = _hourly(roster.emerson.id, channel="telegram", ref="555")
    assert _fire_to_self(action_id, "Pat wrote back about pickup.", held=True) == []
