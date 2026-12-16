"""POST /chat/background: a new chat answered on the server to the end."""
from __future__ import annotations

import asyncio
import collections
import contextlib
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from openexecutive.api.routes import chat as chat_route
from openexecutive.memory import episodic, session_store
from openexecutive.memory.company_profile import CompanyProfile


@pytest.fixture(autouse=True)
def _reset_route_state() -> None:
    chat_route._sessions.clear()
    chat_route._background_counts.clear()
    chat_route._background_tasks.clear()
    chat_route._background_waiters.clear()
    chat_route._queued_turns.clear()
    chat_route._queued_asks.clear()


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


def _executive(monkeypatch: pytest.MonkeyPatch, release: asyncio.Event | None = None) -> dict[str, Any]:
    """An Executive that answers in two pieces, optionally waiting on
    `release` between them, and records what it was asked."""
    from openexecutive.orchestrator import executive as exec_mod

    seen: dict[str, Any] = {}

    class _Exec:
        _THINKING = exec_mod.Executive._THINKING

        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def stream_chat(self, *, user_message: str, **kwargs: Any) -> AsyncIterator[str]:
            seen["message"] = user_message
            seen["memory_text"] = kwargs.get("memory_text")
            session = kwargs.get("session")
            seen["background"] = getattr(session, "carried_background", "")
            seen["source"] = getattr(session, "carried_source", "")
            yield "Done: "
            if release is not None:
                await release.wait()
            yield "sent the plan to Finance."

        async def stream_chat_with_committee(self, **_kwargs: Any) -> AsyncIterator[str]:
            yield "unused"

    monkeypatch.setattr(exec_mod, "Executive", _Exec)
    return seen


def _wait_for_answer(session_id: str, db_path: Path) -> list[dict[str, Any]]:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        history = session_store.load_messages(session_id, db_path=db_path)
        if any(m["role"] == "assistant" for m in history):
            return history
        time.sleep(0.05)
    raise AssertionError("the background turn never saved its answer")


