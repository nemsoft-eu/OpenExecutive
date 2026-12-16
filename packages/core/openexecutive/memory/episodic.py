from __future__ import annotations

import json
import logging
import os
import sqlite3
from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from openexecutive.memory.conversation_ids import family_clause, family_params
from openexecutive.utils import db

logger = logging.getLogger(__name__)

class Decision(BaseModel):
    id: int | None = None
    timestamp: str
    domain: str
    summary: str
    rationale: str = ""
    outcome: str = ""
    tags: str = ""
    # Department slug owning this decision. Empty string for legacy/unscoped
    # rows. Added in the Departments feature (Phase 1) via additive ALTER.
    department: str = ""
    # Conversation session that produced this decision. Empty string for rows
    # created before session scoping (Phase 5) or from global contexts (CLI,
    # scheduler). Added via additive ALTER — see initialize_db migration below.
    session_id: str = ""


class Initiative(BaseModel):
    id: int | None = None
    title: str
    status: str
    created_at: str
    updated_at: str
    summary: str = ""
    department: str = ""
    # Whose it is while it is theirs alone: a project that came up in one
    # person's own chat (``orchestrator.fact_tools.private_owner``) is read
    # back to them only, until they share it (``share_initiative``). None:
    # the team's.
    private_to_person_id: int | None = None
    # Who shared it with the team from their own chat, so they can take it
    # back. None for one that was the team's from the start.
    shared_by_person_id: int | None = None


class Advice(BaseModel):
    id: int | None = None
    timestamp: str
    domain: str
    query_summary: str
    advice_summary: str
    department: str = ""
    # Conversation session that produced this advice. See Decision.session_id.
    session_id: str = ""


class ScheduledAction(BaseModel):
    id: int | None = None
    created_at: str
    run_at: str
    channel: str
    channel_ref: str
    intent_text: str
    originating_session_id: str | None = None
    status: str = "pending"
    attempts: int = 0
    last_error: str = ""
    department: str = ""
    # Phase 4: authority-gate metadata. `kind` lets the runner and gate
    # distinguish user-facing follow-ups ("ad_hoc") from internal cadences
    # ("dept_cadence") and awaiting-human pauses ("awaiting_human").
    # The nudge engine adds two more: "nudge_scan" (internal heartbeat that
    # bypasses outbound dispatch) and "proactive_nudge" (per-channel nudge
    # emitted by a scan, dispatched via the normal ad-hoc path).
    # Shift 3 adds "principal_brief_morning" and "principal_brief_eod" —
    # recurring rows that run the morning_brief / end_of_day_digest
    # workflow and DM the artifact to the principal. Seeded once at
    # scheduler startup via seed_principal_briefs(); each fire chains
    # the next occurrence in _run_principal_brief().
    kind: str = "ad_hoc"
    assigned_to_person_id: int | None = None
    awaiting_response_since: datetime | None = None
    # Per-scope dedup key for proactive nudges. Format:
    # "nudge:stalled:{run_id}", "nudge:commitment:{action_id}",
    # "nudge:initiative:{id}". NULL for every non-nudge row.
    scope_key: str | None = None
    # Authority scope the approver must hold when this dept-scoped action
    # reaches the gate. The scheduler runner parses this into an
    # AuthorityScope and passes it to gate_action; None falls back to
    # WILDCARD (i.e. routes to the principal). Persisted so callers can
    # pin per-action routing (e.g. fixture-staged proposals; the
    # Executive's schedule_followup tool when the LLM specifies scope).
    required_scope: str | None = None
    # The person whose turn queued this row (schedule_followup,
    # suggest_workflow). A row a teammate other than the principal queued
    # runs as that teammate and reaches only them (scheduler.runner). NULL
    # for rows the system queued and for rows from before the column.
    created_by_person_id: int | None = None
    # A follow-up that repeats ("from now on", "every Monday"): its cadence
    # spec ('daily@HH:MM', 'weekly@DOW@HH:MM', …, company time). When one
    # occurrence finishes the next is queued (``_queue_next``), until it is
    # cancelled. None runs once.
    repeat: str | None = None
    # When a repeating one stops (UTC ISO): no occurrence is queued after it
    # ("every hour for the rest of today"). None repeats until cancelled.
    repeat_until: str | None = None
    # What the person reads for it on Home and the Schedule page: a short
    # plain line ("See if Alex replied about the launch email"), never the
    # instruction in ``intent_text``. Set by whatever queues a row people see.
    title: str | None = None
    # When its setter's words start to count for it (scheduler.runner's
    # since-read): set when a repeat queues its next occurrence and when a
    # follow-up is moved as they asked, so words already acted on are not
    # read again. None: from created_at, the turn that set it.
    read_since: str | None = None
    # The conversation whose turn set read_since (a move in chat): that
    # turn's own message, saved when it ends, is not a later word. None
    # when no turn set it (a repeat's next occurrence, the runner's move).
    read_since_turn_in: str | None = None


class OutboundContext(BaseModel):
    """A linkage record connecting an outbound DM oe sent to a person back to
    the conversation that triggered it.

    When the Executive DMs a rostered person mid-conversation (e.g. the
    principal says "DM Alex about the pizza thing"), the send is otherwise
    fire-and-forget: the recipient's reply lands in a fresh per-person session
    with no history, so oe has no idea what they're replying about. This row
    carries the outbound text + the originating session id so the inbound
    handler can hydrate the reply turn with the backstory.

    Lifecycle: created ``open`` at send time, flipped to ``consumed`` (one-shot)
    the first time a reply from that recipient is matched within the recency
    window. See ``insert_outbound_context`` / ``find_open_outbound_context`` /
    ``mark_outbound_context_consumed``.
    """

    id: int | None = None
    created_at: str
    # Outbound channel string — matches the inbound lookup key. One of
    # _VALID_OUTBOUND_CHANNELS ("discord_dm", "telegram", "slack_dm").
    channel: str
    # Recipient's channel-specific id (discord snowflake, telegram chat id,
    # slack user id) — the rendezvous key with the inbound reply.
    channel_ref: str
    # Resolved Person.id of the recipient, when known. Nullable.
    recipient_person_id: int | None = None
    # The (bounded) DM body oe sent.
    outbound_text: str
    # The principal session that triggered the send, so the inbound handler can
    # pull a backstory excerpt via load_messages(). Nullable for safety.
    originating_session_id: str | None = None
    # Platform message id of the outbound DM, best-effort. Stored for a future
    # exact-match tier; matching does not depend on it. Nullable.
    outbound_message_id: str | None = None
    consumed_at: str | None = None
    status: str = "open"


DB_PATH = Path(os.environ.get("EPISODIC_DB_PATH", "./episodic_memory.db"))


def _resolve_db_path(db_path: Path | None) -> Path:
    """Return the caller's path or the current module-level DB_PATH.

    Reading DB_PATH dynamically (not via default-arg binding) lets tests
    monkeypatch `openexecutive.memory.episodic.DB_PATH` and have it actually
    take effect — default arguments capture the value at def time.
    """
    return db_path if db_path is not None else DB_PATH


_get_conn = db.opener(_resolve_db_path)


