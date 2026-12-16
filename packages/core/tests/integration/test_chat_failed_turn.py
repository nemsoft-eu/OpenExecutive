"""A chat turn that fails keeps the person's message and says it failed."""
from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openexecutive.api.routes import chat as chat_route
from openexecutive.memory import episodic, session_store
from openexecutive.memory.company_profile import CompanyProfile


@pytest.fixture(autouse=True)
def _reset_route_state() -> None:
    chat_route._sessions.clear()


@pytest.fixture()
def temp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    db_path = Path("./episodic_memory.db").resolve()
    monkeypatch.setattr(episodic, "DB_PATH", db_path)
    monkeypatch.setattr(session_store, "DB_PATH", db_path)
    episodic.initialize_db(db_path)
    return db_path


@pytest.fixture()
def patched_deps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    from openexecutive.knowledge import retriever
    from openexecutive.onboarding import profile_builder
    from openexecutive.utils import session_title

    monkeypatch.setattr(profile_builder, "load_or_create_profile", lambda: CompanyProfile())
    monkeypatch.setattr(retriever, "retrieve", lambda **_k: "")

    async def _no_title(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(session_title, "generate_session_title", _no_title)


def _failing(partial: str) -> type:
    from openexecutive.orchestrator import executive as exec_mod

    class _Failing:
        _THINKING = exec_mod.Executive._THINKING

        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def stream_chat(self, **_kwargs: Any) -> AsyncIterator[str]:
            if partial:
                yield partial
            raise RuntimeError("400 from the model provider")

        async def stream_chat_with_committee(self, **_kwargs: Any) -> AsyncIterator[Any]:
            raise RuntimeError("unused")
            yield ""  # pragma: no cover

    return _Failing


def _events(body: str) -> list[dict[str, Any]]:
    return [json.loads(line[len("data: "):]) for line in body.splitlines() if line.startswith("data: ")]


@pytest.mark.parametrize("partial", ["", "I opened Disney's resort search."])
def test_failed_turn_keeps_message_and_says_it_failed(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch, partial: str
) -> None:
    from openexecutive.orchestrator import executive as exec_mod

    monkeypatch.setattr(exec_mod, "Executive", _failing(partial))
    app = FastAPI()
    app.include_router(chat_route.router)

    resp = TestClient(app).post("/chat", json={"message": "Use your browser"})

    assert resp.status_code == 200
    events = _events(resp.text)
    assert not [e for e in events if e.get("type") == "error"]
    done = next(e for e in events if e.get("type") == "done")
    assert done.get("message_id")
    assert any(
        e.get("type") == "chunk" and chat_route.FAILED_TURN_NOTE in e.get("content", "") for e in events
    )
    history = session_store.load_messages(done["session_id"], db_path=temp_db)
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert history[0]["content"] == "Use your browser"
    assert history[1]["content"].endswith(chat_route.FAILED_TURN_NOTE)
    assert history[1]["content"].startswith(partial or chat_route.FAILED_TURN_NOTE)


async def test_background_drain_hears_a_failed_turn_as_not_answered() -> None:
    """An approved card's run must not read a failed turn's saved note as done."""

    async def _body() -> AsyncIterator[str]:
        yield 'data: {"type": "chunk", "content": "note"}\n\n'
        yield 'data: {"type": "done", "session_id": "s", "message_id": 3, "failed": true}\n\n'

    heard: list[bool] = []
    await chat_route._drain_background_turn(_body(), "s", heard.append)
    assert heard == [False]


def test_failed_turn_done_frame_is_marked_failed(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from openexecutive.orchestrator import executive as exec_mod

    monkeypatch.setattr(exec_mod, "Executive", _failing(""))
    app = FastAPI()
    app.include_router(chat_route.router)
    events = _events(TestClient(app).post("/chat", json={"message": "hi"}).text)
    assert next(e for e in events if e.get("type") == "done").get("failed") is True


def test_reply_save_that_breaks_keeps_the_message_once(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reply's save breaks after the person's row is in: the retry saves
    the note but never the person's message a second time."""
    import sqlite3

    from openexecutive.orchestrator import executive as exec_mod

    class _Answers:
        _THINKING = exec_mod.Executive._THINKING

        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def stream_chat(self, **_kwargs: Any) -> AsyncIterator[str]:
            yield "Fine answer."

    monkeypatch.setattr(exec_mod, "Executive", _Answers)
    real_save = session_store.save_message
    broke: list[bool] = []

    def _save(session_id: str, role: str, content: str, *args: Any, **kwargs: Any) -> Any:
        if role == "assistant" and not broke:
            broke.append(True)
            raise sqlite3.OperationalError("database is locked")
        return real_save(session_id, role, content, *args, **kwargs)

    monkeypatch.setattr(session_store, "save_message", _save)
    app = FastAPI()
    app.include_router(chat_route.router)

    events = _events(TestClient(app).post("/chat", json={"message": "Hello there"}).text)

    done = next(e for e in events if e.get("type") == "done")
    assert done.get("failed") is True
    history = session_store.load_messages(done["session_id"], db_path=temp_db)
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert history[0]["content"] == "Hello there"
    assert history[1]["content"].endswith(chat_route.FAILED_TURN_NOTE)


def test_reply_that_never_saves_does_not_ask_to_resend(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    import sqlite3

    from openexecutive.orchestrator import executive as exec_mod

    class _Answers:
        _THINKING = exec_mod.Executive._THINKING

        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def stream_chat(self, **_kwargs: Any) -> AsyncIterator[str]:
            yield "Fine answer."

    monkeypatch.setattr(exec_mod, "Executive", _Answers)
    real_save = session_store.save_message

    def _save(session_id: str, role: str, content: str, *args: Any, **kwargs: Any) -> Any:
        if role == "assistant":
            raise sqlite3.OperationalError("database is locked")
        return real_save(session_id, role, content, *args, **kwargs)

    monkeypatch.setattr(session_store, "save_message", _save)
    app = FastAPI()
    app.include_router(chat_route.router)

    events = _events(TestClient(app).post("/chat", json={"message": "Hello there"}).text)

    error = next(e for e in events if e.get("type") == "error")
    assert error["message"] == chat_route.FAILED_TURN_NOTE
    history = session_store.load_messages(error["session_id"], db_path=temp_db)
    assert [m["role"] for m in history] == ["user"]


def test_failure_mid_rewrite_streams_the_first_reply_back(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from openexecutive.orchestrator import executive as exec_mod

    class _Rewrites:
        _THINKING = exec_mod.Executive._THINKING

        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def stream_chat(self, **_kwargs: Any) -> AsyncIterator[Any]:
            yield "Draft A"
            yield {"type": "rewrite"}
            raise RuntimeError("400 from the model provider")

    monkeypatch.setattr(exec_mod, "Executive", _Rewrites)
    app = FastAPI()
    app.include_router(chat_route.router)

    events = _events(TestClient(app).post("/chat", json={"message": "hi"}).text)

    expected = f"Draft A\n\n{chat_route.FAILED_TURN_NOTE}"
    chunks = [e for e in events if e.get("type") == "chunk"]
    assert chunks[-1]["content"] == expected
    done = next(e for e in events if e.get("type") == "done")
    history = session_store.load_messages(done["session_id"], db_path=temp_db)
    assert history[-1]["content"] == expected


def test_a_second_look_saves_the_first_reply_with_the_new_one(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from openexecutive.orchestrator import executive as exec_mod

    class _LooksAgain:
        _THINKING = exec_mod.Executive._THINKING

        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def stream_chat(self, **_kwargs: Any) -> AsyncIterator[Any]:
            yield "Delivery is on the 14th."
            yield {"type": "second_look", "claim": "on the 14th"}
            yield {"type": "rewrite"}
            yield "Delivery is on the 18th."
            # A tidy-up after it is not what they saw first.
            yield {"type": "rewrite"}
            yield "Delivery is on the 18th!"

    monkeypatch.setattr(exec_mod, "Executive", _LooksAgain)
    seen: list[tuple[str, str, str]] = []

    async def _matters(first: str, second: str, claim: str = "") -> bool:
        seen.append((first, second, claim))
        return True

    monkeypatch.setattr(chat_route.claim_check, "rewrite_matters", _matters)
    app = FastAPI()
    app.include_router(chat_route.router)

    events = _events(TestClient(app).post("/chat", json={"message": "When?"}).text)

    assert {"type": "second_look", "claim": "on the 14th"} in events
    done = next(e for e in events if e.get("type") == "done")
    reply = session_store.load_messages(done["session_id"], db_path=temp_db)[-1]
    assert reply["content"] == "Delivery is on the 18th!"
    assert reply["edited_from"] == "Delivery is on the 14th."
    assert seen == [("Delivery is on the 14th.", "Delivery is on the 18th!", "on the 14th")]


def test_a_second_look_that_only_rewords_keeps_the_first_reply(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from openexecutive.orchestrator import executive as exec_mod

    class _Rewords:
        _THINKING = exec_mod.Executive._THINKING

        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def stream_chat(self, **_kwargs: Any) -> AsyncIterator[Any]:
            yield "Noted: you leave Monday. Monday looks better."
            yield {"type": "second_look"}
            yield {"type": "rewrite"}
            yield "You now leave Monday. That's a better day to drive."

    async def _same_facts(_first: str, _second: str, _claim: str = "") -> bool:
        return False

    monkeypatch.setattr(exec_mod, "Executive", _Rewords)
    monkeypatch.setattr(chat_route.claim_check, "rewrite_matters", _same_facts)
    app = FastAPI()
    app.include_router(chat_route.router)

    events = _events(TestClient(app).post("/chat", json={"message": "Leaving Monday"}).text)

    first = "Noted: you leave Monday. Monday looks better."
    # Every page ends on the first reply: it is sent back whole.
    tail = [e for e in events if e.get("type") in ("rewrite", "chunk")][-2:]
    assert tail[0]["type"] == "rewrite"
    assert tail[1]["content"] == first
    done = next(e for e in events if e.get("type") == "done")
    reply = session_store.load_messages(done["session_id"], db_path=temp_db)[-1]
    assert reply["content"] == first
    assert "edited_from" not in reply


def test_a_second_look_that_changes_nothing_is_not_edited(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from openexecutive.orchestrator import executive as exec_mod

    class _Same:
        _THINKING = exec_mod.Executive._THINKING

        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def stream_chat(self, **_kwargs: Any) -> AsyncIterator[Any]:
            yield "Same answer."
            yield {"type": "second_look"}
            yield {"type": "rewrite"}
            yield "Same answer."

    monkeypatch.setattr(exec_mod, "Executive", _Same)
    app = FastAPI()
    app.include_router(chat_route.router)

    events = _events(TestClient(app).post("/chat", json={"message": "hi"}).text)

    done = next(e for e in events if e.get("type") == "done")
    reply = session_store.load_messages(done["session_id"], db_path=temp_db)[-1]
    assert "edited_from" not in reply



def test_a_stop_while_the_rewrite_is_compared_keeps_the_new_reply(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    stop = asyncio.Event()
    stop.set()

    async def _slow(_first: str, _second: str, _claim: str = "") -> bool:
        await asyncio.sleep(30)
        return True

    monkeypatch.setattr(chat_route.claim_check, "rewrite_matters", _slow)
    assert asyncio.run(chat_route._rewrite_matters_or_stop("a", "b", "", stop)) is True

    async def _fast(_first: str, _second: str, _claim: str = "") -> bool:
        return False

    monkeypatch.setattr(chat_route.claim_check, "rewrite_matters", _fast)
    assert asyncio.run(chat_route._rewrite_matters_or_stop("a", "b", "", asyncio.Event())) is False
    assert asyncio.run(chat_route._rewrite_matters_or_stop("a", "b", "", None)) is False


def test_a_kept_first_reply_is_what_the_live_session_holds(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    from openexecutive.orchestrator import executive as exec_mod

    held: dict[str, Any] = {}

    class _RewordsAndKeeps:
        _THINKING = exec_mod.Executive._THINKING

        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def stream_chat(self, **kwargs: Any) -> AsyncIterator[Any]:
            session = kwargs["session"]
            held["session"] = session
            yield "Leave at 8 AM, not 6."
            yield {"type": "second_look", "claim": "not 6"}
            yield {"type": "rewrite"}
            yield "Leave around 8 AM rather than 6."
            # As the Executive's own post-turn block does.
            session.add_user_message(kwargs["user_message"])
            session.add_assistant_message("Leave around 8 AM rather than 6.")

    async def _same(_first: str, _second: str, _claim: str = "") -> bool:
        return False

    monkeypatch.setattr(exec_mod, "Executive", _RewordsAndKeeps)
    monkeypatch.setattr(chat_route.claim_check, "rewrite_matters", _same)
    app = FastAPI()
    app.include_router(chat_route.router)

    events = _events(TestClient(app).post("/chat", json={"message": "When?"}).text)

    done = next(e for e in events if e.get("type") == "done")
    reply = session_store.load_messages(done["session_id"], db_path=temp_db)[-1]
    assert reply["content"] == "Leave at 8 AM, not 6."
    history = held["session"].conversation_history
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert history[-1]["content"] == "Leave at 8 AM, not 6."
