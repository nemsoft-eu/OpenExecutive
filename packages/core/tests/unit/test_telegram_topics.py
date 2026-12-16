"""Telegram forum topics (#1260, part 1).

A message posted in a topic of a forum group is answered in that topic, and
each topic is a conversation of its own. Private chats, plain groups and a
forum group's General topic keep the chat's own stream, as before topics.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openexecutive.integrations import telegram_bot
from openexecutive.integrations.telegram_bot import _reply_context, _topic_id, stream_id
from openexecutive.memory.conversation_ids import base_session_id, is_rolling

TOKEN = "123456789:AAH" + "x" * 32
GROUP = -1001234567890


@pytest.fixture(autouse=True)
def _telegram_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.delenv("TELEGRAM_WEBHOOK_SECRET", raising=False)
    monkeypatch.setattr("openexecutive.audit.log_event", lambda *a, **kw: None)


def _message(**extra: Any) -> dict[str, Any]:
    return {
        "message_id": 9,
        "chat": {"id": GROUP, "type": "supergroup", "is_forum": True},
        "from": {"id": 42, "first_name": "Maya"},
        "text": "Where is the Q3 forecast?",
        **extra,
    }


# --- which messages are in a topic ---------------------------------------


def test_a_topic_message_names_its_topic() -> None:
    assert _topic_id(_message(is_topic_message=True, message_thread_id=17)) == 17


def test_a_reply_thread_in_a_plain_group_is_not_a_topic() -> None:
    # Telegram sets message_thread_id on any reply thread; only
    # is_topic_message marks a forum topic.
    assert _topic_id(_message(message_thread_id=17)) is None


def test_general_and_private_chats_have_no_topic() -> None:
    assert _topic_id(_message()) is None
    assert _topic_id({"chat": {"id": 7, "type": "private"}, "text": "hi"}) is None


@pytest.mark.parametrize("thread", ["17", True, 0, -3, None, 1.5, 2**31, 10**400])
def test_a_malformed_thread_id_is_no_topic(thread: Any) -> None:
    assert _topic_id(_message(is_topic_message=True, message_thread_id=thread)) is None


# --- one conversation per topic ------------------------------------------


def test_each_topic_is_its_own_stream() -> None:
    assert stream_id(GROUP) == f"telegram:{GROUP}"
    assert stream_id(GROUP, 17) == f"telegram:{GROUP}:t17"
    assert stream_id(GROUP, 17) != stream_id(GROUP, 18)
    assert stream_id(777) == "telegram:777"


def test_a_topic_stream_is_cut_into_conversations_like_the_chat() -> None:
    topic = stream_id(GROUP, 17)
    assert is_rolling(topic) and is_rolling(f"{topic}~2")
    assert base_session_id(f"{topic}~3") == topic


def test_a_topic_and_a_later_conversation_stay_apart_in_honcho() -> None:
    from openexecutive.memory.honcho_client import _safe_honcho_id

    assert _safe_honcho_id(stream_id(GROUP, 5)) != _safe_honcho_id(f"{stream_id(GROUP)}~5")


def test_a_lock_is_not_kept_once_no_turn_holds_it() -> None:
    import gc

    telegram_bot._chat_lock(GROUP, 99)
    gc.collect()
    assert stream_id(GROUP, 99) not in telegram_bot._chat_locks


def test_topics_do_not_wait_on_each_other() -> None:
    assert telegram_bot._chat_lock(GROUP, 17) is telegram_bot._chat_lock(GROUP, 17)
    assert telegram_bot._chat_lock(GROUP, 17) is not telegram_bot._chat_lock(GROUP, 18)
    assert telegram_bot._chat_lock(GROUP, 17) is not telegram_bot._chat_lock(GROUP)


def test_the_topics_opening_post_is_not_a_reply() -> None:
    # In a forum, a message that answers nothing still carries the topic's
    # creation message as reply_to_message; that is not a quote to add.
    opening = {"message_id": 17, "from": {"id": 42}, "forum_topic_created": {"name": "Finance"}}
    assert _reply_context(_message(is_topic_message=True, message_thread_id=17, reply_to_message=opening), TOKEN) == ""


# --- sending into the topic ----------------------------------------------


class _Resp:
    is_error = False
    status_code = 200
    text = ""

    def json(self) -> dict[str, Any]:
        return {"result": {"message_id": 1}}


def _capture(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    sent: list[dict[str, Any]] = []

    class Client:
        async def post(self, url: str, json: dict[str, Any]) -> _Resp:
            sent.append(json)
            return _Resp()

    monkeypatch.setattr(telegram_bot, "_get_http_client", lambda: Client())
    return sent


def test_a_message_goes_into_the_topic(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = _capture(monkeypatch)
    asyncio.run(telegram_bot.send_message(TOKEN, GROUP, "In Finance.", topic_id=17))
    asyncio.run(telegram_bot.send_message(TOKEN, GROUP, "In General."))
    assert sent[0]["message_thread_id"] == 17
    assert "message_thread_id" not in sent[1]


def test_every_chunk_of_a_long_reply_goes_into_the_topic(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = _capture(monkeypatch)
    asyncio.run(telegram_bot.send_message(TOKEN, GROUP, ("para\n\n" * 600).strip(), topic_id=17))
    assert len(sent) > 1 and all(p["message_thread_id"] == 17 for p in sent)


def test_a_card_goes_into_the_topic(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = _capture(monkeypatch)
    options = (("Approve", "a"), ("Skip", "s"))
    asyncio.run(telegram_bot.send_card(TOKEN, GROUP, 5, "Book it?", options=options, topic_id=17))
    asyncio.run(telegram_bot.send_card(TOKEN, 777, 5, "Book it?", options=options))
    assert sent[0]["message_thread_id"] == 17 and sent[0]["reply_markup"]
    assert "message_thread_id" not in sent[1]


# --- the webhook hands the topic to the turn -----------------------------


def _post(update: dict[str, Any]) -> tuple[AsyncMock, AsyncMock]:
    process, fresh = AsyncMock(), AsyncMock()
    app = FastAPI()
    app.include_router(telegram_bot.router)
    with (
        patch("openexecutive.people.store.find_person_by_telegram_chat_id", return_value=object()),
        patch.object(telegram_bot, "_process_and_reply", new=process),
        patch.object(telegram_bot, "_start_fresh_and_reply", new=fresh),
    ):
        assert TestClient(app).post("/webhook/telegram", json=update).status_code == 200
    return process, fresh


def test_the_webhook_hands_the_topic_to_the_turn() -> None:
    process, _ = _post({"message": _message(is_topic_message=True, message_thread_id=17)})
    assert process.await_args.kwargs["topic_id"] == 17


def test_a_message_in_general_has_no_topic() -> None:
    process, _ = _post({"message": _message()})
    assert process.await_args.kwargs["topic_id"] is None


def test_new_in_a_topic_starts_over_only_there() -> None:
    _, fresh = _post({"message": _message(is_topic_message=True, message_thread_id=17, text="/new")})
    assert fresh.await_args.kwargs["topic_id"] == 17


# --- the whole turn, end to end ------------------------------------------


def test_a_turn_in_a_topic_is_kept_and_answered_there(monkeypatch: pytest.MonkeyPatch) -> None:
    streams: list[str] = []
    sends: list[tuple[int, str, int | None]] = []
    cards: list[int | None] = []
    turns: list[Any] = []

    def conversation_for(stream: str) -> str:
        streams.append(stream)
        return stream

    async def send_message(token: str, chat_id: int, text: str, *, topic_id: int | None = None) -> None:
        sends.append((chat_id, text, topic_id))

    async def send_cards(token: str, chat_id: int, ids: list[int], topic_id: int | None = None) -> None:
        cards.append(topic_id)

    async def run(turn: Any) -> Any:
        turns.append(turn)
        return SimpleNamespace(
            response="It's in the Finance drive.", cards=[3], person_id=None,
            session=SimpleNamespace(created_at=SimpleNamespace(isoformat=lambda: "2026-12-10T00:00:00")),
        )

    monkeypatch.setattr("openexecutive.integrations.conversations.conversation_for", conversation_for)
    monkeypatch.setattr("openexecutive.people.store.find_person_by_telegram_chat_id", lambda *a, **kw: None)
    monkeypatch.setattr("openexecutive.workflows.inbound_resolver.resolve_and_acknowledge", AsyncMock(return_value=False))
    monkeypatch.setattr("openexecutive.alerts.pipeline.schedule_chat_message_evaluation", lambda **kw: None)
    monkeypatch.setattr("openexecutive.integrations.channel_turn.run", run)
    monkeypatch.setattr("openexecutive.integrations.channel_turn.save_turn", lambda **kw: False)
    monkeypatch.setattr(telegram_bot, "send_message", send_message)
    monkeypatch.setattr(telegram_bot, "_send_cards", send_cards)

    asyncio.run(telegram_bot._process_and_reply(
        message_text="Where is the Q3 forecast?", sender_name="Maya", chat_id=GROUP,
        message_id=9, token=TOKEN, topic_id=17,
    ))

    topic = f"telegram:{GROUP}:t17"
    assert streams and set(streams) == {topic}
    assert turns[0].session_id == topic
    # Access is still the group's: the roster and the channel ref name the chat.
    assert turns[0].channel_ref == str(GROUP) and turns[0].is_dm is False
    assert [(c, t) for c, _, t in sends] == [(GROUP, 17)]
    assert cards == [17]