def initialize_db(db_path: Path | None = None) -> None:
    with _get_conn(_resolve_db_path(db_path)) as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                domain TEXT NOT NULL,
                summary TEXT NOT NULL,
                rationale TEXT DEFAULT '',
                outcome TEXT DEFAULT '',
                tags TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS initiatives (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                summary TEXT DEFAULT ''
            );
            CREATE TABLE IF NOT EXISTS advice_given (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                domain TEXT NOT NULL,
                query_summary TEXT NOT NULL,
                advice_summary TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                session_id        TEXT PRIMARY KEY,
                title             TEXT NOT NULL,
                created_at        TEXT NOT NULL,
                updated_at        TEXT NOT NULL,
                caller_person_id  INTEGER
            );
            CREATE TABLE IF NOT EXISTS chat_messages (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role       TEXT NOT NULL,
                content    TEXT NOT NULL,
                created_at TEXT NOT NULL,
                action_chips TEXT,
                stopped INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (session_id) REFERENCES sessions(session_id)
            );
            CREATE TABLE IF NOT EXISTS scheduled_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                run_at TEXT NOT NULL,
                channel TEXT NOT NULL,
                channel_ref TEXT NOT NULL,
                intent_text TEXT NOT NULL,
                originating_session_id TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                attempts INTEGER NOT NULL DEFAULT 0,
                last_error TEXT DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_scheduled_due
                ON scheduled_actions(status, run_at);
            CREATE TABLE IF NOT EXISTS voice_personas (
                slug TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                body TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
        """)
        # Additive migration: the Departments feature (Phase 1) tags every
        # episodic row with the department slug that owns it. Pre-existing
        # databases predate the column; PRAGMA-guarded ALTERs make second-boot
        # a no-op (mirroring `audit/logger.py:155`). Concurrent workers booting
        # at the same moment can race the ALTER — SQLite raises
        # OperationalError("duplicate column name") on the loser; treat as success.
        for table in ("decisions", "initiatives", "advice_given", "scheduled_actions"):
            existing = {
                row["name"] for row in conn.execute(f"PRAGMA table_info({table})")
            }
            if "department" not in existing:
                try:
                    conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN department TEXT NOT NULL DEFAULT ''"
                    )
                except sqlite3.OperationalError as exc:
                    if "duplicate column" not in str(exc).lower():
                        raise

        # Additive migration: who an initiative is private to (NULL: the
        # team's, as every row from before the column is).
        # ``shared_by_person_id``: who shared one of theirs with the team.
        _init_existing = {row["name"] for row in conn.execute("PRAGMA table_info(initiatives)")}
        for _col_name in ("private_to_person_id", "shared_by_person_id"):
            if _col_name not in _init_existing:
                try:
                    conn.execute(f"ALTER TABLE initiatives ADD COLUMN {_col_name} INTEGER")
                except sqlite3.OperationalError as exc:
                    if "duplicate column" not in str(exc).lower():
                        raise

        # Phase 5 additive migration: tag decisions and advice with the
        # conversation session that produced them. initiatives stay unscoped
        # (company-wide).
        for table in ("decisions", "advice_given"):
            existing = {
                row["name"] for row in conn.execute(f"PRAGMA table_info({table})")
            }
            if "session_id" not in existing:
                try:
                    conn.execute(
                        f"ALTER TABLE {table} ADD COLUMN session_id TEXT NOT NULL DEFAULT ''"
                    )
                except sqlite3.OperationalError as exc:
                    if "duplicate column" not in str(exc).lower():
                        raise

        # Additive migration: persist per-assistant-message action chips (the
        # tool-action pills) so reopening a saved session shows them instead of
        # bare prose. Nullable JSON TEXT; legacy rows stay NULL.
        _cm_existing = {
            row["name"] for row in conn.execute("PRAGMA table_info(chat_messages)")
        }
        if "action_chips" not in _cm_existing:
            try:
                conn.execute("ALTER TABLE chat_messages ADD COLUMN action_chips TEXT")
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise

        # Additive migration: what an assistant reply looked at and which part
        # of the analysis it had to leave out (orchestrator/answer_sources.py),
        # shown under the reply in the web chat. Nullable JSON TEXT
        # {"sources": [...], "unavailable": [...]}; legacy rows stay NULL.
        if "sources" not in _cm_existing:
            try:
                conn.execute("ALTER TABLE chat_messages ADD COLUMN sources TEXT")
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise

        # Additive migration: the steps an assistant reply took, for the
        # chat's "What I did" timeline (orchestrator/turn_timeline.py).
        # Nullable JSON TEXT {"task", "seconds", "steps": [...], "reads"};
        # legacy rows stay NULL.
        if "steps" not in _cm_existing:
            try:
                conn.execute("ALTER TABLE chat_messages ADD COLUMN steps TEXT")
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise

        # Additive migration: flag an assistant message the user stopped
        # mid-stream, so the "Stopped" marker survives a reload instead of a
        # truncated reply reading as a complete one. Legacy rows default to 0.
        if "stopped" not in _cm_existing:
            try:
                conn.execute(
                    "ALTER TABLE chat_messages "
                    "ADD COLUMN stopped INTEGER NOT NULL DEFAULT 0"
                )
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise

        # Attunement: who actually sent each message (the resolved rostered
        # Person, never the session owner's principal fallback) and the
        # explicit thumbs up/down on an assistant reply. Both nullable; legacy
        # rows stay NULL and are never used for per-person learning.
        for col, ddl in (
            ("sender_person_id", "INTEGER"),
            ("feedback", "TEXT"),
            ("feedback_note", "TEXT"),
            # Who left the feedback: the reply's own speaker's reaction is
            # what their working-style profile learns from; the principal
            # rating someone else's session is not that person's reaction.
            ("feedback_by_person_id", "INTEGER"),
            # Where a user message was written: "host" for a host origin's
            # page (api.caller.from_host), else NULL. A conversation holding
            # such a line stays read-only on every surface
            # (session_store.host_wrote).
            ("sender_surface", "TEXT"),
            # An assistant reply the Executive wrote again after a second
            # look (``second_look``): what the first one said, so the chat
            # can mark it "Edited" and show what changed. NULL otherwise.
            ("edited_from", "TEXT"),
        ):
            if col not in _cm_existing:
                try:
                    conn.execute(f"ALTER TABLE chat_messages ADD COLUMN {col} {ddl}")
                except sqlite3.OperationalError as exc:
                    if "duplicate column" not in str(exc).lower():
                        raise

        # Phase 4 additive columns for scheduled_actions only.
        _sa_existing = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(scheduled_actions)")
        }
        for col, ddl in (
            ("kind", "TEXT NOT NULL DEFAULT 'ad_hoc'"),
            ("assigned_to_person_id", "INTEGER"),
            ("awaiting_response_since", "TEXT"),
            # Nudge-engine dedup key. Nullable so existing/non-nudge rows are
            # unaffected; partial index below keeps lookups O(log n).
            ("scope_key", "TEXT"),
            # Authority scope the action's approver must hold. Read by the
            # scheduler runner at gate time so dept-scoped proposals can
            # route to a non-principal approver (e.g. vendor_onboarding
            # → the Product head). Nullable; None falls back to WILDCARD.
            ("required_scope", "TEXT"),
            # Who queued the row (ScheduledAction.created_by_person_id).
            ("created_by_person_id", "INTEGER"),
            # Tasks (kind 'open_loop', attunement/open_loops.py): the status
            # while open, notes, when it last changed, and on close when and
            # why, plus the due time it had so a reopen can restore it.
            ("task_status", "TEXT"),
            ("task_notes", "TEXT"),
            ("task_updated_at", "TEXT"),
            ("task_completed_at", "TEXT"),
            ("task_closed_reason", "TEXT"),
            ("task_closed_due_at", "TEXT"),
            # A task from someone's own chat: theirs and its assignee's to
            # see (attunement.open_loops.visible_to). NULL: the team's.
            ("private_to_person_id", "INTEGER"),
            # ScheduledAction.repeat / repeat_until.
            ("repeat", "TEXT"),
            ("repeat_until", "TEXT"),
            # ScheduledAction.title.
            ("title", "TEXT"),
            # ScheduledAction.read_since / read_since_turn_in.
            ("read_since", "TEXT"),
            ("read_since_turn_in", "TEXT"),
        ):
            if col not in _sa_existing:
                try:
                    conn.execute(
                        f"ALTER TABLE scheduled_actions ADD COLUMN {col} {ddl}"
                    )
                except sqlite3.OperationalError as exc:
                    if "duplicate column" not in str(exc).lower():
                        raise

        # Partial index on the nudge-dedup key. Only nudge rows ever set
        # scope_key, so a partial index keeps it small even with millions of
        # legacy rows.
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_scheduled_scope_key "
            "ON scheduled_actions(scope_key, created_at DESC) "
            "WHERE scope_key IS NOT NULL"
        )

        # Attunement: per-UTC-day ceiling on open-loop extraction model calls.
        conn.execute(
            "CREATE TABLE IF NOT EXISTS attunement_usage ("
            "  day TEXT PRIMARY KEY,"
            "  calls INTEGER NOT NULL DEFAULT 0"
            ")"
        )

        # Attunement working-style profiles: at most a few short style rules
        # per person, learned from their own reactions and requests, plus
        # the bookkeeping that paces the learning pass
        # (attunement/style.py). History keeps every change for review.
        conn.execute(
            "CREATE TABLE IF NOT EXISTS attunement_profiles ("
            "  person_id INTEGER PRIMARY KEY,"
            "  rules TEXT NOT NULL DEFAULT '[]',"
            "  locked INTEGER NOT NULL DEFAULT 0,"
            "  updated_at TEXT,"
            "  updated_by TEXT,"
            "  last_pass_at TEXT,"
            "  pass_day TEXT,"
            "  passes_today INTEGER NOT NULL DEFAULT 0,"
            "  last_message_id INTEGER NOT NULL DEFAULT 0"
            ")"
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS attunement_profile_history ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  person_id INTEGER NOT NULL,"
            "  created_at TEXT NOT NULL,"
            "  rules TEXT NOT NULL,"
            "  locked INTEGER NOT NULL DEFAULT 0,"
            "  updated_by TEXT NOT NULL"
            ")"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_attunement_profile_history_person "
            "ON attunement_profile_history(person_id, id)"
        )

        # Act as me: who has it on, and each person's "How I write" profile
        # with its history (delegation/). Per company, like the rest.
        from openexecutive.delegation.schema import ensure_schema as _ensure_delegation_schema

        _ensure_delegation_schema(conn)

        # Always in the loop: dated notes of what happened, each person's
        # switches and the conversations not to remember (memory/history.py).
        from openexecutive.memory.history_schema import ensure_schema as _ensure_history_schema

        _ensure_history_schema(conn)

        # Attunement outcome ledger: one row per proactive DM to a rostered
        # person, resolved replied / acted / void / ignored
        # (attunement/outcomes.py).
        conn.execute(
            "CREATE TABLE IF NOT EXISTS proactive_outcomes ("
            "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  created_at TEXT NOT NULL,"
            "  person_id INTEGER NOT NULL,"
            "  source TEXT NOT NULL,"
            "  ref TEXT,"
            "  channel TEXT NOT NULL,"
            "  channel_ref TEXT NOT NULL,"
            "  outbound_context_id INTEGER,"
            "  outcome TEXT,"
            "  resolved_at TEXT"
            ")"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_proactive_outcomes_person "
            "ON proactive_outcomes(person_id, created_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_proactive_outcomes_ref "
            "ON proactive_outcomes(ref) WHERE ref IS NOT NULL"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_proactive_outcomes_ctx "
            "ON proactive_outcomes(outbound_context_id) WHERE outbound_context_id IS NOT NULL"
        )

        # Attunement open loops: at most one OPEN loop per scope_key. Closing a
        # loop clears awaiting_response_since, which takes it out of the index,
        # so the same ask can be reopened later. The insert path relies on this
        # to dedupe concurrent extraction passes (INSERT hits IntegrityError).
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_scheduled_open_loop_scope "
            "ON scheduled_actions(scope_key) "
            "WHERE kind = 'open_loop' AND awaiting_response_since IS NOT NULL"
        )

        # Multi-user scoping: tag each session with the Person who started it
        # so the Recent-chats sidebar can filter by caller. Nullable for
        # legacy rows created before this column existed — those are hidden
        # from list_sessions() (NULL = ? is never true) but still reachable
        # by direct session_id URL.
        _sessions_existing = {
            row["name"] for row in conn.execute("PRAGMA table_info(sessions)")
        }
        if "caller_person_id" not in _sessions_existing:
            try:
                conn.execute(
                    "ALTER TABLE sessions ADD COLUMN caller_person_id INTEGER"
                )
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise
        # Host origins: 1 once a host origin's page wrote a line here
        # (session_store.host_wrote). Never cleared, rewinding included: the
        # line's words could otherwise be sent again as the person's own.
        if "host_wrote" not in _sessions_existing:
            try:
                conn.execute(
                    "ALTER TABLE sessions ADD COLUMN host_wrote INTEGER NOT NULL DEFAULT 0"
                )
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise
        # Act as me: 1 once a turn here read or drafted in the speaker's own
        # mailbox — from then on the conversation is its owner's alone, the
        # principal included (session_store.mark_mail_private).
        if "mail_private" not in _sessions_existing:
            try:
                conn.execute(
                    "ALTER TABLE sessions ADD COLUMN mail_private INTEGER NOT NULL DEFAULT 0"
                )
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise
        # How many history messages the conversation held when a turn last
        # read that mail: the lockdown is carried only while that turn is in
        # the model's view (session_store.mail_read_at). NULL = unknown, so it
        # is always carried. A conversation that read mail before the column
        # existed counts as having read it now, so its hold lifts 20 to 30
        # messages on instead of never.
        if "mail_read_at" not in _sessions_existing:
            try:
                conn.execute("ALTER TABLE sessions ADD COLUMN mail_read_at INTEGER")
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise
            conn.execute(
                "UPDATE sessions SET mail_read_at = (SELECT COUNT(*) FROM chat_messages "
                "WHERE chat_messages.session_id = sessions.session_id) "
                "WHERE mail_private = 1 AND mail_read_at IS NULL"
            )
        # Chat list controls (session_store.set_pinned / rename_session): when
        # the owner pinned the chat (NULL = not pinned), and 1 once they named
        # it, so the auto-title never writes over their name.
        if "pinned_at" not in _sessions_existing:
            try:
                conn.execute("ALTER TABLE sessions ADD COLUMN pinned_at TEXT")
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise
        if "title_locked" not in _sessions_existing:
            try:
                conn.execute(
                    "ALTER TABLE sessions ADD COLUMN title_locked INTEGER NOT NULL DEFAULT 0"
                )
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise
        # Chat topics (memory/chat_topics.py): the topic a chat is grouped
        # under on its owner's Chats page, and who put it there. NULL source =
        # not looked at yet; 'auto' = the model chose (topic_id NULL = none
        # fits); 'owner' = the owner moved or ungrouped it, never retagged.
        if "topic_id" not in _sessions_existing:
            try:
                conn.execute("ALTER TABLE sessions ADD COLUMN topic_id INTEGER")
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise
        if "topic_source" not in _sessions_existing:
            try:
                conn.execute("ALTER TABLE sessions ADD COLUMN topic_source TEXT")
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise
        # One person's topics. `kept` = the owner named, pinned or filed a chat
        # under it, so it shows even with one chat and is never merged away.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_topics (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_person_id  INTEGER NOT NULL,
                name             TEXT NOT NULL COLLATE NOCASE,
                kept             INTEGER NOT NULL DEFAULT 0,
                pinned_at        TEXT,
                created_at       TEXT NOT NULL,
                UNIQUE (owner_person_id, name)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_topic ON sessions(topic_id)"
        )
        # A topic's area: a broader matter it shares with other topics (one
        # property, deal or client), shown as one heading over them. NULL =
        # not looked at yet; '' = looked at, none. `area_kept` = the owner
        # renamed or ungrouped its area, so the model leaves it alone.
        _topics_existing = {r[1] for r in conn.execute("PRAGMA table_info(chat_topics)").fetchall()}
        # A focus area is a topic the person made one (`focus`): it stays with
        # no chat in it, and `notes` are what they want the Executive to keep
        # in mind in its chats, with the files and people they added to it
        # (chat_topic_files / chat_topic_people).
        for column, ddl in (
            ("area", "ALTER TABLE chat_topics ADD COLUMN area TEXT COLLATE NOCASE"),
            ("area_kept", "ALTER TABLE chat_topics ADD COLUMN area_kept INTEGER NOT NULL DEFAULT 0"),
            ("focus", "ALTER TABLE chat_topics ADD COLUMN focus INTEGER NOT NULL DEFAULT 0"),
            ("notes", "ALTER TABLE chat_topics ADD COLUMN notes TEXT NOT NULL DEFAULT ''"),
        ):
            if column not in _topics_existing:
                try:
                    conn.execute(ddl)
                except sqlite3.OperationalError as exc:
                    if "duplicate column" not in str(exc).lower():
                        raise
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_topic_files (
                topic_id  INTEGER NOT NULL,
                filename  TEXT NOT NULL,
                added_at  TEXT NOT NULL,
                PRIMARY KEY (topic_id, filename)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_topic_people (
                topic_id   INTEGER NOT NULL,
                person_id  INTEGER NOT NULL,
                added_at   TEXT NOT NULL,
                PRIMARY KEY (topic_id, person_id)
            )
            """
        )
        # Topics saved from a "no topic" reply ("Write none") before the
        # name check caught that wording: their chats go under no topic.
        from openexecutive.memory.chat_topics import drop_no_topic_topics

        drop_no_topic_topics(conn)
        # Who a chat's owner shared it with, to read (session_store.share_session).
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS session_shares (
                session_id          TEXT NOT NULL,
                person_id           INTEGER NOT NULL,
                shared_by_person_id INTEGER,
                created_at          TEXT NOT NULL,
                PRIMARY KEY (session_id, person_id)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_session_shares_person ON session_shares(person_id)"
        )
        # How far each person has read each chat (session_store.mark_seen):
        # the newest chat_messages.id they had on screen. A reply that lands
        # after it (a booked call's report, a background turn) is new to them
        # until they open the chat. Created once with every chat counted as
        # read by its owner, so nothing old shows as new.
        seen_is_new = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'chat_seen'"
        ).fetchone() is None
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_seen (
                session_id  TEXT NOT NULL,
                person_id   INTEGER NOT NULL,
                up_to       INTEGER NOT NULL,
                PRIMARY KEY (session_id, person_id)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_messages_session ON chat_messages(session_id, id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_caller ON sessions(caller_person_id)"
        )
        if seen_is_new:
            conn.execute(
                "INSERT OR IGNORE INTO chat_seen (session_id, person_id, up_to) "
                "SELECT s.session_id, s.caller_person_id, COALESCE(MAX(m.id), 0) "
                "FROM sessions s LEFT JOIN chat_messages m ON m.session_id = s.session_id "
                "WHERE s.caller_person_id IS NOT NULL GROUP BY s.session_id"
            )
        # A chat that changed topic, moved on into a new chat
        # (memory/chat_branch.py): the old chat keeps a row saying where its
        # messages went, and the new chat a short background carried over.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_moves (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                from_session_id  TEXT NOT NULL,
                to_session_id    TEXT NOT NULL,
                after_message_id INTEGER NOT NULL DEFAULT 0,
                first_message_id INTEGER NOT NULL,
                last_message_id  INTEGER NOT NULL,
                message_count    INTEGER NOT NULL,
                summary          TEXT NOT NULL DEFAULT '',
                moved_by         INTEGER,
                created_at       TEXT NOT NULL,
                undone_at        TEXT
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_moves_from ON chat_moves(from_session_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_chat_moves_to ON chat_moves(to_session_id)"
        )
        # A main chat's one-line notes about its side chats (chat_messages.note,
        # from the main chat that was taken out) are set aside, not deleted:
        # nothing reads them any more, and as ordinary rows they would show to
        # whoever a chat is shared with and read as the Executive's own words.
        if "note" in _cm_existing and conn.execute(
            "SELECT 1 FROM chat_messages WHERE note IS NOT NULL LIMIT 1"
        ).fetchone():
            # Named columns, so a column chat_messages gains later never
            # breaks the copy.
            cols = "id, session_id, role, content, created_at, note"
            conn.execute(
                f"CREATE TABLE IF NOT EXISTS chat_message_notes_set_aside "
                f"AS SELECT {cols} FROM chat_messages WHERE 0"
            )
            conn.execute(
                f"INSERT INTO chat_message_notes_set_aside ({cols}) "
                f"SELECT {cols} FROM chat_messages WHERE note IS NOT NULL"
            )
            conn.execute("DELETE FROM chat_messages WHERE note IS NOT NULL")
        # Held the chat's automatic new-chat offers, which were removed (a
        # chat moves only when its owner asks); no longer written.
        if "branch_topics" not in _sessions_existing:
            try:
                conn.execute("ALTER TABLE sessions ADD COLUMN branch_topics TEXT")
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise

        # Trust-ledger tables (first-climb autonomy, Build 1+2).
        # `decision_instances` is the correlation unit: links a proposal, its
        # human resolution (approve/edit/reject), and any subsequent reversal.
        # `decision_class_state` holds the per-class mode (propose /
        # auto_execute) written by the evaluator job (Build 3).
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS decision_instances (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                decision_class TEXT NOT NULL,
                created_at TEXT NOT NULL,
                department TEXT NOT NULL DEFAULT '',
                originating_session_id TEXT,
                proposed_payload_json TEXT NOT NULL,
                idempotency_key TEXT,
                gate_mode TEXT NOT NULL DEFAULT 'propose',
                approver_person_id INTEGER,
                confidence REAL,
                status TEXT NOT NULL DEFAULT 'proposed',
                resolved_at TEXT,
                resolver_person_id INTEGER,
                final_payload_json TEXT,
                external_event_id TEXT,
                reversal_reason TEXT,
                severity TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS idx_di_class_created
                ON decision_instances(decision_class, created_at DESC);
            CREATE UNIQUE INDEX IF NOT EXISTS idx_di_idem
                ON decision_instances(idempotency_key)
                WHERE idempotency_key IS NOT NULL;

            CREATE TABLE IF NOT EXISTS decision_class_state (
                decision_class TEXT PRIMARY KEY,
                mode TEXT NOT NULL DEFAULT 'propose',
                updated_at TEXT NOT NULL,
                last_eval_json TEXT,
                breaker_tripped_at TEXT
            );

            -- Links an outbound DM oe sent back to the conversation that
            -- triggered it, so the recipient's reply can be hydrated with the
            -- backstory instead of landing in a context-free per-person
            -- session. One-shot consumed on first matched reply. See the
            -- OutboundContext model + insert/find/consume helpers below.
            CREATE TABLE IF NOT EXISTS outbound_context (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                channel TEXT NOT NULL,
                channel_ref TEXT NOT NULL,
                recipient_person_id INTEGER,
                outbound_text TEXT NOT NULL,
                originating_session_id TEXT,
                outbound_message_id TEXT,
                consumed_at TEXT,
                status TEXT NOT NULL DEFAULT 'open'
            );
            CREATE INDEX IF NOT EXISTS idx_outbound_ctx_lookup
                ON outbound_context(channel, channel_ref, status, created_at DESC);

            -- One-shot data migrations. Schema changes above are idempotent
            -- DDL and need no bookkeeping; this table is for sweeps that must
            -- run exactly once per DB (e.g. cancelling rows a removed feature
            -- left behind). A migration inserts its name when it has applied.
            CREATE TABLE IF NOT EXISTS app_migrations (
                name TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            );
        """)


def _mirror_to_dept_honcho(
    *,
    department: str,
    kind: str,
    body: str,
    person_id: int | None,
) -> None:
    """Best-effort mirror of an episodic row into the dept peer's Honcho timeline.

    Skipped when ``department`` is empty or the literal ``"general"`` —
    those rows have no dept peer to land in. SQL is the system of record;
    a Honcho failure (no loop, disabled, network error) never affects
    the episodic INSERT that just committed. The wrapper itself audits
    every call that reaches Honcho via the peer_memory event type (a
    disabled call writes no row).

    Type ``kind`` must be one of the literals accepted by
    ``honcho_client.NoteKind`` — typing at the boundary keeps mypy
    honest at call sites.
    """
    if not department or department == "general":
        return
    # Local import keeps the episodic module importable in environments
    # where the honcho extra isn't installed (no settings.honcho_enabled
    # would short-circuit anyway, but defensive isolation matters here
    # because episodic is one of the lowest-level modules in the stack).
    from openexecutive.memory.honcho_client import NoteKind, append_department_note

    # Typed cast at the boundary so mypy sees a NoteKind, not a free str.
    note_kind: NoteKind = kind  # type: ignore[assignment]
    append_department_note(
        department_slug=department,
        kind=note_kind,
        body=body,
        person_id=person_id,
    )


def _as_decision(fact: Any) -> Decision:
    """A decision fact (``memory.facts``) in the shape the decision readers
    have always returned."""
    return Decision(
        id=fact.id, timestamp=fact.created_at, domain=fact.department or "general",
        summary=fact.statement, outcome=fact.outcome, department=fact.department,
        session_id=fact.session_id or "",
    )


def store_decision(
    domain: str,
    summary: str,
    rationale: str = "",
    tags: str = "",
    department: str = "",
    session_id: str = "",
    person_id: int | None = None,
    db_path: Path | None = None,
) -> Decision:
    """Keep a decision as a standing fact (``memory.facts``, ``decision=1``)
    and mirror it into the department's peer memory. Its subject is the
    whole summary, so two decisions that only start alike stay apart; the
    same summary again replaces the earlier one."""
    from openexecutive.memory import facts

    statement = " ".join(f"{summary} {rationale}".split()) if rationale else " ".join(summary.split())
    subject = " ".join(summary.split())[: facts.SUBJECT_MAX]
    if not subject:
        raise ValueError("a decision needs a summary")
    same = next(
        (f for f in facts.decision_rows(department=department, limit=50, db_path=db_path)
         if f.statement == statement and facts.subject_key(f.subject) == facts.subject_key(subject)),
        None,
    )
    if same is not None:
        # Already kept as it stands: no new row, and the department already
        # has the note.
        return _as_decision(same)
    fact, _ = facts.record_fact(
        subject=subject, statement=statement, source_quote="", session_id=session_id or None,
        decision=True, department=department, db_path=db_path,
    )
    body_parts = [f"Decision ({domain}): {summary}"]
    if rationale:
        body_parts.append(f"Rationale: {rationale}")
    _mirror_to_dept_honcho(
        department=department,
        kind="decision",
        body="\n".join(body_parts),
        person_id=person_id,
    )
    return _as_decision(fact)


def store_initiative(
    title: str,
    status: str,
    summary: str = "",
    department: str = "",
    person_id: int | None = None,
    db_path: Path | None = None,
    updated_by_person_id: int | None = None,
    private_to_person_id: int | None = None,
) -> None:
    """Keep an initiative, or update the one with this title.

    ``private_to_person_id`` is whose own chat it came up in: a new one is
    theirs alone until they share it. The title is matched among the rows
    that person reads (their own first, then the team's), so one person's
    private project is never updated, or revealed, by another's turn. A team
    project stays the team's whoever mentions it, and a turn in someone's
    own chat moves only its status: what they said there about it is not
    written into the summary everyone reads."""
    resolved = _resolve_db_path(db_path)
    now = datetime.now(UTC).isoformat()
    is_insert = False
    is_status_change = False
    is_real_update = False
    with _get_conn(resolved) as conn:
        existing = conn.execute(
            "SELECT id, status, summary, private_to_person_id FROM initiatives WHERE title = ? "
            "AND (private_to_person_id IS NULL OR private_to_person_id = ?) "
            "ORDER BY private_to_person_id IS NOT NULL DESC, status = 'completed', updated_at DESC LIMIT 1",
            (title, private_to_person_id),
        ).fetchone()
        if (
            existing is not None and private_to_person_id is not None
            and existing["private_to_person_id"] is None
        ):
            summary = existing["summary"] or ""
        if existing:
            is_status_change = existing["status"] != status
            is_real_update = is_status_change or (
                bool(summary) and summary != (existing["summary"] or "")
            )
            # Only overwrite an existing department when the caller actually
            # passed a non-empty value — preserves the original tag if the
            # update path is invoked without department context.
            if department:
                conn.execute(
                    "UPDATE initiatives SET status = ?, updated_at = ?, summary = ?, department = ? WHERE id = ?",
                    (status, now, summary, department, existing["id"]),
                )
            else:
                conn.execute(
                    "UPDATE initiatives SET status = ?, updated_at = ?, summary = ? WHERE id = ?",
                    (status, now, summary, existing["id"]),
                )
        else:
            is_insert = True
            conn.execute(
                "INSERT INTO initiatives (title, status, created_at, updated_at, summary, department, "
                "private_to_person_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (title, status, now, now, summary, department, private_to_person_id),
            )
    if existing and is_real_update:
        # Only a real change answers a check-in — a same-status re-mention
        # during routine extraction does not.
        _resolve_initiative_outreach(int(existing["id"]), updated_by_person_id, resolved)
    # Mirror only on a new initiative OR a real status transition.
    # Idempotent upserts (same title + same status) don't fire — that
    # would spam the dept peer with redundant notes on every routine
    # extraction pass. A private one is not the department's to hear of.
    private = private_to_person_id is not None and (
        is_insert or existing["private_to_person_id"] is not None
    )
    if (is_insert or is_status_change) and not private:
        body = f"Initiative '{title}' → status={status}"
        if summary:
            body = f"{body}\n{summary}"
        _mirror_to_dept_honcho(
            department=department,
            kind="initiative_update",
            body=body,
            person_id=person_id,
        )


def store_advice(
    domain: str,
    query_summary: str,
    advice_summary: str,
    department: str = "",
    session_id: str = "",
    person_id: int | None = None,
    db_path: Path | None = None,
) -> None:
    now = datetime.now(UTC)
    dedup_window_start = (now - timedelta(days=7)).isoformat()
    advice_prefix = advice_summary[:80]
    with _get_conn(_resolve_db_path(db_path)) as conn:
        existing = conn.execute(
            "SELECT id FROM advice_given"
            " WHERE domain = ? AND timestamp > ? AND substr(advice_summary, 1, 80) = ? AND session_id = ?",
            (domain, dedup_window_start, advice_prefix, session_id),
        ).fetchone()
        if existing:
            logger.debug("Skipping duplicate advice in domain=%s (matches row %d)", domain, existing["id"])
            return
        conn.execute(
            "INSERT INTO advice_given (timestamp, domain, query_summary, advice_summary, department, session_id)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (now.isoformat(), domain, query_summary, advice_summary, department, session_id),
        )
    body = f"Query: {query_summary}\nAdvice ({domain}): {advice_summary}"
    _mirror_to_dept_honcho(
        department=department,
        kind="advice",
        body=body,
        person_id=person_id,
    )


def get_recent_advice(
    limit: int = 5,
    db_path: Path | None = None,
    session_id: str = "",
) -> list[Advice]:
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return []
    with _get_conn(resolved) as conn:
        if session_id:
            # Every conversation of a chat app's stream shares what it
            # decided (memory.conversation_ids).
            rows = conn.execute(
                f"SELECT * FROM advice_given WHERE {family_clause()}"
                " ORDER BY timestamp DESC LIMIT ?",
                (*family_params(session_id), limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM advice_given ORDER BY timestamp DESC LIMIT ?", (limit,)
            ).fetchall()
    return [Advice(**dict(row)) for row in rows]


def get_recent_decisions(
    limit: int = 10,
    db_path: Path | None = None,
    *,
    reader: int | None = None,
) -> list[Decision]:
    """The newest decisions (decision facts), newest first: the team's, and
    with ``reader`` that person's private ones too (``facts._seen_by``)."""
    from openexecutive.memory import facts

    if not _resolve_db_path(db_path).exists():
        return []
    return [_as_decision(f) for f in facts.decision_rows(limit=limit, reader=reader, db_path=db_path)]


def has_department_decision_since(
    department: str,
    since: datetime,
    db_path: Path | None = None,
) -> bool:
    """True when a decision tagged ``department`` was made after ``since``.
    Filtered in SQL, so a busy company's newest decisions cannot hide one
    department's."""
    from openexecutive.memory import facts

    if not department or not _resolve_db_path(db_path).exists():
        return False
    return bool(facts.decision_rows(since=since, department=department, limit=1, db_path=db_path))


def decisions_since(
    since: datetime,
    *,
    limit: int = 20,
    db_path: Path | None = None,
    reader: int | None = None,
) -> list[Decision]:
    """Decisions made after ``since``, newest first (the weekly review's
    "this week's decisions")."""
    from openexecutive.memory import facts

    if not _resolve_db_path(db_path).exists():
        return []
    return [_as_decision(f) for f in facts.decision_rows(since=since, limit=limit, reader=reader, db_path=db_path)]


def decisions_awaiting_outcome(
    older_than: datetime,
    *,
    limit: int = 3,
    db_path: Path | None = None,
    reader: int | None = None,
) -> list[Decision]:
    """Decisions made before ``older_than`` with no outcome recorded yet,
    newest first — the weekly review asks "how did this turn out?" about
    these, and ``record_decision_outcome`` fills the outcome in. An outcome
    of only whitespace counts as empty."""
    from openexecutive.memory import facts

    if not _resolve_db_path(db_path).exists():
        return []
    rows = facts.decision_rows(
        before=older_than, awaiting_outcome=True, limit=limit, reader=reader, db_path=db_path
    )
    return [_as_decision(f) for f in rows]


_INITIATIVE_SEEN = "(private_to_person_id IS NULL OR private_to_person_id = ?)"


def initiative_readable(initiative: Initiative, reader: int | None) -> bool:
    """Whether ``reader`` reads this initiative: the team's, or their own."""
    return initiative.private_to_person_id is None or (
        reader is not None and initiative.private_to_person_id == reader
    )


def get_active_initiatives(
    db_path: Path | None = None, *, reader: int | None = None
) -> list[Initiative]:
    """The initiatives not yet completed: the team's, and with ``reader``
    that person's private ones too."""
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return []
    with _get_conn(resolved) as conn:
        rows = conn.execute(
            f"SELECT * FROM initiatives WHERE status != 'completed' AND {_INITIATIVE_SEEN} "
            "ORDER BY updated_at DESC",
            (reader,),
        ).fetchall()
    return [Initiative(**dict(row)) for row in rows]


def get_recent_initiatives(
    limit: int = 10,
    db_path: Path | None = None,
    *,
    reader: int | None = None,
) -> list[Initiative]:
    """Most recently kicked-off initiatives, newest first: the team's, and
    with ``reader`` that person's private ones too.

    Ordered by `created_at` DESC — the activity rail surfaces these as
    "kicked off initiative" events.
    """
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return []
    with _get_conn(resolved) as conn:
        rows = conn.execute(
            f"SELECT * FROM initiatives WHERE {_INITIATIVE_SEEN} ORDER BY created_at DESC LIMIT ?",
            (reader, limit),
        ).fetchall()
    return [Initiative(**dict(row)) for row in rows]


def list_decisions(db_path: Path | None = None, *, reader: int | None = None) -> list[Decision]:
    from openexecutive.memory import facts

    if not _resolve_db_path(db_path).exists():
        return []
    return [_as_decision(f) for f in facts.decision_rows(limit=1000, reader=reader, db_path=db_path)]


def list_initiatives(
    db_path: Path | None = None, *, reader: int | None = None, everyone: bool = False
) -> list[Initiative]:
    """Every initiative ``reader`` reads (the team's and their own), newest
    update first. ``everyone`` lists all of them whoever they belong to: for
    an export of the whole install, never for a person's page."""
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return []
    with _get_conn(resolved) as conn:
        if everyone:
            rows = conn.execute("SELECT * FROM initiatives ORDER BY updated_at DESC").fetchall()
        else:
            rows = conn.execute(
                f"SELECT * FROM initiatives WHERE {_INITIATIVE_SEEN} ORDER BY updated_at DESC",
                (reader,),
            ).fetchall()
    return [Initiative(**dict(row)) for row in rows]


def list_advice(db_path: Path | None = None) -> list[Advice]:
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return []
    with _get_conn(resolved) as conn:
        rows = conn.execute(
            "SELECT * FROM advice_given ORDER BY timestamp DESC"
        ).fetchall()
    return [Advice(**dict(row)) for row in rows]


def get_decision(
    decision_id: int, db_path: Path | None = None, *, reader: int | None = None
) -> Decision | None:
    """The active decision fact ``decision_id`` when ``reader`` may read it
    (the team's, or private to them), else None."""
    from openexecutive.memory import facts

    if not _resolve_db_path(db_path).exists():
        return None
    fact = facts.get_fact(decision_id, db_path=db_path)
    if fact is None or not fact.decision or fact.status != "active" or not facts.readable(fact, reader):
        return None
    return _as_decision(fact)


def get_initiative(
    initiative_id: int, db_path: Path | None = None, *, reader: int | None = None
) -> Initiative | None:
    """The initiative when ``reader`` reads it (the team's, or their own),
    else None."""
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return None
    with _get_conn(resolved) as conn:
        row = conn.execute(
            f"SELECT * FROM initiatives WHERE id = ? AND {_INITIATIVE_SEEN}", (initiative_id, reader)
        ).fetchone()
    return Initiative(**dict(row)) if row else None


def share_initiative(
    initiative_id: int, *, shared: bool, person_id: int, db_path: Path | None = None
) -> Initiative | None:
    """Share ``person_id``'s own private initiative with the team
    (``shared``), or take back one they shared. None when it isn't theirs to
    move: only its owner shares it, and only the person who shared it (kept
    in ``shared_by_person_id``) makes it private again. Sharing one whose
    title the team is already running folds it into the team's row, which
    stays as the team has it."""
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return None
    now = datetime.now(UTC).isoformat()
    with _get_conn(resolved) as conn:
        row = conn.execute("SELECT * FROM initiatives WHERE id = ?", (initiative_id,)).fetchone()
        if row is None:
            return None
        if shared:
            if row["private_to_person_id"] != person_id:
                return None
            # A project of this title the team is still running: theirs
            # stands as it is (its status and summary are the team's), and
            # the private one folds into it. A completed one is left alone
            # and this one becomes the team's in its own right.
            twin = conn.execute(
                "SELECT id FROM initiatives WHERE title = ? AND private_to_person_id IS NULL "
                "AND status != 'completed' ORDER BY updated_at DESC LIMIT 1",
                (row["title"],),
            ).fetchone()
            if twin is not None:
                conn.execute("DELETE FROM initiatives WHERE id = ?", (initiative_id,))
                initiative_id = int(twin["id"])
            else:
                conn.execute(
                    "UPDATE initiatives SET private_to_person_id = NULL, shared_by_person_id = ?, "
                    "updated_at = ? WHERE id = ?",
                    (person_id, now, initiative_id),
                )
        else:
            if row["private_to_person_id"] is not None or row["shared_by_person_id"] != person_id:
                return None
            conn.execute(
                "UPDATE initiatives SET private_to_person_id = ?, shared_by_person_id = NULL, "
                "updated_at = ? WHERE id = ?",
                (person_id, now, initiative_id),
            )
        out = conn.execute("SELECT * FROM initiatives WHERE id = ?", (initiative_id,)).fetchone()
    return Initiative(**dict(out)) if out else None


def get_advice(advice_id: int, db_path: Path | None = None) -> Advice | None:
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return None
    with _get_conn(resolved) as conn:
        row = conn.execute(
            "SELECT * FROM advice_given WHERE id = ?", (advice_id,)
        ).fetchone()
    return Advice(**dict(row)) if row else None


def current_decision(
    decision_id: int, db_path: Path | None = None, *, reader: int | None = None
) -> Decision | None:
    """The decision as it stands now: ``decision_id``, or the edit that
    replaced it (an edit is a new fact, ``superseded_by``). None for one
    ``reader`` may not read."""
    from openexecutive.memory import facts

    seen: set[int] = set()
    fact_id: int | None = decision_id
    while fact_id is not None and fact_id not in seen:
        seen.add(fact_id)
        fact = facts.get_fact(fact_id, db_path=db_path)
        if fact is None or not fact.decision or not facts.readable(fact, reader):
            return None
        if fact.status == "active":
            return _as_decision(fact)
        fact_id = fact.superseded_by if fact.status == "superseded" else None
    return None


def update_decision(
    decision_id: int,
    *,
    domain: str | None = None,
    summary: str | None = None,
    rationale: str | None = None,
    outcome: str | None = None,
    tags: str | None = None,
    db_path: Path | None = None,
    reader: int | None = None,
    own_only: bool = False,
) -> bool:
    """Change a decision: ``outcome`` in place; a new ``summary`` or a
    ``rationale`` (added after the summary, which already holds any earlier
    reason) as an edit that replaces the fact, keeping it a decision with its
    department and outcome. ``domain`` and ``tags`` are no longer kept. False
    when it is no active decision, or, with ``own_only``, when it is not
    ``reader``'s own private one as read here (it may have been shared since
    the caller checked)."""
    from openexecutive.memory import facts

    current = get_decision(decision_id, db_path, reader=reader)
    if current is None:
        return False
    if own_only:
        mine = facts.get_fact(decision_id, db_path=db_path)
        if mine is None or reader is None or mine.private_to_person_id != reader:
            return False
    base = summary if summary is not None and " ".join(summary.split()) else current.summary
    statement = " ".join(f"{base} {rationale or ''}".split())
    if statement != " ".join(current.summary.split()):
        old = facts.get_fact(decision_id, db_path=db_path)
        # A private decision stays its person's own row: who recorded it is
        # carried over, so sharing it later follows their approval rule.
        own = old is not None and old.private_to_person_id is not None
        if own_only and not own:
            return False
        new, _ = facts.record_fact(
            subject=old.subject if old is not None else statement[: facts.SUBJECT_MAX],
            statement=statement, source_quote="", kind="correction",
            previous_statement=current.summary, replaces_fact_id=decision_id,
            session_id=current.session_id or None, db_path=db_path,
            recorded_by_person_id=old.recorded_by_person_id if own and old is not None else None,
            recorded_by_role=old.recorded_by_role if own and old is not None else "principal",
            recorded_by_name=old.recorded_by_name if own and old is not None else "",
        )
        decision_id = new.id
    if outcome is not None:
        return facts.set_decision_outcome(decision_id, outcome, db_path=db_path) is not None
    return True


def update_initiative(
    initiative_id: int,
    *,
    title: str | None = None,
    status: str | None = None,
    summary: str | None = None,
    db_path: Path | None = None,
    updated_by_person_id: int | None = None,
) -> bool:
    resolved = _resolve_db_path(db_path)
    fields: list[tuple[str, str]] = []
    if title is not None:
        fields.append(("title", title))
    if status is not None:
        fields.append(("status", status))
    if summary is not None:
        fields.append(("summary", summary))
    if not fields:
        # Whoever it belongs to: the caller already checked it is theirs to change.
        with _get_conn(resolved) as conn:
            return conn.execute(
                "SELECT 1 FROM initiatives WHERE id = ?", (initiative_id,)
            ).fetchone() is not None
    fields.append(("updated_at", datetime.now(UTC).isoformat()))
    set_clause = ", ".join(f"{name} = ?" for name, _ in fields)
    values = [value for _, value in fields] + [initiative_id]
    with _get_conn(resolved) as conn:
        cursor = conn.execute(
            f"UPDATE initiatives SET {set_clause} WHERE id = ?", values
        )
        updated = cursor.rowcount > 0
    if updated:
        _resolve_initiative_outreach(initiative_id, updated_by_person_id, resolved)
    return updated


def _principal_person_id() -> int | None:
    """The principal's roster id, or None when there is none. Never raises."""
    try:
        from openexecutive.people.store import find_principal_person

        principal = find_principal_person()
    except Exception:
        logger.debug("principal lookup failed", exc_info=True)
        return None
    return principal.id if principal is not None else None


def _resolve_initiative_outreach(
    initiative_id: int, updated_by_person_id: int | None, db_path: Path | None
) -> None:
    """The person a check-in nudge went to updated the initiative, so it landed.

    Credit goes only to the updater's own pending check-ins. An update from
    someone else (the principal editing the card, an unauthenticated API call)
    says nothing about whether the department head answered."""
    if updated_by_person_id is None:
        return
    from openexecutive.attunement.outcomes import OUTCOME_ACTED, resolve_by_ref

    resolve_by_ref(
        f"nudge:initiative:{initiative_id}", OUTCOME_ACTED,
        person_ids={updated_by_person_id}, db_path=db_path,
    )


def update_advice(
    advice_id: int,
    *,
    domain: str | None = None,
    query_summary: str | None = None,
    advice_summary: str | None = None,
    db_path: Path | None = None,
) -> bool:
    resolved = _resolve_db_path(db_path)
    fields: list[tuple[str, str]] = []
    if domain is not None:
        fields.append(("domain", domain))
    if query_summary is not None:
        fields.append(("query_summary", query_summary))
    if advice_summary is not None:
        fields.append(("advice_summary", advice_summary))
    if not fields:
        return get_advice(advice_id, resolved) is not None
    set_clause = ", ".join(f"{name} = ?" for name, _ in fields)
    values = [value for _, value in fields] + [advice_id]
    with _get_conn(resolved) as conn:
        cursor = conn.execute(
            f"UPDATE advice_given SET {set_clause} WHERE id = ?", values
        )
        return cursor.rowcount > 0


def delete_decision(
    decision_id: int, db_path: Path | None = None, *, reader: int | None = None
) -> bool:
    """Retire a decision fact so it stops rendering anywhere."""
    from openexecutive.memory import facts

    current = current_decision(decision_id, db_path, reader=reader)
    if current is None or current.id is None:
        return False
    return facts.retire_fact(current.id, reason="removed from memory", db_path=db_path) is not None


def delete_initiative(initiative_id: int, db_path: Path | None = None) -> bool:
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return False
    with _get_conn(resolved) as conn:
        cursor = conn.execute("DELETE FROM initiatives WHERE id = ?", (initiative_id,))
        return cursor.rowcount > 0


def delete_advice(advice_id: int, db_path: Path | None = None) -> bool:
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return False
    with _get_conn(resolved) as conn:
        cursor = conn.execute("DELETE FROM advice_given WHERE id = ?", (advice_id,))
        return cursor.rowcount > 0


# "__internal__" is reserved for system-generated actions (department
# cadences, workflow steps) that bypass outbound message dispatch.
_VALID_SCHEDULED_CHANNELS = {
    "chat", "email", "telegram", "slack_dm", "discord_dm", "__internal__",
}
_MAX_INTENT_CHARS = 2000

# Channels that participate in outbound→inbound DM context linkage. The 1:1 DM
# channels plus email — email replies arrive in a fresh per-thread session, so
# without a linkage a reply to mail the Executive sent during some other session
# (e.g. web chat) loses the originating context, exactly like the DM channels.
# "__internal__" is excluded — it never reaches a human.
_VALID_OUTBOUND_CHANNELS = {"discord_dm", "telegram", "slack_dm", "email"}
# Outbound DM bodies can be long; keep enough to reconstruct intent while
# bounding storage + the prompt-injection surface re-injected into the reply
# turn.
_MAX_OUTBOUND_CONTEXT_CHARS = 2000


_VALID_INSERT_STATUSES = {"pending", "done"}


SCHEDULED_TITLE_MAX = 80


def short_title(text: str | None) -> str | None:
    """A scheduled row's title as stored: one line, at most
    ``SCHEDULED_TITLE_MAX`` characters, cut at a word. None when empty."""
    line = " ".join(str(text or "").split())
    if not line:
        return None
    if len(line) <= SCHEDULED_TITLE_MAX:
        return line
    cut = line[: SCHEDULED_TITLE_MAX - 1].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{cut or line[: SCHEDULED_TITLE_MAX - 1]}…"


def quoted_title(before: str, name: str, after: str = "") -> str | None:
    """A title that quotes a name ('Chase a reply on "…"'): the name is cut
    so the whole line fits ``SCHEDULED_TITLE_MAX`` with its quotes kept."""
    room = SCHEDULED_TITLE_MAX - len(before) - len(after) - 2
    line = " ".join(str(name or "").split())
    if len(line) > room:
        line = line[: room - 1].rsplit(" ", 1)[0].rstrip(" ,;:-") or line[: room - 1]
        line = f"{line}…"
    return short_title(f'{before}"{line}"{after}')


def insert_scheduled_action(
    *,
    run_at: str,
    channel: str,
    channel_ref: str,
    intent_text: str,
    originating_session_id: str | None = None,
    department: str = "",
    kind: str = "ad_hoc",
    assigned_to_person_id: int | None = None,
    awaiting_response_since: datetime | None = None,
    scope_key: str | None = None,
    required_scope: str | None = None,
    status: str = "pending",
    created_by_person_id: int | None = None,
    repeat: str | None = None,
    private_to_person_id: int | None = None,
    title: str | None = None,
    repeat_until: str | None = None,
    db_path: Path | None = None,
) -> int:
    if channel not in _VALID_SCHEDULED_CHANNELS:
        raise ValueError(f"Unknown channel {channel!r}")
    # Only `pending` (the normal queue path) and `done` (a completed action
    # being recorded for the activity feed, e.g. a direct send) are allowed
    # at insert time. `running`/`failed`/`cancelled` are transitions managed
    # by the scheduler runner, never an initial state.
    if status not in _VALID_INSERT_STATUSES:
        raise ValueError(f"insert status {status!r} not in {sorted(_VALID_INSERT_STATUSES)}")
    # Bound intent_text length — both a storage DoS guard and a prompt-injection
    # surface-area reduction (it is re-injected into the Executive synthetic
    # turn at fire time).
    if len(intent_text) > _MAX_INTENT_CHARS:
        intent_text = intent_text[:_MAX_INTENT_CHARS]
    now = datetime.now(UTC).isoformat()
    awaiting_str = awaiting_response_since.isoformat() if awaiting_response_since else None
    with _get_conn(_resolve_db_path(db_path)) as conn:
        cursor = conn.execute(
            "INSERT INTO scheduled_actions "
            "(created_at, run_at, channel, channel_ref, intent_text, originating_session_id, "
            "department, kind, assigned_to_person_id, awaiting_response_since, scope_key, "
            "required_scope, status, created_by_person_id, repeat, private_to_person_id, title, "
            "repeat_until) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                now, run_at, channel, channel_ref, intent_text, originating_session_id,
                department, kind, assigned_to_person_id, awaiting_str, scope_key,
                required_scope, status, created_by_person_id, repeat or None, private_to_person_id,
                short_title(title), (repeat_until or None) if repeat else None,
            ),
        )
        return int(cursor.lastrowid or 0)


def insert_outbound_context(
    *,
    channel: str,
    channel_ref: str,
    outbound_text: str,
    originating_session_id: str | None = None,
    recipient_person_id: int | None = None,
    outbound_message_id: str | None = None,
    max_chars: int = _MAX_OUTBOUND_CONTEXT_CHARS,
    db_path: Path | None = None,
) -> int:
    """Record an outbound DM so a later reply from this recipient can recover
    the originating conversation's context. Returns the new row id.

    ``outbound_text`` is bounded to ``max_chars`` (a DM's
    ``_MAX_OUTBOUND_CONTEXT_CHARS`` unless the caller sends something longer
    on purpose, like a brief). The row is created ``open``; the first matched
    reply consumes it.
    """
    if channel not in _VALID_OUTBOUND_CHANNELS:
        raise ValueError(
            f"Unknown outbound channel {channel!r} (expected one of "
            f"{sorted(_VALID_OUTBOUND_CHANNELS)})"
        )
    if len(outbound_text) > max_chars:
        outbound_text = outbound_text[:max_chars]
    now = datetime.now(UTC).isoformat()
    with _get_conn(_resolve_db_path(db_path)) as conn:
        cursor = conn.execute(
            "INSERT INTO outbound_context "
            "(created_at, channel, channel_ref, recipient_person_id, "
            "outbound_text, originating_session_id, outbound_message_id, status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'open')",
            (
                now, channel, channel_ref, recipient_person_id,
                outbound_text, originating_session_id, outbound_message_id,
            ),
        )
        return int(cursor.lastrowid or 0)


def find_open_outbound_context(
    *,
    channel: str,
    channel_ref: str,
    within: timedelta,
    db_path: Path | None = None,
) -> OutboundContext | None:
    """Return the most-recent ``open`` outbound linkage for this recipient
    within ``within`` of now, or None.

    Most-recent-wins: if oe sent several DMs to the same person, the latest
    open one is assumed to be what they're replying to. Older ones age out of
    the window. Returns None (not an error) when the DB file doesn't exist yet.
    """
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return None
    cutoff = (datetime.now(UTC) - within).isoformat()
    with _get_conn(resolved) as conn:
        row = conn.execute(
            "SELECT * FROM outbound_context "
            "WHERE channel = ? AND channel_ref = ? AND status = 'open' "
            "  AND created_at >= ? "
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            (channel, channel_ref, cutoff),
        ).fetchone()
    return OutboundContext(**dict(row)) if row else None


def mark_outbound_context_consumed(
    context_id: int, db_path: Path | None = None
) -> bool:
    """Flip an outbound linkage to ``consumed`` (one-shot).

    The ``AND status = 'open'`` guard makes this race-safe: two near-
    simultaneous replies can't both consume the same row — only the writer
    whose UPDATE affects a row (``rowcount > 0``) wins and should inject.
    """
    with _get_conn(_resolve_db_path(db_path)) as conn:
        cursor = conn.execute(
            "UPDATE outbound_context "
            "SET status = 'consumed', consumed_at = ? "
            "WHERE id = ? AND status = 'open'",
            (datetime.now(UTC).isoformat(), context_id),
        )
        consumed = cursor.rowcount > 0
    if consumed:
        # A matched reply is the clearest sign a proactive DM landed.
        from openexecutive.attunement.outcomes import OUTCOME_REPLIED, resolve_by_outbound_context

        resolve_by_outbound_context(context_id, OUTCOME_REPLIED, db_path=db_path)
    return consumed


def scope_key_in_use(scope_key: str, db_path: Path | None = None) -> bool:
    """Return True if a live scheduled action already exists for ``scope_key``.

    "Live" = any ``pending`` / ``running`` / ``done`` row (so a one-shot that has
    already fired still counts — re-enqueuing would duplicate it); ``cancelled``
    and ``failed`` rows are excluded so a fresh attempt can replace them. This is
    a single indexed lookup (``idx_scheduled_scope_key``) across ALL such rows —
    use it for idempotency instead of scanning ``list_scheduled_actions`` (which
    is capped at 100 and omits the ``running`` status).
    """
    if not scope_key:
        return False
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return False
    with _get_conn(resolved) as conn:
        row = conn.execute(
            "SELECT 1 FROM scheduled_actions "
            "WHERE scope_key = ? AND status IN ('pending', 'running', 'done') "
            "LIMIT 1",
            (scope_key,),
        ).fetchone()
    return row is not None


def count_nudges_for_scope(scope_key: str, db_path: Path | None = None) -> int:
    """Delivered (``done``) nudges ever emitted for ``scope_key``.

    Backs the per-scope cap in the nudge engine so the same stalled item is
    not chased forever; ``cancelled`` / ``failed`` rows never count.
    """
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return 0
    with _get_conn(resolved) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM scheduled_actions "
            "WHERE scope_key = ? AND status = 'done' AND kind = 'proactive_nudge'",
            (scope_key,),
        ).fetchone()
    return int(row["n"]) if row else 0


def recent_nudge_for_scope(
    scope_key: str,
    since: datetime,
    db_path: Path | None = None,
) -> bool:
    """Return True if a nudge for `scope_key` should be considered live.

    "Live" means either:
      - Any row in ``pending`` or ``running`` — undelivered, regardless
        of age. This catches the deferred-nudge case: a scan that
        scheduled a nudge with ``run_at`` far in the future has an open
        commitment for that scope and a follow-up scan must NOT emit
        a duplicate just because ``created_at`` is older than the
        cooldown.
      - A ``done`` row created on or after ``since`` — within the
        per-source cooldown.

    ``cancelled`` and ``failed`` rows are intentionally excluded so a
    cancelled or permanently failed nudge can be replaced by a fresh
    attempt.
    """
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return False
    with _get_conn(resolved) as conn:
        row = conn.execute(
            "SELECT 1 FROM scheduled_actions "
            "WHERE scope_key = ? AND ("
            "    status IN ('pending', 'running') "
            "    OR (status = 'done' AND created_at >= ?) "
            "  ) "
            "LIMIT 1",
            (scope_key, since.isoformat()),
        ).fetchone()
    return row is not None


def count_pending_for_channel_ref(
    channel: str, channel_ref: str, db_path: Path | None = None
) -> int:
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return 0
    with _get_conn(resolved) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM scheduled_actions "
            "WHERE channel = ? AND channel_ref = ? AND status = 'pending'",
            (channel, channel_ref),
        ).fetchone()
    return int(row["n"]) if row else 0


