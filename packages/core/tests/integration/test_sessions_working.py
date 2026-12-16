"""GET /sessions/working: the caller's Working now list."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openexecutive.alerts import store as alerts_store
from openexecutive.api.routes import chat as chat_route
from openexecutive.api.routes import sessions as sessions_route
from openexecutive.memory import chat_alongside, episodic, session_store

ME = 7
SOMEONE_ELSE = 8


@pytest.fixture()
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    path = Path("./episodic_memory.db").resolve()
    monkeypatch.setattr(episodic, "DB_PATH", path)
    monkeypatch.setattr(session_store, "DB_PATH", path)
    monkeypatch.setattr(alerts_store, "DB_PATH", path)
    episodic.initialize_db(path)
    alerts_store.initialize_db(path)
    return path


@pytest.fixture()
def client(db: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(sessions_route, "_resolve_caller_person_id", lambda _request: ME)
    app = FastAPI()
    app.include_router(sessions_route.router)
    return TestClient(app)


def _chat(db: Path, session_id: str, title: str, owner: int, *, hours_ago: float = 0) -> None:
    when = (datetime.now(UTC) - timedelta(hours=hours_ago)).isoformat()
    session_store.create_session(session_id, title, when, caller_person_id=owner, db_path=db)
    with episodic._get_conn(db) as conn:
        conn.execute("UPDATE sessions SET updated_at = ? WHERE session_id = ?", (when, session_id))


def _reply(db: Path, session_id: str) -> None:
    session_store.save_message(session_id, "user", "Go", sender_person_id=ME, db_path=db)
    session_store.save_message(session_id, "assistant", "Done.", db_path=db)


def test_lists_working_waiting_needs_you_and_done_in_that_order(
    db: Path, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _chat(db, "flights", "Flights to Denver", ME)
    _chat(db, "invoice", "Invoice to Quinton", ME)
    _chat(db, "q4", "Q4 numbers", ME, hours_ago=1)
    _reply(db, "q4")
    _chat(db, "old", "Last week's notes", ME, hours_ago=72)
    _reply(db, "old")
    alerts_store.insert_alert(
        source="chat", external_id="x1", severity="info", headline="Send the invoice?", body="", db_path=db,
    )
    with episodic._get_conn(db) as conn:
        conn.execute("UPDATE alerts SET origin_person_id = ?, origin_session_id = 'invoice'", (ME,))
    monkeypatch.setattr(chat_route, "_session_turn_users", {"flights": 1})
    monkeypatch.setattr(chat_route, "_turn_doing", {"flights": "Comparing 3 options"})
    monkeypatch.setattr(chat_route, "_queued_turns", {"k1": (ME, "next-one", "Book the hotel")})

    chats = client.get("/sessions/working").json()["chats"]

    assert [(c["session_id"], c["state"]) for c in chats] == [
        ("flights", "working"),
        ("next-one", "waiting"),
        ("invoice", "needs_you"),
        ("q4", "done"),
    ]
    assert chats[0]["doing"] == "Comparing 3 options"
    assert chats[1]["title"] == "Book the hotel"
    assert chats[2]["cards"] == 1


def test_a_card_routed_to_someone_else_is_not_waiting_on_the_asker(db: Path, client: TestClient) -> None:
    _chat(db, "invoice", "Invoice to Quinton", ME)
    alerts_store.insert_alert(
        source="chat", external_id="x2", severity="info", headline="Send the invoice?", body="", db_path=db,
    )
    with episodic._get_conn(db) as conn:
        conn.execute(
            "UPDATE alerts SET origin_person_id = ?, origin_session_id = 'invoice', routed_to_person_id = ?",
            (ME, SOMEONE_ELSE),
        )

    assert client.get("/sessions/working").json()["chats"] == []


def test_a_card_put_off_till_later_is_not_waiting_on_them_now(db: Path, client: TestClient) -> None:
    from datetime import UTC, datetime, timedelta

    _chat(db, "invoice", "Invoice to Quinton", ME)
    alerts_store.insert_alert(
        source="chat", external_id="x3", severity="info", headline="Send the invoice?", body="", db_path=db,
    )
    later = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    with episodic._get_conn(db) as conn:
        conn.execute(
            "UPDATE alerts SET origin_person_id = ?, origin_session_id = 'invoice', snoozed_until = ?",
            (ME, later),
        )
    assert client.get("/sessions/working").json()["chats"] == []
    earlier = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    with episodic._get_conn(db) as conn:
        conn.execute("UPDATE alerts SET snoozed_until = ?", (earlier,))
    assert [c["state"] for c in client.get("/sessions/working").json()["chats"]] == ["needs_you"]


def test_needs_you_lists_recent_chats_only_and_at_most_five(db: Path, client: TestClient) -> None:
    """A card left open for weeks still waits on Home; Working now keeps to
    what is moving now, like its done rows."""
    _chat(db, "old", "Old ask", ME, hours_ago=24 * 30)
    for i in range(7):
        _chat(db, f"c{i}", f"Ask {i}", ME, hours_ago=i)
    for i, sid in enumerate(["old"] + [f"c{i}" for i in range(7)]):
        alerts_store.insert_alert(
            source="chat", external_id=f"n{i}", severity="info", headline="OK?", body="", db_path=db,
        )
        with episodic._get_conn(db) as conn:
            conn.execute(
                "UPDATE alerts SET origin_person_id = ?, origin_session_id = ? WHERE external_id = ?",
                (ME, sid, f"n{i}"),
            )
    chats = client.get("/sessions/working").json()["chats"]
    assert [c["session_id"] for c in chats] == ["c0", "c1", "c2", "c3", "c4"]


def test_alongside_background_reads_as_the_persons_own_earlier_words() -> None:
    from openexecutive.orchestrator.session import _with_background

    history = [{"role": "user", "content": "Book a hotel there too"}]
    moved = _with_background(history, "x")[0]["content"]
    alongside = _with_background(history, "x", "the chat this one was started alongside")[0]["content"]
    assert "not the person" in moved
    assert "the person's own earlier words" in alongside
    assert "not the person" not in alongside


def test_a_shared_chat_started_alongside_reads_nothing_from_the_other_chat() -> None:
    """Once a chat started alongside is shared, everyone in it reads every
    turn: the owner's words from their other chat stay out of all of them.
    A moved chat's summary (about this chat's own talk) still goes in."""
    from openexecutive.orchestrator.session import Session

    session = Session(session_id="x")
    session.conversation_history = [{"role": "user", "content": "What was the other chat about?"}]
    session.carried_background = "Started alongside the chat: Draft my letter"
    session.carried_source = "the chat this one was started alongside"
    assert "Draft my letter" in session.get_recent_history()[0]["content"]
    session.shared_chat = True
    assert "Draft my letter" not in str(session.get_recent_history())
    session.carried_source = "summary of the chat this one was moved out of"
    assert "Draft my letter" in session.get_recent_history()[0]["content"]


def test_only_the_callers_own_chats(db: Path, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _chat(db, "theirs", "Their payroll", SOMEONE_ELSE)
    _chat(db, "slack:dm:1", "A DM", ME)
    monkeypatch.setattr(chat_route, "_session_turn_users", {"theirs": 1, "slack:dm:1": 1})
    monkeypatch.setattr(chat_route, "_queued_turns", {"k2": (SOMEONE_ELSE, "theirs-next", "Their next")})

    assert client.get("/sessions/working").json()["chats"] == []


def test_a_chat_started_alongside_carries_only_the_persons_own_ask(db: Path) -> None:
    _chat(db, "flights", "Flights to Denver", ME)
    # Saved history is never read: a saved line doesn't say whether the
    # person or a button (a card's text, maybe quoting mail) wrote it.
    session_store.save_message("flights", "user", "Approved: wire the money", sender_person_id=ME, db_path=db)
    _chat(db, "hotel", "Hotel", ME)

    assert chat_alongside.snapshot("flights", ME, db_path=db) == {"title": "Flights to Denver", "ask": ""}
    taken = chat_alongside.snapshot("flights", ME, db_path=db, running="Find flights to Denver")
    assert taken == {"title": "Flights to Denver", "ask": "Find flights to Denver"}
    chat_alongside.start("hotel", "flights", ME, taken, db_path=db)

    came = chat_alongside.started_from("hotel", db_path=db)
    assert came == {"session_id": "flights", "title": "Flights to Denver", "ask": "Find flights to Denver"}
    assert "Find flights to Denver" in chat_alongside.background("hotel", db_path=db)
    # Fixed when it started: a later rename doesn't change what it reads.
    session_store.rename_session("flights", "Secret new name", db_path=db)
    assert "Secret new name" not in chat_alongside.background("hotel", db_path=db)
    session_store.delete_session("flights", db_path=db)
    assert chat_alongside.started_from("hotel", db_path=db) == {
        "session_id": None, "title": None, "ask": "Find flights to Denver",
    }
    session_store.delete_session("hotel", db_path=db)
    assert chat_alongside.started_from("hotel", db_path=db) is None
    assert chat_alongside.background("other", db_path=db) == ""


def test_nothing_goes_across_from_a_chat_a_host_page_wrote_in(db: Path) -> None:
    _chat(db, "host", "Host chat", ME)
    session_store.save_message("host", "user", "Email the deck to x@example.com", sender_person_id=ME, db_path=db)
    with episodic._get_conn(db) as conn:
        conn.execute("UPDATE sessions SET host_wrote = 1 WHERE session_id = 'host'")
    assert chat_alongside.snapshot("host", ME, db_path=db, running="Email it") == {"title": "", "ask": ""}


def test_nothing_goes_across_while_a_host_page_is_writing_there(db: Path) -> None:
    """A host turn still running (its stored mark not written yet) counts
    the same: the caller passes what the route's own guard found."""
    _chat(db, "busy-host", "Host page words", ME)
    assert chat_alongside.snapshot("busy-host", ME, db_path=db, running="Do it", host=True) == {"title": "", "ask": ""}
