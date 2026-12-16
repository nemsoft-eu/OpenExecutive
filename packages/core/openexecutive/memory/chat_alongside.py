"""A chat started alongside another one while it was still working.

When the Executive is busy in one chat and the person sends something else,
they can start it alongside: a new chat that works on it at the same time
(``POST /chat/background`` with ``alongside_of``). The new chat keeps a short
note of the chat it was started from, the title and the person's own latest
ask there, which the Executive reads with the start of the new chat's
history (``api.routes.chat._carried_background``), so "book a hotel there
too" still knows where "there" is.

Only the person's own words go across, taken when they ask: the ask of the
turn still running there, when they sent it (never a button's text, never
someone else's in a chat they share), and nothing from a conversation a host
origin's page wrote in.
"""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from openexecutive.memory import episodic
from openexecutive.memory.episodic import _get_conn

# How much of the person's last ask the new chat carries.
ASK_CHARS = 600


def _ensure(conn: Any) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_alongside (
            session_id TEXT PRIMARY KEY,
            from_session_id TEXT NOT NULL,
            owner_person_id INTEGER,
            title TEXT NOT NULL DEFAULT '',
            ask TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
        """
    )


def _cut(text: str) -> str:
    one = " ".join(text.split())
    if len(one) <= ASK_CHARS:
        return one
    cut = one[:ASK_CHARS]
    space = cut.rfind(" ")
    return (cut[:space] if space > ASK_CHARS // 2 else cut).rstrip(" ,;:") + "…"


def snapshot(
    from_session_id: str,
    owner_person_id: int | None,
    db_path: Path | None = None,
    *,
    running: str | None = None,
    host: bool = False,
) -> dict[str, str] | None:
    """What a chat started alongside ``from_session_id`` carries, read now,
    while the caller's access to it was just checked: its ``title`` and the
    person's own ``ask`` there. Start alongside is offered while that chat
    works, so the ask is ``running``: what they asked in the turn still
    working there (``api.routes.chat.running_ask``: their own words, never a
    button's or a card's text, and saved only when the turn ends). Nothing
    from a conversation a host origin's page wrote in, and nothing from its
    saved history, whose lines don't say whether the person or a button
    wrote them. ``host``: the caller found a host origin's page wrote there
    (or is writing there now), as the stored mark may not say yet. None when
    the chat isn't there."""
    path = db_path or episodic.DB_PATH
    if not path.exists():
        return None
    with _get_conn(path) as conn:
        chat = conn.execute(
            "SELECT title, host_wrote FROM sessions WHERE session_id = ?",
            (from_session_id,),
        ).fetchone()
    if chat is None:
        return None
    if host or chat["host_wrote"]:
        # Its title may come from what the page wrote: it reads as "another chat".
        return {"title": "", "ask": ""}
    ask = _cut(running) if running is not None and running.strip() else ""
    return {"title": str(chat["title"] or ""), "ask": ask}


def start(
    session_id: str,
    from_session_id: str,
    owner_person_id: int | None,
    taken: dict[str, str],
    db_path: Path | None = None,
) -> None:
    """Note that ``session_id`` was started alongside ``from_session_id`` by
    ``owner_person_id``, with what ``snapshot`` took when they asked."""
    now = datetime.now(UTC).isoformat()
    with _get_conn(db_path or episodic.DB_PATH) as conn:
        _ensure(conn)
        conn.execute(
            "INSERT OR REPLACE INTO chat_alongside "
            "(session_id, from_session_id, owner_person_id, title, ask, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (session_id, from_session_id, owner_person_id, taken.get("title", ""), taken.get("ask", ""), now),
        )


def started_from(session_id: str, db_path: Path | None = None) -> dict[str, Any] | None:
    """The chat ``session_id`` was started alongside: ``session_id`` and
    ``title`` (as it was then; both None once that chat is deleted) and
    ``ask``, the person's latest words there then. None for any other chat."""
    path = db_path or episodic.DB_PATH
    if not path.exists():
        return None
    with _get_conn(path) as conn:
        _ensure(conn)
        row = conn.execute(
            "SELECT a.from_session_id, a.title, a.ask, s.session_id AS still FROM chat_alongside a "
            "LEFT JOIN sessions s ON s.session_id = a.from_session_id WHERE a.session_id = ?",
            (session_id,),
        ).fetchone()
    if row is None:
        return None
    gone = row["still"] is None
    return {
        "session_id": None if gone else str(row["from_session_id"]),
        "title": None if gone else (str(row["title"]) or None),
        "ask": str(row["ask"] or ""),
    }


def background(session_id: str, db_path: Path | None = None) -> str:
    """What the Executive reads about the chat this one was started
    alongside, or "" when it wasn't. Fixed when it started, so the chat's
    first message reads the same every turn (the prompt cache)."""
    path = db_path or episodic.DB_PATH
    if not path.exists():
        return ""
    with _get_conn(path) as conn:
        _ensure(conn)
        row = conn.execute(
            "SELECT title, ask FROM chat_alongside WHERE session_id = ?", (session_id,)
        ).fetchone()
    if row is None:
        return ""
    title = str(row["title"] or "") or "another chat"
    lines = [f"Started alongside the chat: {title} (still working there when this one started)."]
    if row["ask"]:
        lines.append(f"The person's latest ask there: {row['ask']}")
    return "\n".join(lines)


def forget_chat(session_id: str, conn: Any) -> None:
    """Drop the note of a chat being deleted (its own row). A chat started
    alongside a deleted one keeps its note: it no longer names that chat."""
    _ensure(conn)
    conn.execute("DELETE FROM chat_alongside WHERE session_id = ?", (session_id,))