def count_pending_global(db_path: Path | None = None) -> int:
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return 0
    with _get_conn(resolved) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM scheduled_actions WHERE status = 'pending'"
        ).fetchone()
    return int(row["n"]) if row else 0


def count_activity_by_day(
    days: int, db_path: Path | None = None
) -> list[tuple[str, int]]:
    """Daily counts of self-initiated Executive activity for the Pulse heatmap.

    Same source set as `today._build_activity`: the union of recorded
    decisions, advice given, *fired* scheduled actions (status='done'),
    completed workflow runs, initiatives, resolved gated decisions, and raised
    alerts. Internal-channel rows and the `nudge_scan` heartbeat are excluded —
    they have no user-visible side effect, so they would inflate the
    "heartbeat" without representing anything the user did or saw.

    Buckets by calendar day (UTC) via `substr(...,1,10)`. Decisions/advice
    bucket by their `timestamp` (when they happened); fired actions bucket by
    `run_at` (when they fired), NOT `created_at` (when they were queued) — a
    cadence queued the night before should count on the day it actually fires,
    so the "Beats today" tile stays truthful. (This is the schema-light version
    of the fix `_build_activity` defers: there is no `done_at` column, but for a
    done action `run_at` is the closest persisted proxy for fire time.)
    Workflow runs bucket by `updated_at` (completion), initiatives by
    `created_at`, resolved decisions by `resolved_at`, alerts by `created_at`.
    Returns `[(YYYY-MM-DD, count), ...]` ascending, covering only the last
    `days` days (cutoff = today − (days−1), inclusive). Days with zero activity
    are simply absent — the caller fills the dense grid.

    The `workflow_runs` and `alerts` tables are created by other stores (not
    `initialize_db`), so each UNION arm is included only when its table exists
    — a DB initialised by `episodic` alone still counts the sources it owns
    without raising "no such table".
    """
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return []
    cutoff = (datetime.now(UTC).date() - timedelta(days=days - 1)).isoformat()
    from openexecutive.memory import facts

    facts.ensure_ready(resolved)
    # (table, SQL fragment) in display order. Fragment day-expression already
    # filtered to the window via `>= ?`; one cutoff param is bound per arm.
    arms = [
        # Decisions are standing facts (memory.facts): only the one in force
        # counts, so an edit (a new row) or a removal doesn't add one.
        ("facts",
         "SELECT substr(created_at, 1, 10) AS day FROM facts"
         " WHERE decision = 1 AND status = 'active' AND private_to_person_id IS NULL"
         " AND substr(created_at, 1, 10) >= ?"),
        ("advice_given",
         "SELECT substr(timestamp, 1, 10) AS day FROM advice_given"
         " WHERE substr(timestamp, 1, 10) >= ?"),
        ("scheduled_actions",
         "SELECT substr(run_at, 1, 10) AS day FROM scheduled_actions"
         " WHERE status = 'done' AND channel != '__internal__'"
         " AND kind != 'nudge_scan' AND kind != 'brief_delivery'"
         " AND substr(run_at, 1, 10) >= ?"),
        ("workflow_runs",
         "SELECT substr(updated_at, 1, 10) AS day FROM workflow_runs"
         " WHERE status = 'done' AND substr(updated_at, 1, 10) >= ?"),
        ("initiatives",
         "SELECT substr(created_at, 1, 10) AS day FROM initiatives"
         " WHERE substr(created_at, 1, 10) >= ? AND private_to_person_id IS NULL"),
        # Private rows are left out, as the feed leaves them out: a decision
        # or alert private to the principal (today._payload_is_private,
        # alerts.models.PRIVATE_ALERT_TAG) is not everyone's heartbeat.
        ("decision_instances",
         "SELECT substr(resolved_at, 1, 10) AS day FROM decision_instances"
         " WHERE resolved_at IS NOT NULL AND substr(resolved_at, 1, 10) >= ?"
         " AND (CASE WHEN json_valid(proposed_payload_json)"
         " THEN json_extract(proposed_payload_json, '$.private') END) IS NOT 1"),
        # source != 'decision_scheduling' mirrors `_build_activity`'s exclusion
        # (decision_ledger.DECISION_ALERT_SOURCE) so the heatmap matches the
        # feed: a resolved gated booking is counted once (decision_instances
        # arm), not twice (its companion alert would otherwise also count).
        ("alerts",
         "SELECT substr(created_at, 1, 10) AS day FROM alerts"
         " WHERE source != 'decision_scheduling'"
         " AND lower(coalesce(topic_tags, '')) NOT LIKE '%\"private:principal\"%'"
         " AND substr(created_at, 1, 10) >= ?"),
    ]
    with _get_conn(resolved) as conn:
        present = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        included = [frag for table, frag in arms if table in present]
        if not included:
            return []
        # Safe to interpolate: every fragment is a static literal from `arms`
        # above (no user input); only the cutoff is parameterised, one per arm.
        union = " UNION ALL ".join(included)
        rows = conn.execute(
            f"SELECT day, COUNT(*) AS n FROM ({union}) GROUP BY day ORDER BY day",
            [cutoff] * len(included),
        ).fetchall()
    return [(str(row["day"]), int(row["n"])) for row in rows]