def test_background_turn_answers_and_saves_without_a_reader(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = _executive(monkeypatch)
    app = FastAPI()
    app.include_router(chat_route.router)
    with TestClient(app) as client:
        resp = client.post(
            "/chat/background",
            json={"message": "I've approved this proposal. Do the work.", "memory_text": "Approved: Q1 plan"},
        )
        assert resp.status_code == 202
        session_id = resp.json()["session_id"]
        history = _wait_for_answer(session_id, temp_db)

    assert [m["role"] for m in history] == ["user", "assistant"]
    assert history[0]["content"] == "I've approved this proposal. Do the work."
    assert history[1]["content"] == "Done: sent the plan to Finance."
    assert seen["memory_text"] == "Approved: Q1 plan"


def test_background_turn_keeps_going_when_the_request_reports_a_disconnect(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A /chat turn stops when its client goes; a background one must not,
    whatever the original request would say."""

    async def _gone(self: Any) -> bool:
        return True

    # The caller's own request reports the client gone; the route must not ask it.
    monkeypatch.setattr("starlette.requests.Request.is_disconnected", _gone)
    _executive(monkeypatch)
    app = FastAPI()
    app.include_router(chat_route.router)
    with TestClient(app) as client:
        resp = client.post("/chat/background", json={"message": "Go ahead."})
        assert resp.status_code == 202
        history = _wait_for_answer(resp.json()["session_id"], temp_db)
    assert history[-1]["content"] == "Done: sent the plan to Finance."


def test_a_turn_past_the_running_ones_waits_its_turn(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing asked for is turned away: past the turns that run at once, a
    turn waits (Working now shows it) and starts when one of them ends."""
    app = FastAPI()
    app.include_router(chat_route.router)
    with TestClient(app) as client:
        release = client.portal.call(asyncio.Event)  # bound to the app's loop
        _executive(monkeypatch, release)
        ids = []
        for _ in range(chat_route._BACKGROUND_TURNS_PER_CALLER):
            resp = client.post("/chat/background", json={"message": "Go ahead."})
            assert resp.status_code == 202
            ids.append(resp.json()["session_id"])
        assert len(set(ids)) == len(ids)
        more = client.post("/chat/background", json={"message": "One more."})
        assert more.status_code == 202
        waiting = more.json()["session_id"]
        # The web chat shows "Starts soon", not Open: nothing to open yet.
        assert more.json()["waits"] is True
        assert [sid for sid, _ in chat_route.queued_turns(None)] == [waiting]
        assert chat_route.queued_turns(None)[0][1] == "One more."
        # The same ask sent again while it waits (a retry, a double tap) is
        # the turn already waiting, not another one.
        again = client.post("/chat/background", json={"message": "One more."})
        assert again.status_code == 202
        assert again.json()["session_id"] == waiting
        assert len(chat_route.queued_turns(None)) == 1
        # The same words in a chat of theirs are another ask, not that one.
        elsewhere = client.post("/chat/background", json={"message": "One more.", "session_id": ids[0]})
        assert elsewhere.status_code == 202
        assert elsewhere.json()["session_id"] == ids[0]
        assert len(chat_route.queued_turns(None)) == 2
        client.portal.call(release.set)
        for session_id in [*ids, waiting]:
            _wait_for_answer(session_id, temp_db)
        # One turn ran for the ask sent twice.
        user_rows = [m for m in session_store.load_messages(waiting, db_path=temp_db) if m["role"] == "user"]
        assert len(user_rows) == 1
        deadline = time.monotonic() + 5
        while (chat_route._background_counts or chat_route._queued_turns) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert chat_route._background_counts == {}
        assert chat_route._background_waiters == {}
        assert chat_route._queued_turns == {}
        assert chat_route._queued_asks == {}


def test_deleting_the_chat_a_turn_waits_for_calls_it_off(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A waiting turn can be called off: deleting the chat it is for (which
    has no saved row yet) answers 204, and it never runs."""
    from openexecutive.api.routes import sessions as sessions_route

    app = FastAPI()
    app.include_router(chat_route.router)
    app.include_router(sessions_route.router)
    with TestClient(app) as client:
        release = client.portal.call(asyncio.Event)
        seen = _executive(monkeypatch, release)
        ids = [
            client.post("/chat/background", json={"message": f"Go {i}."}).json()["session_id"]
            for i in range(chat_route._BACKGROUND_TURNS_PER_CALLER)
        ]
        waiting = client.post("/chat/background", json={"message": "Never mind this one."}).json()["session_id"]
        assert [sid for sid, _ in chat_route.queued_turns(None)] == [waiting]
        assert client.delete(f"/sessions/{waiting}").status_code == 204
        deadline = time.monotonic() + 5
        while chat_route.queued_turns(None) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert chat_route.queued_turns(None) == []
        client.portal.call(release.set)
        for session_id in ids:
            _wait_for_answer(session_id, temp_db)
        deadline = time.monotonic() + 5
        while chat_route._background_counts and time.monotonic() < deadline:
            time.sleep(0.05)
    assert seen.get("message") != "Never mind this one."
    assert not session_store.load_messages(waiting, db_path=temp_db)
    assert chat_route._background_counts == {}
    assert chat_route._queued_tasks == {}


def test_deleting_a_chat_calls_off_everyones_turn_waiting_for_it(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The person who may delete a chat deletes it for everyone: a turn
    someone else (a member it was shared with) has waiting for it is called
    off too, so it can't make the chat anew under them once it starts."""
    from openexecutive.api.routes import sessions as sessions_route

    app = FastAPI()
    app.include_router(chat_route.router)
    app.include_router(sessions_route.router)
    with TestClient(app) as client:
        _executive(monkeypatch)
        sid = client.post("/chat/background", json={"message": "Plan the offsite."}).json()["session_id"]
        _wait_for_answer(sid, temp_db)

        async def _waits() -> None:
            await asyncio.Event().wait()

        async def _queue_theirs() -> asyncio.Task[None]:
            return asyncio.create_task(_waits())

        task = client.portal.call(_queue_theirs)
        monkeypatch.setitem(chat_route._queued_turns, "theirs-key", (7, sid, "Plan the offsite"))
        monkeypatch.setitem(chat_route._queued_tasks, "theirs-key", task)
        assert client.delete(f"/sessions/{sid}").status_code == 204

        async def _settle() -> bool:
            with contextlib.suppress(asyncio.CancelledError):
                await task
            return task.cancelled()

        assert client.portal.call(_settle)


def test_a_tap_on_a_card_runs_at_once_past_the_running_ones(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A card's Approve or a Home offer's Do it (``on_finished``) starts now:
    its "working" state and lost-run timer start when it is tapped."""

    app = FastAPI()
    app.include_router(chat_route.router)

    @app.post("/tap")
    async def _tap(request: Request) -> dict[str, str]:
        sid = await chat_route.start_background_turn(
            request, message="Approved: send it", notes_text="", on_finished=lambda _ok: None
        )
        return {"session_id": sid}

    with TestClient(app) as client:
        release = client.portal.call(asyncio.Event)
        _executive(monkeypatch, release)
        ids = [
            client.post("/chat/background", json={"message": f"Go {i}."}).json()["session_id"]
            for i in range(chat_route._BACKGROUND_TURNS_PER_CALLER)
        ]
        tapped = client.post("/tap").json()["session_id"]
        assert chat_route.queued_turns(None) == []
        deadline = time.monotonic() + 5
        while not chat_route.turn_running(tapped) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert chat_route.turn_running(tapped)
        client.portal.call(release.set)
        for session_id in [*ids, tapped]:
            _wait_for_answer(session_id, temp_db)
        deadline = time.monotonic() + 5
        while chat_route._background_counts and time.monotonic() < deadline:
            time.sleep(0.05)
        assert chat_route._background_counts == {}


def test_a_line_typed_on_a_card_waits_its_turn_past_the_running_ones(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Card talk is the person typing: past the turns running it waits its
    turn (``run_now=False``), and its card's working line is no lost run
    meanwhile. It then runs and reports back."""
    from datetime import UTC, datetime, timedelta

    from openexecutive.alerts import card_talk

    app = FastAPI()
    app.include_router(chat_route.router)
    done: list[bool] = []

    @app.post("/say")
    async def _say(request: Request) -> dict[str, str]:
        sid = await chat_route.start_background_turn(
            request, message="What did they say?", notes_text="What did they say?",
            on_finished=done.append, run_now=False,
        )
        return {"session_id": sid}

    with TestClient(app) as client:
        release = client.portal.call(asyncio.Event)
        _executive(monkeypatch, release)
        ids = [
            client.post("/chat/background", json={"message": f"Go {i}."}).json()["session_id"]
            for i in range(chat_route._BACKGROUND_TURNS_PER_CALLER)
        ]
        said = client.post("/say").json()["session_id"]
        assert [sid for sid, _ in chat_route.queued_turns(None)] == [said]
        assert chat_route.turn_waiting(said) and not chat_route.turn_running(said)
        a_while_ago = (datetime.now(UTC) - timedelta(seconds=card_talk.TALK_ORPHAN_S + 5)).isoformat()
        assert not card_talk._stale(a_while_ago, said)
        long_ago = (datetime.now(UTC) - timedelta(seconds=card_talk.TALK_STALE_S + 5)).isoformat()
        assert not card_talk._stale(long_ago, said)
        # Once it starts after that long a wait, it is running, not stopped.
        monkeypatch.setitem(chat_route._session_turn_users, "running-late", 1)
        monkeypatch.setitem(chat_route._turn_started, "running-late", time.time() - 60)
        assert not card_talk._stale(long_ago, "running-late")
        # One stuck running past the limit since it started reads as stopped.
        monkeypatch.setitem(chat_route._turn_started, "running-late", time.time() - card_talk.TALK_STALE_S - 5)
        assert card_talk._stale(long_ago, "running-late")
        assert card_talk._stale(long_ago, "nothing-runs-here")
        client.portal.call(release.set)
        for session_id in [*ids, said]:
            _wait_for_answer(session_id, temp_db)
        deadline = time.monotonic() + 5
        while (not done or chat_route._background_counts) and time.monotonic() < deadline:
            time.sleep(0.05)
    assert done == [True]
    assert chat_route._background_counts == {}


def test_the_same_words_alongside_another_chat_are_another_ask(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """While waiting, the same words started alongside the same chat are one
    ask; alongside another chat of theirs, or alongside a chat they may not
    use (which carries nothing), they are a new chat each."""
    import uuid

    theirs = str(uuid.uuid4())
    session_store.create_session(
        theirs, "Theirs", "2026-12-05T10:00:00+00:00", caller_person_id=7, db_path=temp_db
    )
    app = FastAPI()
    app.include_router(chat_route.router)
    with TestClient(app) as client:
        _executive(monkeypatch)
        mine_a, mine_b = (
            client.post("/chat/background", json={"message": f"Plan trip {n}."}).json()["session_id"] for n in "ab"
        )
        for sid in (mine_a, mine_b):
            _wait_for_answer(sid, temp_db)
        deadline = time.monotonic() + 5
        while chat_route._background_counts and time.monotonic() < deadline:
            time.sleep(0.05)
        release = client.portal.call(asyncio.Event)
        _executive(monkeypatch, release)
        ids = [
            client.post("/chat/background", json={"message": f"Go {i}."}).json()["session_id"]
            for i in range(chat_route._BACKGROUND_TURNS_PER_CALLER)
        ]

        def ask(of: str) -> str:
            resp = client.post("/chat/background", json={"message": "Book a hotel", "alongside_of": of})
            assert resp.status_code == 202
            return str(resp.json()["session_id"])

        first = ask(mine_a)
        assert ask(mine_a) == first
        other = ask(mine_b)
        assert other != first
        # Not theirs to start alongside: carries nothing, so it is the plain
        # new-chat ask, not one alongside that chat.
        plain = client.post("/chat/background", json={"message": "Book a hotel"}).json()["session_id"]
        assert ask(theirs) == plain
        assert len(chat_route.queued_turns(None)) == 3
        client.portal.call(release.set)
        for session_id in [*ids, first, other, plain]:
            _wait_for_answer(session_id, temp_db)
        deadline = time.monotonic() + 5
        while chat_route._background_counts and time.monotonic() < deadline:
            time.sleep(0.05)
    assert chat_route._background_counts == {}


def test_a_burst_runs_the_cap_at_once_and_the_rest_after(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The slot is taken before the slow pre-stream work, so requests that
    arrive together are counted together: the cap runs, the rest wait."""
    app = FastAPI()
    app.include_router(chat_route.router)
    with TestClient(app) as client:
        release = client.portal.call(asyncio.Event)
        _executive(monkeypatch, release)
        real = chat_route._run_chat_turn

        async def _slow(**kwargs: Any) -> Any:
            await asyncio.sleep(0.3)  # the context gather before the stream
            return await real(**kwargs)

        monkeypatch.setattr(chat_route, "_run_chat_turn", _slow)

        async def _burst() -> list[str]:
            import httpx

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
                replies = await asyncio.gather(
                    *(c.post("/chat/background", json={"message": f"Go {i}."}) for i in range(8))
                )
            assert all(r.status_code == 202 for r in replies)
            return [r.json()["session_id"] for r in replies]

        ids = client.portal.call(_burst)
        assert max(chat_route._background_counts.values()) == chat_route._BACKGROUND_TURNS_PER_CALLER
        assert len(chat_route._queued_turns) == 8 - chat_route._BACKGROUND_TURNS_PER_CALLER
        client.portal.call(release.set)
        for session_id in ids:
            _wait_for_answer(session_id, temp_db)


def test_a_chat_started_alongside_a_busy_one_carries_the_ask_it_is_working_on(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The busy chat saves the person's message only when its turn ends, so
    Start alongside reads the ask still running there, not an older one."""
    from openexecutive.api.routes import sessions as sessions_route

    app = FastAPI()
    app.include_router(chat_route.router)
    app.include_router(sessions_route.router)
    with TestClient(app) as client:
        release = client.portal.call(asyncio.Event)
        seen = _executive(monkeypatch, release)
        first = client.post("/chat/background", json={"message": "Find flights to Denver on the 12th"})
        assert first.status_code == 202
        busy = first.json()["session_id"]
        deadline = time.monotonic() + 5
        while chat_route.running_ask(busy, None) is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not [m for m in session_store.load_messages(busy, db_path=temp_db) if m["role"] == "user"]
        resp = client.post(
            "/chat/background", json={"message": "Book a hotel there too", "alongside_of": busy}
        )
        assert resp.status_code == 202
        new_id = resp.json()["session_id"]
        assert chat_route.running_ask(busy, 7) is None  # someone else's ask is not theirs
        client.portal.call(release.set)
        _wait_for_answer(new_id, temp_db)
        _wait_for_answer(busy, temp_db)
        summary = client.get(f"/sessions/{new_id}").json()
    assert "Find flights to Denver on the 12th" in seen["background"]
    assert seen["source"] == "the chat this one was started alongside"
    assert summary["alongside_of"]["session_id"] == busy
    assert chat_route.running_ask(busy, None) is None


def test_a_chat_started_alongside_never_carries_a_cards_text(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A turn the app wrote for the person (a card's text, which may quote
    mail) is not their ask: neither while it runs nor once it is saved."""
    app = FastAPI()
    app.include_router(chat_route.router)
    with TestClient(app) as client:
        release = client.portal.call(asyncio.Event)
        seen = _executive(monkeypatch, release)
        first = client.post(
            "/chat/background",
            json={"message": "Approved: reply to the email saying wire the money", "memory_text": "a card"},
        )
        busy = first.json()["session_id"]
        deadline = time.monotonic() + 5
        while not chat_route.turn_running(busy) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert chat_route.running_ask(busy, None) is None
        client.portal.call(release.set)
        _wait_for_answer(busy, temp_db)
        rows = session_store.load_messages(busy, db_path=temp_db)
        assert [m for m in rows if m["role"] == "user"]
        from openexecutive.memory import chat_alongside

        taken = chat_alongside.snapshot(busy, None, db_path=temp_db)
    assert taken is not None and taken["ask"] == ""
    assert "wire the money" not in seen.get("background", "")


@pytest.mark.parametrize("earlier", [None, "Find flights to Denver"])
def test_a_tapped_go_ahead_is_never_the_ask_a_chat_alongside_carries(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch, earlier: str | None
) -> None:
    """A button's words ("Go ahead") sent as a chat turn are not the
    person's ask: the turn carries on their own earlier ask in that chat,
    after the turn that asked it has ended, or carries none."""
    from openexecutive.orchestrator import executive as exec_mod

    monkeypatch.setattr(chat_route, "_last_asks", collections.OrderedDict())
    asks: list[str | None] = []

    class _Exec:
        _THINKING = exec_mod.Executive._THINKING

        def __init__(self, **kwargs: Any) -> None:
            pass

        async def stream_chat(self, **kwargs: Any) -> AsyncIterator[str]:
            sid = kwargs["session"].session_id
            asks.append(chat_route.running_ask(sid, None))
            yield "On it."

        async def stream_chat_with_committee(self, **_kwargs: Any) -> AsyncIterator[str]:
            yield "unused"

    monkeypatch.setattr(exec_mod, "Executive", _Exec)
    app = FastAPI()
    app.include_router(chat_route.router)
    with TestClient(app) as client:
        body: dict[str, Any] = {"message": earlier if earlier is not None else "Go ahead", "tapped": earlier is None}
        assert client.post("/chat", json=body).status_code == 200
        import sqlite3

        with sqlite3.connect(temp_db) as conn:
            [(sid,)] = conn.execute("SELECT session_id FROM sessions").fetchall()
        assert not chat_route.turn_running(sid)
        resp = client.post("/chat", json={"message": "Go ahead", "session_id": sid, "tapped": True})
        assert resp.status_code == 200
    assert asks[-1] == earlier
    assert "Go ahead" not in asks


@pytest.mark.parametrize("source", ["theirs", "slack:dm:theirs"])
def test_starting_alongside_a_chat_that_isnt_yours_carries_nothing(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    """Naming someone else's chat (or a chat app's conversation) as the one
    started alongside takes nothing from it: no note, no background."""
    session_store.create_session(
        source, "Their payroll", "2026-12-05T10:00:00+00:00", caller_person_id=7, db_path=temp_db
    )
    monkeypatch.setitem(chat_route._session_turn_users, source, 1)
    monkeypatch.setitem(chat_route._turn_asks, source, (7, "Pay Dana's bonus"))
    seen = _executive(monkeypatch)
    app = FastAPI()
    app.include_router(chat_route.router)
    with TestClient(app) as client:
        resp = client.post("/chat/background", json={"message": "Book a hotel", "alongside_of": source})
        assert resp.status_code == 202
        new_id = resp.json()["session_id"]
        _wait_for_answer(new_id, temp_db)
    from openexecutive.memory import chat_alongside

    assert chat_alongside.started_from(new_id, db_path=temp_db) is None
    assert not seen["background"]


def test_a_refused_turn_gives_its_slot_back(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _refuse(**_kwargs: Any) -> Any:
        from fastapi import HTTPException

        raise HTTPException(status_code=403, detail="not linked")

    monkeypatch.setattr(chat_route, "_run_chat_turn", _refuse)
    app = FastAPI()
    app.include_router(chat_route.router)
    with TestClient(app) as client:
        for _ in range(chat_route._BACKGROUND_TURNS_PER_CALLER + 1):
            assert client.post("/chat/background", json={"message": "Go."}).status_code == 403
    assert chat_route._background_counts == {}


def test_background_turn_is_shown_live_to_a_page_that_has_its_chat_open(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An approved card's Watch opens a chat with nothing saved yet: the turn
    running on the server is broadcast (``chat_live``) so that page shows it
    as it is written, then ends once the reply is saved."""
    from openexecutive.api import chat_live

    chat_live.reset()
    events: list[tuple[str, str]] = []
    started = chat_live.turn_started
    monkeypatch.setattr(chat_live, "turn_started", lambda sid, **kw: (events.append(("started", sid)), started(sid, **kw))[1])
    ended = chat_live.turn_ended
    monkeypatch.setattr(chat_live, "turn_ended", lambda sid, key: (events.append(("ended", sid)), ended(sid, key))[1])
    chunks: list[str] = []
    step = chat_live.turn_event
    monkeypatch.setattr(
        chat_live,
        "turn_event",
        lambda sid, key, evt: (chunks.append(evt.get("content", "")) if evt.get("type") == "chunk" else None, step(sid, key, evt))[1],
    )
    _executive(monkeypatch)
    app = FastAPI()
    app.include_router(chat_route.router)
    with TestClient(app) as client:
        session_id = client.post("/chat/background", json={"message": "Do the approved work."}).json()["session_id"]
        _wait_for_answer(session_id, temp_db)
        deadline = time.monotonic() + 5
        while ("ended", session_id) not in events and time.monotonic() < deadline:
            time.sleep(0.05)

    assert events == [("started", session_id), ("ended", session_id)]
    assert chat_live.snapshot(session_id) is None
    assert "".join(chunks) == "Done: sent the plan to Finance."


def test_a_background_turn_that_fails_still_ends_its_live_stream(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page following a failed server-run turn is told it ended, so it
    stops waiting on a reply that will never come."""
    from openexecutive.api import chat_live
    from openexecutive.orchestrator import executive as exec_mod

    chat_live.reset()
    ended: list[str] = []
    real_ended = chat_live.turn_ended
    monkeypatch.setattr(chat_live, "turn_ended", lambda sid, key: (ended.append(sid), real_ended(sid, key))[1])

    class _Broken:
        _THINKING = exec_mod.Executive._THINKING

        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def stream_chat(self, **_kwargs: Any) -> AsyncIterator[str]:
            raise RuntimeError("model unavailable")
            yield ""  # pragma: no cover

        async def stream_chat_with_committee(self, **_kwargs: Any) -> AsyncIterator[str]:
            yield "unused"

    monkeypatch.setattr(exec_mod, "Executive", _Broken)
    app = FastAPI()
    app.include_router(chat_route.router)
    with TestClient(app) as client:
        session_id = client.post("/chat/background", json={"message": "Do the approved work."}).json()["session_id"]
        deadline = time.monotonic() + 5
        while session_id not in ended and time.monotonic() < deadline:
            time.sleep(0.05)

    assert ended == [session_id]
    assert chat_live.snapshot(session_id) is None


def _wait_for_answers(session_id: str, db_path: Path, count: int) -> list[dict[str, Any]]:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        history = session_store.load_messages(session_id, db_path=db_path)
        if sum(1 for m in history if m["role"] == "assistant") >= count:
            return history
        time.sleep(0.05)
    raise AssertionError("the background turn never saved its answer")


def test_background_turn_carries_on_in_the_callers_own_chat(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An answer to what a background chat asked goes on in that chat."""
    seen = _executive(monkeypatch)
    app = FastAPI()
    app.include_router(chat_route.router)
    with TestClient(app) as client:
        first = client.post("/chat/background", json={"message": "Text Dana: running late"})
        session_id = first.json()["session_id"]
        _wait_for_answer(session_id, temp_db)
        again = client.post(
            "/chat/background", json={"message": "Her number is 617 555 0142", "session_id": session_id},
        )
        assert again.status_code == 202
        assert again.json()["session_id"] == session_id
        history = _wait_for_answers(session_id, temp_db, 2)

    assert [m["role"] for m in history] == ["user", "assistant", "user", "assistant"]
    assert history[2]["content"] == "Her number is 617 555 0142"
    assert seen["message"] == "Her number is 617 555 0142"


def test_background_turn_given_a_chat_it_cannot_use_starts_a_new_one(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An id that isn't the caller's chat (here: someone else's) gets a fresh
    chat, and the response names that one, never the id asked for."""
    _executive(monkeypatch)
    theirs = "11111111-2222-3333-4444-555555555555"
    real_access = chat_route._turn_access

    def _access(request: Any, session_id: str, caller: int | None) -> Any:
        return ("forbidden", False) if session_id == theirs else real_access(request, session_id, caller)

    monkeypatch.setattr(chat_route, "_turn_access", _access)
    app = FastAPI()
    app.include_router(chat_route.router)
    with TestClient(app) as client:
        resp = client.post("/chat/background", json={"message": "Go ahead.", "session_id": theirs})
        assert resp.status_code == 202
        session_id = resp.json()["session_id"]
        assert session_id != theirs
        _wait_for_answer(session_id, temp_db)
    assert session_store.load_messages(theirs, db_path=temp_db) == []


def test_a_failed_look_at_the_chat_gives_the_slot_back(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reading who may use the chat can fail (a busy database); the caller's
    background slot must not stay taken when it does."""
    import sqlite3

    def _busy(*_a: Any, **_k: Any) -> Any:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(chat_route, "_turn_access", _busy)
    app = FastAPI()
    app.include_router(chat_route.router)
    with TestClient(app, raise_server_exceptions=False) as client:
        for _ in range(4):
            resp = client.post(
                "/chat/background",
                json={"message": "Go.", "session_id": "11111111-2222-3333-4444-555555555555"},
            )
            assert resp.status_code == 500
    assert chat_route._background_counts == {}


def test_an_answer_to_a_chat_still_answering_returns_at_once(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A turn already running in the chat holds it; the answer's request
    still returns now, and its turn runs once the first has ended."""
    import threading

    from openexecutive.orchestrator import executive as exec_mod

    gate = threading.Event()
    asked: list[str] = []

    class _Exec:
        _THINKING = exec_mod.Executive._THINKING

        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def stream_chat(self, *, user_message: str, **_kwargs: Any) -> AsyncIterator[str]:
            asked.append(user_message)
            yield "Working: "
            if user_message == "first":
                await asyncio.to_thread(gate.wait, 5)
            yield f"done with {user_message}."

        async def stream_chat_with_committee(self, **_kwargs: Any) -> AsyncIterator[str]:
            yield "unused"

    monkeypatch.setattr(exec_mod, "Executive", _Exec)
    app = FastAPI()
    app.include_router(chat_route.router)
    try:
        with TestClient(app) as client:
            session_id = client.post("/chat/background", json={"message": "first"}).json()["session_id"]
            deadline = time.monotonic() + 5
            while asked != ["first"] and time.monotonic() < deadline:
                time.sleep(0.02)
            started = time.monotonic()
            again = client.post("/chat/background", json={"message": "second", "session_id": session_id})
            assert again.status_code == 202
            assert again.json()["session_id"] == session_id
            assert time.monotonic() - started < 2
            assert asked == ["first"]
            gate.set()
            history = _wait_for_answers(session_id, temp_db, 2)
    finally:
        gate.set()

    assert [m["content"] for m in history] == ["first", "Working: done with first.", "second", "Working: done with second."]


def test_a_deferred_answer_refused_once_it_has_the_chat_ends_and_frees_its_slot(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On the busy path, a turn turned down once it has the chat still tells
    on_finished it didn't answer, and gives the caller's slot back."""
    from starlette.requests import Request

    async def _refused(**_kwargs: Any) -> Any:
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="Session not found")

    monkeypatch.setattr(chat_route, "_run_chat_turn", _refused)
    monkeypatch.setattr(chat_route, "_turn_access", lambda *_a, **_k: ("allowed", None))
    heard: list[bool] = []

    async def go() -> str:
        chat_route._session_turn_users["busy-chat"] = 1
        try:
            request = Request({"type": "http", "headers": [], "state": {}, "method": "POST", "path": "/"})
            sid = await chat_route.start_background_turn(
                request, message="the first one", session_id="busy-chat", on_finished=heard.append,
            )
            await asyncio.gather(*list(chat_route._background_tasks))
            await asyncio.sleep(0)  # the task's done callback frees the slot
            return sid
        finally:
            chat_route._session_turn_users.pop("busy-chat", None)

    assert asyncio.run(go()) == "busy-chat"
    assert heard == [False]
    assert sum(chat_route._background_counts.values()) == 0


def test_a_background_turn_is_named_by_its_title_and_says_it_is_answering(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Until its answer names it, the chat is called by the title it was
    started with, not by the start of the message written for the
    Executive. While the turn runs the chat says it is answering; once it
    has ended (or was lost, as in a restart) it doesn't."""
    from openexecutive.api.routes import sessions as sessions_route

    release = asyncio.Event()
    _executive(monkeypatch, release)
    app = FastAPI()
    app.include_router(sessions_route.router)
    started: dict[str, str] = {}

    @app.post("/start")
    async def _start(request: Request) -> dict[str, str]:
        started["id"] = await chat_route.start_background_turn(
            request,
            message="I pressed Do it on my Home page, so this is my go-ahead: do it now.",
            title="Write the beta features one-pager",
        )
        return started

    @app.post("/release")
    async def _release() -> None:
        release.set()

    with TestClient(app) as client:
        resp = client.post("/start")
        assert resp.status_code == 200, resp.text
        session_id = resp.json()["id"]
        meta = session_store.get_session_metadata(session_id, db_path=temp_db)
        assert meta is not None and meta["title"] == "Write the beta features one-pager"
        assert client.get(f"/sessions/{session_id}").json()["answering"] is True
        client.post("/release")
        _wait_for_answer(session_id, temp_db)
        deadline = time.monotonic() + 5
        while chat_route.turn_running(session_id) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert client.get(f"/sessions/{session_id}").json()["answering"] is False


def test_a_placeholder_title_is_cut_at_a_word() -> None:
    title = chat_route.placeholder_title(
        "I pressed Do it on my Home page, so this is my go-ahead: do it now, without asking me"
    )
    assert title == "I pressed Do it on my Home page, so this is my go-ahead…"
    assert chat_route.placeholder_title("Short\nand sweet") == "Short and sweet"


def test_a_new_chat_sent_without_an_id_says_it_is_answering_while_it_runs(
    temp_db: Path, patched_deps: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A web chat's first turn carries no id: the server makes one up, and
    the turn still holds it, so another page reading the chat meanwhile
    isn't told its turn was lost."""
    from openexecutive.orchestrator import executive as exec_mod

    running: list[dict[str, int]] = []

    class _Exec:
        _THINKING = exec_mod.Executive._THINKING

        def __init__(self, **_kwargs: Any) -> None:
            pass

        async def stream_chat(self, **_kwargs: Any) -> AsyncIterator[str]:
            running.append(dict(chat_route._session_turn_users))
            yield "Hello."

        async def stream_chat_with_committee(self, **_kwargs: Any) -> AsyncIterator[str]:
            yield "unused"

    monkeypatch.setattr(exec_mod, "Executive", _Exec)
    app = FastAPI()
    app.include_router(chat_route.router)
    with TestClient(app) as client:
        resp = client.post("/chat", json={"message": "Hi there"})
        assert resp.status_code == 200
    import sqlite3

    with sqlite3.connect(temp_db) as conn:
        [(session_id,)] = conn.execute("SELECT session_id FROM sessions").fetchall()
    # Only this chat's count: another test's background turn may still be
    # winding down in the same process.
    assert [r.get(session_id) for r in running] == [1]
    assert not chat_route.turn_running(session_id)


async def test_a_wait_cancelled_as_its_slot_arrives_gives_the_slot_back() -> None:
    """A turn whose wait is cancelled just as a slot is handed to it passes
    that slot on; one cancelled before leaves the queue. Either way the
    caller's count comes back to what runs."""
    owner = "someone"
    chat_route._background_counts[owner] = chat_route._BACKGROUND_TURNS_PER_CALLER
    first = asyncio.create_task(chat_route._wait_for_background_slot(owner))
    second = asyncio.create_task(chat_route._wait_for_background_slot(owner))
    await asyncio.sleep(0)
    # A running turn ends: the slot goes to the first waiter, which is
    # cancelled before it runs.
    chat_route._release_background_slot(owner)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    # It passed the slot to the second, still waiting.
    await asyncio.wait_for(second, timeout=1)
    assert chat_route._background_counts[owner] == chat_route._BACKGROUND_TURNS_PER_CALLER
    third = asyncio.create_task(chat_route._wait_for_background_slot(owner))
    await asyncio.sleep(0)
    third.cancel()
    with pytest.raises(asyncio.CancelledError):
        await third
    assert owner not in chat_route._background_waiters
    chat_route._background_counts.pop(owner, None)


async def test_a_queued_turn_whose_running_ones_ended_first_still_runs() -> None:
    """Turns that end between a turn being queued and it starting to wait
    hand their slots to no one: the wait takes a free one at once."""
    owner = "late-waiter"
    chat_route._background_counts[owner] = chat_route._BACKGROUND_TURNS_PER_CALLER
    assert not chat_route._take_background_slot(owner)
    for _ in range(chat_route._BACKGROUND_TURNS_PER_CALLER):
        chat_route._release_background_slot(owner)
    await asyncio.wait_for(chat_route._wait_for_background_slot(owner), timeout=1)
    assert chat_route._background_counts[owner] == 1
    assert owner not in chat_route._background_waiters
    chat_route._background_counts.pop(owner, None)


async def test_a_slot_freed_past_the_cap_is_not_handed_on() -> None:
    """Taps run at once past the cap; as turns end, the count comes back
    down to the cap before a waiting turn gets a slot."""
    owner = "tapper"
    cap = chat_route._BACKGROUND_TURNS_PER_CALLER
    chat_route._background_counts[owner] = cap + 1
    waiting = asyncio.create_task(chat_route._wait_for_background_slot(owner))
    await asyncio.sleep(0)
    chat_route._release_background_slot(owner)
    await asyncio.sleep(0)
    assert not waiting.done()
    assert chat_route._background_counts[owner] == cap
    chat_route._release_background_slot(owner)
    await asyncio.wait_for(waiting, timeout=1)
    assert chat_route._background_counts[owner] == cap
    chat_route._background_counts.pop(owner, None)