def recent_sends_for_channel_ref(
    channel: str, channel_ref: str, since_iso: str, db_path: Path | None = None
) -> list[tuple[str, str]]:
    """Return ``(created_at, intent_text)`` for completed sends to a recipient.

    Reads the ``status='done'`` rows that ``_record_send_to_activity`` writes for
    every direct send (and that the scheduler marks for delivered followups), so
    it doubles as an outbound-delivery log for the anti-spam guard
    (``orchestrator.outbound_guard``). Newest first. Only rows with
    ``created_at >= since_iso`` (an ISO-8601 string) are returned, so the caller
    bounds the scan to its rate/dedup window. Returns ``[]`` when the DB does not
    yet exist.
    """
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return []
    with _get_conn(resolved) as conn:
        rows = conn.execute(
            "SELECT created_at, intent_text FROM scheduled_actions "
            "WHERE channel = ? AND channel_ref = ? AND status = 'done' "
            "AND created_at >= ? ORDER BY created_at DESC",
            (channel, channel_ref, since_iso),
        ).fetchall()
    return [(str(r["created_at"]), str(r["intent_text"])) for r in rows]


def requeue_orphaned_running(db_path: Path | None = None) -> int:
    """Flip any 'running' rows back to 'pending'.

    Call on scheduler startup. Rows are claimed via UPDATE…RETURNING into the
    'running' state and only flipped to 'done' or 'failed' after dispatch
    completes. A crash mid-dispatch would otherwise leave them stuck forever.
    """
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return 0
    with _get_conn(resolved) as conn:
        cursor = conn.execute(
            "UPDATE scheduled_actions SET status = 'pending' WHERE status = 'running'"
        )
        return int(cursor.rowcount)


# How late a restored job may still run. A copy back after a short time
# away (the overnight client rotation puts the active client back within the
# hour, its queue paused meanwhile) keeps its jobs and they run a little
# late; one that sat for longer would fire them long past their point (a
# days-old follow-up, a morning brief in the afternoon).
RESTORED_LATE_GRACE = timedelta(hours=6)


def settle_restored_queue(
    db_path: Path | None = None, *, in_flight: Collection[tuple[int, str, str]] = ()
) -> int:
    """Settle the job queue of a database copy that was just made live.

    A row that was 'running' when the copy was saved ran in this process
    against the database it replaced, so running it again would do the work
    twice (a rotation, a send). One whose handler is still going
    (``in_flight``, matched on id, kind and run_at, since another company's
    copy can hold the same id) stays 'running': the handler finishes it and
    chains its next run, and a seed would otherwise chain a second. A 'pending' row more than
    ``RESTORED_LATE_GRACE`` past its time would fire long late, all of them
    on the next tick. Both are marked 'cancelled' with the reason; a row
    still to come, or only a little late, is left to run. The caller seeds
    the recurring jobs again. Returns the count closed.
    """
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return 0
    cutoff = (datetime.now(UTC) - RESTORED_LATE_GRACE).isoformat()
    live = set(in_flight)
    with _get_conn(resolved) as conn:
        stale = [
            int(row[0]) for row in conn.execute(
                "SELECT id, kind, run_at FROM scheduled_actions WHERE status = 'running'"
            ).fetchall()
            if (int(row[0]), str(row[1]), str(row[2])) not in live
        ]
        running = conn.execute(
            "UPDATE scheduled_actions SET status = 'cancelled', "
            "last_error = 'was running when this copy was saved' "
            "WHERE id IN (SELECT value FROM json_each(?))",
            (json.dumps(stale),),
        ).rowcount
        late = [
            int(row[0]) for row in conn.execute(
                "SELECT id FROM scheduled_actions WHERE status = 'pending' AND run_at <= ?", (cutoff,),
            ).fetchall()
        ]
        overdue = conn.execute(
            "UPDATE scheduled_actions SET status = 'cancelled', "
            "last_error = 'its time passed long before this copy came back' "
            "WHERE id IN (SELECT value FROM json_each(?))",
            (json.dumps(late),),
        ).rowcount
        # Only these occurrences are dropped: a repeating one comes back at
        # its next time from now.
        for action_id in [*stale, *late]:
            _queue_next(conn, action_id)
        return int(running) + int(overdue)


def claim_due_actions(
    now: datetime, db_path: Path | None = None, limit: int = 20
) -> list[ScheduledAction]:
    """Claim pending actions whose run_at has passed.

    Uses UPDATE … RETURNING to flip claimed rows to 'running' in the same
    statement so the same row cannot be re-claimed by a subsequent tick.
    Within one process this is race-free. For multi-process safety SQLite
    serialises writers, so concurrent claimers will see SQLITE_BUSY rather
    than double-claiming — but assume single-worker for now.
    """
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return []
    with _get_conn(resolved) as conn:
        rows = conn.execute(
            "UPDATE scheduled_actions "
            "SET status = 'running', attempts = attempts + 1 "
            "WHERE id IN ("
            "  SELECT id FROM scheduled_actions "
            "  WHERE status = 'pending' AND run_at <= ? "
            "  ORDER BY run_at LIMIT ?"
            ") "
            "RETURNING *",
            (now.isoformat(), limit),
        ).fetchall()
    return [ScheduledAction(**dict(row)) for row in rows]


# ``read_since_turn_in`` for words counted from an ask already answered
# (``mark_read_since``): names no conversation, so no turn is left out.
ANSWERED_ASK = "answered"


def mark_read_since(action_id: int, read_since: datetime, db_path: Path | None = None) -> bool:
    """Count the setter's words for ``action_id`` from ``read_since`` on
    (``ScheduledAction.read_since``), for whether it goes and for the run
    that writes it, leaving everything else as it is, so an ask already
    answered (a move it couldn't make) is not read again on a retry of the
    same occurrence."""
    with _get_conn(_resolve_db_path(db_path)) as conn:
        cursor = conn.execute(
            "UPDATE scheduled_actions SET read_since = ?, read_since_turn_in = ? WHERE id = ?",
            (read_since.isoformat(), ANSWERED_ASK, action_id),
        )
        return cursor.rowcount > 0


def reschedule_action(
    action_id: int, new_run_at: datetime, db_path: Path | None = None, *, read_since: datetime | None = None,
) -> bool:
    """Set a new run_at and return the action to 'pending'.

    Called by the authority gate when an approver is outside their
    availability window — the action is deferred to ``new_run_at``
    rather than discarded or sent immediately.

    We undo the `attempts` increment that `claim_due_actions` applied when it
    claimed this row. Without the decrement, repeated deferrals would exhaust
    `max_attempts` before the action ever dispatched, causing permanent failure
    on the first real dispatch attempt.  `MAX(0, attempts-1)` is safe even if
    `attempts` is somehow already 0.

    ``read_since``: a follow-up moved as its setter asked counts their words
    from then on (``ScheduledAction.read_since``).
    """
    stamp = read_since.isoformat() if read_since else None
    with _get_conn(_resolve_db_path(db_path)) as conn:
        cursor = conn.execute(
            "UPDATE scheduled_actions "
            "SET status = 'pending', run_at = ?, attempts = MAX(0, attempts - 1), "
            # A deferral (no read_since) keeps a chat move's turn marker.
            "read_since = COALESCE(?, read_since), "
            "read_since_turn_in = CASE WHEN ? IS NULL THEN read_since_turn_in ELSE NULL END "
            "WHERE id = ? AND status = 'running'",
            (new_run_at.isoformat(), stamp, stamp, action_id),
        )
        return cursor.rowcount > 0


def mark_action_done(action_id: int, db_path: Path | None = None) -> bool:
    with _get_conn(_resolve_db_path(db_path)) as conn:
        cursor = conn.execute(
            "UPDATE scheduled_actions SET status = 'done', last_error = '' "
            "WHERE id = ? AND status IN ('pending', 'running')",
            (action_id,),
        )
        done = cursor.rowcount > 0
        # Only the first finish of an open row queues a repeat's next one.
        if done:
            _queue_next(conn, action_id)
        return done


def mark_action_failed(action_id: int, error: str, db_path: Path | None = None) -> bool:
    """Fail an action terminally, with no retry. A repeating one queues its
    next occurrence, as when it gives up after its retries."""
    with _get_conn(_resolve_db_path(db_path)) as conn:
        cursor = conn.execute(
            "UPDATE scheduled_actions SET status = 'failed', last_error = ? "
            "WHERE id = ? AND status IN ('pending', 'running')",
            (error[:500], action_id),
        )
        done = cursor.rowcount > 0
        if done:
            _queue_next(conn, action_id)
        return done


def _parse_until(raw: object) -> datetime | None:
    """A row's ``repeat_until`` as an aware UTC time; None when unset or
    unreadable (it then repeats until cancelled, as before the column)."""
    if not raw:
        return None
    try:
        at = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    return at if at.tzinfo is not None else at.replace(tzinfo=UTC)


def _queue_next(conn: sqlite3.Connection, action_id: int) -> int | None:
    """When a repeating follow-up's occurrence finishes (it went, or gave
    up), queue the next one: the same row, at its cadence's next time after
    now. The one place a repeat goes on, whichever path finished it; a
    cancelled one stops. Returns the new row's id."""
    row = conn.execute("SELECT * FROM scheduled_actions WHERE id = ?", (action_id,)).fetchone()
    spec = (row["repeat"] or "").strip() if row is not None else ""
    if not spec:
        return None
    from openexecutive.departments.cadence import _parse_cadence_spec
    from openexecutive.memory import workspace_settings

    now = datetime.now(UTC).isoformat()
    run_at = _parse_cadence_spec(spec, datetime.now(UTC), workspace_settings.get_user_timezone())
    if run_at is None:
        logger.warning("episodic: repeating follow-up %s has a cadence that can't be read: %r", action_id, spec)
        return None
    # It ends when they said it would ("for the rest of today"): no
    # occurrence after that.
    until = _parse_until(row["repeat_until"])
    if until is not None and run_at > until:
        return None
    cursor = conn.execute(
        "INSERT INTO scheduled_actions "
        "(created_at, run_at, channel, channel_ref, intent_text, originating_session_id, "
        "department, kind, assigned_to_person_id, scope_key, required_scope, status, "
        "created_by_person_id, repeat, title, read_since, repeat_until) "
        "SELECT ?, ?, channel, channel_ref, intent_text, originating_session_id, department, kind, "
        "assigned_to_person_id, scope_key, required_scope, 'pending', created_by_person_id, "
        "repeat, title, ?, repeat_until FROM scheduled_actions WHERE id = ?",
        (now, run_at.isoformat(), now, action_id),
    )
    return int(cursor.lastrowid or 0) or None


def mark_action_cancelled(
    action_id: int, reason: str, db_path: Path | None = None, *, ends_repeat: bool = False,
) -> bool:
    """Retire a claimed action without running it, recording why in
    ``last_error`` (e.g. a department check-in in a solo workspace). Unlike
    ``cancel_scheduled_action`` this also moves a ``running`` row — for the
    runner, which holds the claim. Only this occurrence stands down (already
    handled, the creator's month used up, …): a repeating one queues its
    next. ``ends_repeat`` stops the series too, for a stop nobody would want
    repeated (the creator left the team); a person's own cancel is
    ``cancel_scheduled_action``."""
    with _get_conn(_resolve_db_path(db_path)) as conn:
        cursor = conn.execute(
            "UPDATE scheduled_actions SET status = 'cancelled', last_error = ? "
            "WHERE id = ? AND status IN ('pending', 'running')",
            (reason[:500], action_id),
        )
        done = cursor.rowcount > 0
        if done and not ends_repeat:
            _queue_next(conn, action_id)
        return done


def mark_action_failed_or_retry(
    action_id: int,
    error: str,
    *,
    max_attempts: int = 3,
    db_path: Path | None = None,
) -> str:
    """Either reschedule with backoff (pending) or give up (failed). Returns new status."""
    with _get_conn(_resolve_db_path(db_path)) as conn:
        row = conn.execute(
            "SELECT attempts FROM scheduled_actions WHERE id = ?", (action_id,)
        ).fetchone()
        if row is None:
            return "missing"
        attempts = int(row["attempts"])
        if attempts >= max_attempts:
            conn.execute(
                "UPDATE scheduled_actions SET status = 'failed', last_error = ? WHERE id = ?",
                (error[:500], action_id),
            )
            _queue_next(conn, action_id)
            return "failed"
        # Backoff: 30s, 5m, 30m for attempts 1, 2, 3.
        backoff_seconds = {1: 30, 2: 300, 3: 1800}.get(attempts, 1800)
        new_run_at = (datetime.now(UTC) + timedelta(seconds=backoff_seconds)).isoformat()
        conn.execute(
            "UPDATE scheduled_actions "
            "SET status = 'pending', run_at = ?, last_error = ? WHERE id = ?",
            (new_run_at, error[:500], action_id),
        )
        return "pending"


def cancel_scheduled_action(action_id: int, db_path: Path | None = None) -> str:
    """Soft-cancel a pending action. Returns the resulting status or 'not_cancellable'.
    A repeating one that is running right now finishes this time and comes
    back no more: its repeat is cleared and the answer is 'cancelled'."""
    with _get_conn(_resolve_db_path(db_path)) as conn:
        row = conn.execute(
            "SELECT status FROM scheduled_actions WHERE id = ?", (action_id,)
        ).fetchone()
        if row is None:
            return "not_found"
        # Guard the write: the scheduler's claim can flip the row to
        # 'running' at any moment, and a cancel must never overwrite a
        # claimed row (the dispatch would go ahead regardless).
        cursor = conn.execute(
            "UPDATE scheduled_actions SET status = 'cancelled' "
            "WHERE id = ? AND status = 'pending'",
            (action_id,),
        )
        if cursor.rowcount:
            return "cancelled"
        # Claimed (before or after the read above): a repeat ends after this
        # occurrence.
        ended = conn.execute(
            "UPDATE scheduled_actions SET repeat = NULL "
            "WHERE id = ? AND status = 'running' AND repeat IS NOT NULL AND repeat != ''",
            (action_id,),
        )
        return "cancelled" if ended.rowcount else "not_cancellable"


# Intent-text shapes of the ad-hoc reminders the removed talent /
# staff-onboarding workflows scheduled on the principal's real DM channel.
# Nothing creates these any more, but rows pending from before the removal
# would keep firing (for weeks, in the outreach case) about candidates whose
# records are unreachable. They were `kind="ad_hoc"` with `department=''` on
# a live channel, so the scheduler's `__internal__` drain never sees them.
# Each pattern is the full generated template up to its first free-text
# field — deliberately NOT a bare prefix like "Outreach reminder %", which
# would also catch a reminder the Executive phrased that way for the
# principal's own work. (`talent.reminders`, `workflows.candidate_outreach`,
# `interview_coordination`, `reference_check`, `new_hire_onboarding`,
# `talent.offers` at the pre-removal commit.)
_ORPHANED_TALENT_REMINDER_PATTERNS: tuple[str, ...] = (
    "Outreach reminder %/% (%) for the % search (%). Send the principal %",
    "Interview coordination for % on the % search (%). Send the principal %",
    "Reference checks (%) for % on the % search (%). Send the principal %",
    "Onboarding check-in (day %) for %, % at %. DM the principal %",
    "Offer expiry reminder: the offer to % for the % role (offer %) %. DM the principal %",
)
_TALENT_REMINDER_SWEEP = "2026-09-cancel-talent-reminders"


def cancel_orphaned_talent_reminders(db_path: Path | None = None) -> int:
    """One-shot sweep: cancel reminders left by the removed talent and
    staff-onboarding features. Returns the number of rows cancelled.

    Bounded by ``app_migrations``: the marker row is claimed FIRST with
    ``INSERT OR IGNORE`` inside the same transaction as the sweep, so of two
    processes booting against one DB exactly one does the work and the other
    is a clean no-op (no ``IntegrityError``). Every later call is a no-op even
    if a matching row appears afterwards. ``running`` rows are included: the
    scheduler's ``requeue_orphaned_running`` runs AFTER this sweep at boot and
    would otherwise resurrect a crash-orphaned row as ``pending``. Delete this
    function (and its callers) in the release after next, once every install
    has booted on it once.
    """
    with _get_conn(_resolve_db_path(db_path)) as conn:
        claimed = conn.execute(
            "INSERT OR IGNORE INTO app_migrations (name, applied_at) VALUES (?, ?)",
            (_TALENT_REMINDER_SWEEP, datetime.now(UTC).isoformat()),
        )
        if claimed.rowcount == 0:
            return 0
        shape = " OR ".join(
            "intent_text LIKE ?" for _ in _ORPHANED_TALENT_REMINDER_PATTERNS
        )
        cur = conn.execute(
            "UPDATE scheduled_actions "
            "SET status = 'cancelled', "
            "    awaiting_response_since = NULL, "
            "    last_error = 'cancelled: talent/staff-onboarding feature removed' "
            "WHERE status IN ('pending', 'running') "
            "  AND kind = 'ad_hoc' AND department = '' "
            f"  AND ({shape})",
            _ORPHANED_TALENT_REMINDER_PATTERNS,
        )
        # Delivered talent reminders still marked as awaiting a reply would
        # keep feeding the nudge engine ("chase the open commitment …") about
        # a dead candidate. Clear the flag; leave the rows as history.
        conn.execute(
            "UPDATE scheduled_actions SET awaiting_response_since = NULL "
            "WHERE awaiting_response_since IS NOT NULL AND status = 'done' "
            "  AND kind = 'ad_hoc' AND department = '' "
            f"  AND ({shape})",
            _ORPHANED_TALENT_REMINDER_PATTERNS,
        )
        return int(cur.rowcount)


def get_scheduled_action(
    action_id: int, db_path: Path | None = None
) -> ScheduledAction | None:
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return None
    with _get_conn(resolved) as conn:
        row = conn.execute(
            "SELECT * FROM scheduled_actions WHERE id = ?", (action_id,)
        ).fetchone()
    return ScheduledAction(**dict(row)) if row else None


# The kind of the done row a send writes when it delivers one of the
# Executive's own briefs or digests to its reader (``orchestrator.schedule_tools.
# recorded_as``). It still counts for the outbound guard, but it is not work
# done for anyone: the activity feed and the heatmap leave it out, so a brief
# never reads its own last message back as news.
BRIEF_DELIVERY_KIND = "brief_delivery"


def list_scheduled_actions(
    *,
    status: str | None = None,
    limit: int = 100,
    order: str = "asc",
    exclude_internal: bool = False,
    kinds: Collection[str] | None = None,
    db_path: Path | None = None,
) -> list[ScheduledAction]:
    """List scheduled actions, optionally filtered by status (and ``kinds``,
    in the query, so ``limit`` counts only what matches).

    ``exclude_internal`` drops ``__internal__``-channel rows in SQL, so a
    caller that only wants real sends (the activity feed) is not starved by
    internal rows — open loops, heartbeats — filling its ``limit``. It drops
    brief deliveries (``BRIEF_DELIVERY_KIND``) too.

    `order` sorts by `run_at`: "asc" (default) puts the soonest-due pending
    rows first — the right default for the upcoming queue; "desc" puts the
    most-recent rows first, which is what a *terminal*-status view (done /
    failed / cancelled) wants so recent history isn't pushed past `limit` by
    old rows. The direction is mapped to a SQL literal from a fixed set — the
    raw `order` string never reaches the query.
    """
    direction = "DESC" if order == "desc" else "ASC"
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return []
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if exclude_internal:
        clauses.append("channel != '__internal__'")
        clauses.append("kind != ?")
        params.append(BRIEF_DELIVERY_KIND)
    if kinds is not None:
        wanted = sorted(kinds)
        if not wanted:
            return []
        clauses.append(f"kind IN ({','.join('?' * len(wanted))})")
        params += wanted
    where = f"WHERE {' AND '.join(clauses)} " if clauses else ""
    with _get_conn(resolved) as conn:
        rows = conn.execute(
            f"SELECT * FROM scheduled_actions {where}ORDER BY run_at {direction} LIMIT ?",
            (*params, limit),
        ).fetchall()
    return [ScheduledAction(**dict(row)) for row in rows]


# Scheduled-action kinds/channels that are internal plumbing, not user-facing
# commitments — excluded from the briefing's "In flight" list (and mirrored by
# the activity feed's own filter in api/routes/today.py:_build_activity).
_INTERNAL_ACTION_CHANNEL = "__internal__"
_INTERNAL_ACTION_KINDS = frozenset({"nudge_scan", "alert_review_scan"})


def list_pending_scheduled_actions(
    *,
    limit: int = 50,
    db_path: Path | None = None,
    kinds: Collection[str] | None = None,
    created_by_person_id: int | None = None,
) -> list[ScheduledAction]:
    """User-facing pending scheduled actions, soonest first.

    These are the Executive's in-flight commitments — follow-ups it will run,
    nudges it will send — that the briefing surfaces so the principal can see
    "what's about to happen" without digging into the Scheduled Actions page.
    Excludes internal plumbing (the ``__internal__`` channel used by cadences /
    research scans / brief generators, and the ``nudge_scan`` heartbeat), the
    same set the activity feed hides. ``kinds`` and ``created_by_person_id``
    narrow it in the query, so ``limit`` counts only what matches.
    """
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return []
    placeholders = ",".join("?" * len(_INTERNAL_ACTION_KINDS))
    where = ""
    params: list[Any] = [_INTERNAL_ACTION_CHANNEL, *_INTERNAL_ACTION_KINDS]
    if kinds is not None:
        wanted = sorted(kinds)
        if not wanted:
            return []
        where += f"  AND kind IN ({','.join('?' * len(wanted))}) "
        params += wanted
    if created_by_person_id is not None:
        where += "  AND created_by_person_id = ? "
        params.append(created_by_person_id)
    with _get_conn(resolved) as conn:
        rows = conn.execute(
            "SELECT * FROM scheduled_actions "
            "WHERE status = 'pending' "
            "  AND channel != ? "
            f"  AND kind NOT IN ({placeholders}) "
            f"{where}"
            "ORDER BY run_at LIMIT ?",
            (*params, limit),
        ).fetchall()
    return [ScheduledAction(**dict(row)) for row in rows]


def list_awaiting_replies_by_person(
    *,
    db_path: Path | None = None,
) -> dict[int, tuple[int, str | None]]:
    """Per-person count of open commitments where we're awaiting their reply.

    An "open commitment" is a scheduled_action with a non-null
    ``awaiting_response_since`` that hasn't been answered — the same set the
    proactive-nudge engine chases (see scheduler/nudge_engine.py): rows in
    ``pending``/``done`` excluding the nudge follow-ups themselves. Returns
    ``{person_id: (count, oldest_awaiting_response_since_iso)}``. The oldest
    timestamp is a lexicographic MIN, which is correct because every value is
    a UTC ``isoformat()`` string written by insert_scheduled_action.
    """
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return {}
    with _get_conn(resolved) as conn:
        rows = conn.execute(
            "SELECT assigned_to_person_id AS pid, COUNT(*) AS cnt, "
            "MIN(awaiting_response_since) AS oldest "
            "FROM scheduled_actions "
            "WHERE awaiting_response_since IS NOT NULL "
            "  AND assigned_to_person_id IS NOT NULL "
            "  AND status IN ('pending', 'done') "
            "  AND kind != 'proactive_nudge' "
            # An open loop's awaiting_response_since is its DUE time: until
            # then nobody is waiting on the owner (the nudge engine uses the
            # same cut-off).
            "  AND NOT (kind = 'open_loop' AND awaiting_response_since > ?) "
            # A task from someone's own chat is theirs and its assignee's
            # (attunement.open_loops.visible_to). These counts are the same for
            # everyone who opens Today, so only the team's tasks count, the
            # principal's own private ones included.
            "  AND NOT (kind = 'open_loop' AND private_to_person_id IS NOT NULL) "
            "GROUP BY assigned_to_person_id",
            (datetime.now(UTC).isoformat(),),
        ).fetchall()
    return {int(r["pid"]): (int(r["cnt"]), r["oldest"]) for r in rows}


def last_contact_at_by_person(
    *,
    db_path: Path | None = None,
) -> dict[int, str]:
    """Per-person timestamp of the most recent outbound we actually sent.

    Keyed off ``status='done'`` scheduled_actions assigned to the person, so a
    still-pending action does not count as contact. Uses ``created_at`` (queue
    time) — there is no ``done_at`` column; for ad-hoc follow-ups the two are
    minutes apart, the same approximation the activity feed makes. Returns
    ``{person_id: last_created_at_iso}``.
    """
    resolved = _resolve_db_path(db_path)
    if not resolved.exists():
        return {}
    with _get_conn(resolved) as conn:
        rows = conn.execute(
            "SELECT assigned_to_person_id AS pid, MAX(created_at) AS last "
            "FROM scheduled_actions "
            "WHERE assigned_to_person_id IS NOT NULL "
            "  AND status = 'done' "
            # An open loop is a record of what someone owes, not a message
            # we sent them — counting it would report contact that never
            # happened.
            "  AND kind != 'open_loop' "
            "GROUP BY assigned_to_person_id"
        ).fetchall()
    return {int(r["pid"]): r["last"] for r in rows}


# Session-id prefixes the inbound channels mint (``email:<thread>``,
# ``slack:dm:<user>``, …), and how a decision recorded on one is sourced in the
# prompt. A web or CLI session id is a bare uuid and gets no tag.
_DECISION_SOURCES = {
    "email": "email",
    "slack": "Slack",
    "discord": "Discord",
    "telegram": "Telegram",
    "google_chat": "Google Chat",
}


def _decision_source(session_id: str) -> str:
    """Where a decision was recorded, from its session id — "" for the web
    app, the CLI or a row with none. Rendered next to the decision so a row
    extracted from mail before the untrusted-content policy (when any sender's
    body could be stored) reads as mail, not as the principal's own word."""
    prefix, sep, _rest = (session_id or "").partition(":")
    return _DECISION_SOURCES.get(prefix, "") if sep else ""


# Fold iOS / macOS smart-quote auto-substitution to ASCII so the LLM (which
# emits straight quotes by default) can still match a user message that
# came from an Apple device. Without this, a perfectly legitimate
# "We're going with X" commitment is silently dropped on every iPhone.
_SMART_PUNCT_FOLDS = str.maketrans({
    "‘": "'",  # ‘
    "’": "'",  # ’
    "“": '"',  # “
    "”": '"',  # ”
})


def _normalize_for_quote_match(s: str) -> str:
    """Case-fold + collapse horizontal whitespace + fold smart punctuation
    + treat newlines as soft sentence terminators.

    Newlines get rewritten to `. ` BEFORE whitespace collapse so the
    forward-scan validator sees a real terminator there. A user who hits
    Return between a commitment and a follow-up question — a very common
    chat shape — should get the commitment stored, not rejected because
    the scanner walked across the newline straight to the `?`.

    English-only — `?`, `.`, `!` are the recognized terminators. CJK
    fullwidth equivalents (`。`, `？`, `！`) are not handled; the codebase
    has no multilingual extraction path.
    """
    s = s.translate(_SMART_PUNCT_FOLDS).lower()
    s = s.replace("\n", ". ")
    return " ".join(s.split())


def _is_valid_user_commitment(quote: str, user_message: str) -> bool:
    """Validate that an extracted commitment quote is real, declarative, and
    actually present in the user's text.

    Rules, all must hold:
      1. The quote is non-empty after stripping.
      2. The quote contains NO '?' anywhere — a quote that includes a
         question mark isn't a clean declarative commitment.
      3. SOME occurrence of the quote (normalized) appears in the user
         message (normalized) followed by an accepting terminator. Walk
         every occurrence in order. For each, scan forward: '.' or '!'
         (or end of message) accepts and the whole quote is valid; '?'
         rejects this occurrence and we try the next one. Iterating all
         occurrences handles user self-correction in the same turn —
         "Should we kill X? Yes, kill X." — where the FIRST occurrence
         sits inside a question but the SECOND is a real commitment.

    Normalization (`_normalize_for_quote_match`): lowercase, smart
    punctuation folded to ASCII, newlines rewritten to '. ', remaining
    whitespace collapsed.
    """
    if not quote:
        return False
    stripped = quote.strip()
    if not stripped:
        return False
    if "?" in stripped:
        return False

    nq = _normalize_for_quote_match(stripped)
    nm = _normalize_for_quote_match(user_message)
    if not nq:
        return False

    search_from = 0
    while True:
        pos = nm.find(nq, search_from)
        if pos == -1:
            # No remaining occurrence had an accepting terminator.
            return False
        for ch in nm[pos + len(nq):]:
            if ch in ".!":
                return True
            if ch == "?":
                # This occurrence is inside a question — try the next one.
                break
        else:
            # Ran off the end of the message without seeing '?' — accept.
            return True
        search_from = pos + 1
