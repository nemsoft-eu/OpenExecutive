"""Topic pages: one page per person, company, project or errand a person
works on with the Executive, kept up to date as they talk.

A page holds, for one topic of one person:
- ``stands``: one or two sentences on where it stands now, rewritten in
  place each time it changes;
- ``known`` lines: what is known about it, each with where it came from
  ("You said it in a chat", "From the booking email") and when, worked out
  from what was said and found, not only copied (``Home: 12 Oak Lane``
  from "we're starting from where I live, 12 Oak Lane");
- ``done`` lines: what the Executive did for it, dated, newest first.

The look-back over a quiet chat writes them (``memory.topic_pass``); the
person reads, edits and removes them under Memory (``api.routes.topics``);
``recall`` reads them first (``orchestrator.recall_tools``) and every turn
of the person's own chat carries the list of their page titles
(``index_block``), so the Executive knows a page is there before it reaches
for earlier chats.

"Keep track of what happens" (their notes switch) and their notes' length
govern what is written: with it off, no new page or line is kept, while
the pages already there stay in use until they expire or the person
removes them, the way a page they wrote by hand would. "Don't remember
this" on a chat, or deleting it, takes off what that chat put on a page;
a page that chat named and nothing else is on goes too, and one that
other chats added to keeps that name private until the person renames it.

Privacy: a page is its person's alone; nobody else reads it, the principal
included, and it is read only on a turn that is theirs alone
(``worked_out._their_own_turn``). A line written from a chat that read the
person's mailbox is ``private``: reading it keeps the turn theirs, as a
note does. A line written from a chat that read outside text, other than
the person's own words, is ``from_outside`` and is read back as untrusted
data. The pages are kept in their own tables and leave every other store
as it is.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

PAGES = "topic_pages"
LINES = "topic_lines"
# What a person asked to forget (``forget_words``): a hash of each word, not
# the word as written, and when. A short word (a code, a name) can be worked
# back from its hash, so this only keeps it out of plain sight, as their
# chats still hold it. Kept as long as those chats may be: a look-back over
# one and past-chat search read it at any age.
FORGOTTEN = "topic_forgotten"
# More lines than this match the words, and nothing goes: they name too much.
FORGET_MAX = 20
KINDS = ("you", "person", "company", "project", "errand")
SECTIONS = ("known", "done")
# Lines kept per page and section; past it the oldest go.
MAX_KNOWN = 40
MAX_DONE = 30
# Page titles listed in a turn's <topics> block, newest first.
INDEX_SHOWN = 25
# Pages ``pages_for`` returns, best first.
MAX_FOUND = 3
TITLE_MAX = 80
STANDS_MAX = 400
LINE_MAX = 240
SOURCE_MAX = 120
# A line this new shows as new on the Memory page.
NEW_FOR = timedelta(days=1)
# A project page that changed within this long is still in play: the morning
# brief and the weekly review read those, and leave older ones be.
PROJECT_IN_PLAY = timedelta(days=30)
YOU_TITLE = "You"
# The company's own page ("Our company"): its rules, policies and facts
# everyone on the team should know. Kept under this person id, read by
# everyone's turns, written from the principal's own chats (company-wide
# memory is administration), never from their mailbox or outside text.
COMPANY = 0
COMPANY_TITLE = "Our company"
# A line that starts with a label ("Team lunch budget: $30 a head") stands
# for that detail: a newer line with the same label takes the old one's place.
_LABEL = re.compile(r"^\s*([^:\n]{2,40}):\s*\S")
# Labels that hold one value at a time (by their last word): who fills a
# role for them, and their own one-of details. A newer line replaces the
# old. An amount ("budget", "price") does too, but only named for what it is
# ("Team lunch budget"): a bare "Price:" or "Due:" can be about several
# things. Any other label ("Allergy", "Phone", "Office") only adds.
_ONE_VALUE = frozenset({
    "bookkeeper", "accountant", "lawyer", "attorney", "banker", "dentist", "manager", "boss", "assistant",
    "landlord", "salary", "birthday", "anniversary", "title", "role", "employer", "timezone", "headcount",
})
_ONE_AMOUNT = frozenset({"budget", "limit", "cap", "price", "cost", "rate", "fee"})
# How close by meaning alone a private page must be to be found.
PRIVATE_CLOSE_AT = 0.55


# ``finished_session`` of a project the person marked finished on the page.
FINISHED_BY_PERSON = "person"


def _finishers(value: str) -> list[str]:
    """The chats that said a project is finished, from ``finished_session``
    (a JSON list; '' for none; the person's own mark is not a chat)."""
    if not value or value == FINISHED_BY_PERSON:
        return []
    try:
        got = json.loads(value)
    except ValueError:
        return [value]
    return [str(x) for x in got] if isinstance(got, list) else [value]


def _finishers_value(sessions: list[str]) -> str:
    return json.dumps(sessions) if sessions else ""


def _now() -> datetime:
    return datetime.now(UTC)


def enabled() -> bool:
    try:
        from openexecutive.config import get_settings

        return bool(get_settings().topic_pages_enabled)
    except Exception:
        return False


def _connect(db_path: Path | None) -> sqlite3.Connection:
    from openexecutive.memory.episodic import _resolve_db_path

    conn = sqlite3.connect(str(_resolve_db_path(db_path)))
    conn.row_factory = sqlite3.Row
    made = conn.execute(f"SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = '{LINES}'").fetchone()
    if made is None:
        _make_tables(conn)
    else:
        _add_finished_column(conn)
        _add_forgotten_table(conn)
        _rename_own_company_pages(conn)
    return conn


def _rename_own_company_pages(conn: sqlite3.Connection) -> None:
    """A person's own page called "Our company", from before the company had
    its own page, takes the name their notes on the company go under now, so
    only the shared page is called that."""
    where = (COMPANY, title_key(COMPANY_TITLE))
    # Looked for first: an UPDATE takes the write lock even when it changes
    # nothing, and this runs on every read.
    if conn.execute(f"SELECT 1 FROM {PAGES} WHERE person_id != ? AND title_key = ? LIMIT 1",  # noqa: S608
                    where).fetchone() is None:
        return
    # Where they already have a page by the new name, the old one takes a
    # numbered name, so none is left called "Our company".
    for n in range(1, 100):
        name = OWN_COMPANY_TITLE if n == 1 else f"{OWN_COMPANY_TITLE} ({n})"
        conn.execute(
            f"UPDATE OR IGNORE {PAGES} SET title = ?, title_key = ? "  # noqa: S608
            "WHERE person_id != ? AND title_key = ?",
            (name, title_key(name), *where),
        )
        if conn.execute(f"SELECT 1 FROM {PAGES} WHERE person_id != ? AND title_key = ? LIMIT 1",  # noqa: S608
                        where).fetchone() is None:
            break
    conn.commit()


def _add_finished_column(conn: sqlite3.Connection) -> None:
    """Pages made before a project could be marked finished get the columns."""
    def missing() -> list[str]:
        cols = {str(r[1]) for r in conn.execute(f"PRAGMA table_info({PAGES})")}
        return [c for c in ("finished_at", "finished_session") if c not in cols]

    for col in missing():
        try:
            conn.execute(f"ALTER TABLE {PAGES} ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
            conn.commit()
        except sqlite3.OperationalError:
            # Another connection added it between the look and the change.
            conn.rollback()
            if col in missing():
                raise


def _make_tables(conn: sqlite3.Connection) -> None:
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS {PAGES} ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  person_id INTEGER NOT NULL,"
        "  title TEXT NOT NULL,"
        "  title_key TEXT NOT NULL,"
        "  kind TEXT NOT NULL,"
        "  stands TEXT NOT NULL DEFAULT '',"
        "  stands_private INTEGER NOT NULL DEFAULT 0,"
        "  stands_outside INTEGER NOT NULL DEFAULT 0,"
        "  stands_session TEXT NOT NULL DEFAULT '',"
        "  stands_at TEXT NOT NULL DEFAULT '',"
        "  title_outside INTEGER NOT NULL DEFAULT 0,"
        "  private INTEGER NOT NULL DEFAULT 0,"
        "  private_session TEXT NOT NULL DEFAULT '',"
        # When a project was finished, dropped or shelved; '' while in play.
        "  finished_at TEXT NOT NULL DEFAULT '',"
        # The chats that marked it finished, a JSON list (FINISHED_BY_PERSON when the
        # person did, on the page).
        "  finished_session TEXT NOT NULL DEFAULT '',"
        "  created_at TEXT NOT NULL,"
        "  updated_at TEXT NOT NULL"
        ")"
    )
    conn.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS idx_{PAGES}_key ON {PAGES}(person_id, title_key)")
    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{PAGES}_person ON {PAGES}(person_id, updated_at DESC)")
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS {LINES} ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  page_id INTEGER NOT NULL,"
        "  person_id INTEGER NOT NULL,"
        "  section TEXT NOT NULL,"
        "  text TEXT NOT NULL,"
        "  source TEXT NOT NULL DEFAULT '',"
        "  at TEXT NOT NULL,"
        "  private INTEGER NOT NULL DEFAULT 0,"
        "  from_outside INTEGER NOT NULL DEFAULT 0,"
        "  session_id TEXT NOT NULL DEFAULT '',"
        "  by TEXT NOT NULL DEFAULT 'executive',"
        "  created_at TEXT NOT NULL"
        ")"
    )
    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{LINES}_page ON {LINES}(page_id, section, at DESC)")
    _add_forgotten_table(conn)
    conn.commit()


def _add_forgotten_table(conn: sqlite3.Connection) -> None:
    """Made here too for databases whose pages came before forgetting."""
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS {FORGOTTEN} ("
        "  id INTEGER PRIMARY KEY AUTOINCREMENT,"
        "  person_id INTEGER NOT NULL,"
        "  words TEXT NOT NULL,"
        "  at TEXT NOT NULL,"
        "  turn_id TEXT NOT NULL DEFAULT ''"
        ")"
    )
    conn.execute(f"CREATE INDEX IF NOT EXISTS idx_{FORGOTTEN}_person ON {FORGOTTEN}(person_id)")
    conn.commit()


def title_key(title: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", (title or "").casefold()).split())


def administers(person: Any) -> bool:
    """Whether ``person`` (a People row) does administration, which covers
    company-wide memory and so the company's own page: the owner (the
    principal) here. An install with more administration roles (Admin)
    widens this one function, so every reader of it follows."""
    return person is not None and getattr(person, "is_principal", False) is True


# Where what someone said about the company that isn't for everyone goes:
# their own page, never one named like the company's.
OWN_COMPANY_TITLE = "My notes on the company"


def is_company_title(title: str) -> bool:
    return title_key(title) == title_key(COMPANY_TITLE)


def label_of(text: str) -> str:
    """The label a line starts with, folded ("team lunch budget"), or ''."""
    m = _LABEL.match(str(text or ""))
    return title_key(m.group(1)) if m else ""


def _clean(value: Any, limit: int) -> str:
    from openexecutive.utils.prompt_blocks import no_tags

    return no_tags(" ".join(str(value or "").split()))[:limit].strip()


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #


def _shown_text(text: str) -> str:
    """A line's own text from the way a page shows it: no leading "- " and
    no "(where it came from, date)" at the end."""
    text = re.sub(r"^\s*[-*\u2022]\s*", "", str(text or ""))
    return re.sub(r"\s*\([^()]*\d{4}-\d{2}-\d{2}[^()]*\)\s*$", "", text)


def _page_row(conn: sqlite3.Connection, person_id: int, title: str) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        f"SELECT * FROM {PAGES} WHERE person_id = ? AND title_key = ?",  # noqa: S608
        (person_id, title_key(title)),
    ).fetchone()
    return row


# Words that say whose or which, not what: a note or line is written about
# the person, so "my keypad code" must find "Keypad backup code".
_FILLER = frozenset({
    "my", "me", "mine", "our", "ours", "we", "us", "your", "yours", "you", "his", "her", "hers", "its",
    "their", "theirs", "they", "them", "the", "an", "and", "or", "of", "to", "in", "on", "at", "for",
    "with", "from", "about", "that", "this", "these", "those", "it", "is", "was", "are", "be",
})


def words_of(text: str) -> list[str]:
    """The words of ``text`` that ``holds_words`` looks for: casefolded, two
    characters or more, not a word like "my" or "the", at most eight."""
    return [w for w in title_key(text).split() if len(w) > 1 and w not in _FILLER][:8]


def names_enough(words: list[str]) -> bool:
    """Whether ``words`` name something: one of them has a digit or four
    letters or more, so "the" or "it" alone never matches a whole memory."""
    return any(any(c.isdigit() for c in w) or len(w) >= 4 for w in words)


def stem(word: str) -> str:
    """A word without a plain plural "s", so "codes" and "code" are one word
    and "keypad" holds "keypads", but "Mark" never "Marketing". Forgetting
    deletes for good, so a match is the whole word or its plural only."""
    return word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word


def _is_word(have: str, word: str) -> bool:
    return stem(have) == stem(word)


def names_alone(words: list[str], written: str = "") -> bool:
    """Whether ``words`` say what to forget even when nothing kept holds them
    yet: two words or more, a word with a digit, a long one, or a name
    (capitalised inside ``written``, as in "the Nils thing"): not a word
    such as "plan" that many chats hold."""
    # A capital that starts the text, or on a word like "My", says nothing.
    kept = {stem(w) for w in words}
    named = any(t[:1].isupper() and stem(title_key(t)) in kept for t in written.split()[1:])
    return named or len(words) > 1 or any(any(c.isdigit() for c in w) or len(w) >= 7 for w in words)


def holds_words(text: str, words: list[str]) -> bool:
    """Every one of ``words`` is in ``text`` as a whole word or its plural
    ("keypad" in "keypads", not "mark" in "marketing")."""
    have = title_key(text).split()
    return bool(words) and all(any(_is_word(h, w) for h in have) for w in words)


def _hashed(word: str) -> str:
    return hashlib.sha256(f"topic-forgotten:{word}".encode()).hexdigest()


Forgotten = list[tuple[list[str], str, str]]


def _forgotten(conn: sqlite3.Connection, person_id: int) -> Forgotten:
    """Each forget of theirs: its word hashes, when, and the turn that asked
    for it."""
    return [(json.loads(r["words"]), str(r["at"]), str(r["turn_id"] or "")) for r in conn.execute(
        f"SELECT words, at, turn_id FROM {FORGOTTEN} WHERE person_id = ?", (person_id,))]  # noqa: S608


def forgotten_in(person_id: int, text: str, at: str, *, turn_id: str = "",
                 db_path: Path | None = None) -> bool:
    """``text``, said at ``at``, holds what ``person_id`` asked to forget
    since (``forget_words``), as a look-back would hold it back. Said in
    ``turn_id``, the turn that asked counts as before it."""
    try:
        conn = _connect(db_path)
        try:
            return _held_back_by_forget(_forgotten(conn, person_id), text, at,
                                        turn_times={turn_id: at} if turn_id else None)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - a broken store hides nothing
        logger.warning("topics.forgotten_in failed", exc_info=True)
        return False


def _kept_hash(word: str) -> str:
    """A forgotten word as kept: its length and hash, so its plural still
    matches, as in ``holds_words``."""
    word = stem(word)
    return f"{len(word)}:{_hashed(word)}"


def _holds_hashed(text: str, kept: list[str]) -> bool:
    """Every kept word is a word of ``text`` or its plural (``holds_words`` by hash)."""
    have = title_key(text).split()

    def found(entry: str) -> bool:
        size, _, digest = entry.partition(":")
        n = int(size) if size.isdigit() else 0
        return n > 0 and any(_hashed(stem(w)) == digest for w in have)

    return bool(kept) and all(found(entry) for entry in kept)


def forget_words(person_id: int, words: list[str], *, turn_id: str = "", others: int = 0, now: datetime | None = None,
                 found_elsewhere: bool = False, written: str = "", company: bool = False,
                 db_path: Path | None = None) -> list[str] | None:
    """Take off ``person_id``'s pages (and the company's own page too, with
    ``company``) every line holding all of ``words``, and where a page
    stands when that does, and keep the words so a look-back over an
    earlier chat doesn't write them back. Returns what went, or None when
    more than ``FORGET_MAX`` lines match across them, counting every line of
    a page named for them and ``others`` (the caller's own matches) (too
    broad: nothing goes, anywhere). The words are kept only when something
    held them (here, or ``found_elsewhere`` by the caller) or they name it
    alone (``names_alone``, over ``written``, the words as the person wrote
    them): one common word matching nothing would hide every earlier chat
    that uses it."""
    words = [w for w in words if w][:8]
    if not names_enough(words):
        return []
    when = (now or _now()).isoformat()
    whose = [person_id] + ([COMPANY] if company and person_id != COMPANY else [])
    conn = _connect(db_path)
    try:
        # Held from the first read to the write, so a look-back saving now
        # can't read the forgets before this one and write the line back.
        conn.execute("BEGIN IMMEDIATE")
        found = {pid: _forget_matches(conn, pid, words) for pid in whose}
        if sum(len(m[0]) + len(m[1]) + len(m[2]) + len(m[3]) for m in found.values()) + others > FORGET_MAX:
            return None
        # Kept for every page owner when anything held them on any of their
        # pages: the company's page too, even before it held them, as its
        # lines come from a look-back that may run after the forget. A rule
        # said for everyone after the forget still goes on (by time).
        keep = found_elsewhere or names_alone(words, written) or any(any(m) for m in found.values())
        gone: list[str] = []
        for pid, (lines, pages, named, named_lines) in found.items():
            mine: list[str] = [str(r["text"]) for r in named_lines]
            for page in named:
                conn.execute(f"DELETE FROM {LINES} WHERE page_id = ?", (int(page["id"]),))  # noqa: S608
                conn.execute(f"DELETE FROM {PAGES} WHERE id = ?", (int(page["id"]),))  # noqa: S608
                mine.append(f"page {page['title']}")
            for line in lines:
                _drop_mail_twins(conn, int(line["id"]), pid)
                conn.execute(f"DELETE FROM {LINES} WHERE id = ?", (int(line["id"]),))  # noqa: S608
                mine.append(str(line["text"]))
            for page in pages:
                conn.execute(f"UPDATE {PAGES} SET stands = '', stands_at = ? WHERE id = ?",  # noqa: S608
                             (when, int(page["id"])))
                mine.append(f"{page['title']}: {page['stands']}")
            if keep:
                conn.execute(f"INSERT INTO {FORGOTTEN} (person_id, words, at, turn_id) VALUES (?, ?, ?, ?)",  # noqa: S608
                             (pid, json.dumps([_kept_hash(w) for w in words]), when, turn_id or ""))
            _drop_emptied(conn, [int(p["id"]) for p in pages] + [int(r["page_id"]) for r in lines])
            gone += mine
        conn.commit()
        return gone
    finally:
        conn.close()


def _forget_matches(conn: sqlite3.Connection, person_id: int, words: list[str]) -> tuple[list[Any], ...]:
    """(lines, pages whose stand holds them, pages named for them, those
    pages' lines) on ``person_id``'s pages holding all of ``words``."""
    lines = [r for r in conn.execute(f"SELECT id, page_id, text FROM {LINES} WHERE person_id = ?",  # noqa: S608
                                     (person_id,)) if holds_words(str(r["text"]), words)]
    # A page named for it goes whole (its name is in every turn's index);
    # never You or the company's own shared page, which only lose the lines
    # that hold it ("forget what I said about our company" isn't every rule).
    # A person's own page about a company they deal with still goes whole.
    named = [] if person_id == COMPANY else [
        r for r in conn.execute(f"SELECT id, title FROM {PAGES} WHERE person_id = ? "  # noqa: S608
                                "AND kind != 'you'", (person_id,)) if holds_words(str(r["title"]), words)]
    named_ids = {int(r["id"]) for r in named}
    lines = [r for r in lines if int(r["page_id"]) not in named_ids]
    pages = [r for r in conn.execute(f"SELECT id, title, stands FROM {PAGES} WHERE person_id = ?",  # noqa: S608
                                     (person_id,))
             if int(r["id"]) not in named_ids and holds_words(str(r["stands"]), words)]
    named_lines = [r for r in conn.execute(
        f"SELECT text FROM {LINES} WHERE person_id = ? AND page_id IN ({','.join('?' * len(named_ids))})",  # noqa: S608
        (person_id, *named_ids))] if named_ids else []
    return lines, pages, named, named_lines


def _held_back_by_forget(forgotten: Forgotten, text: str, at: str, *,
                         turn_times: dict[str, str] | None = None) -> bool:
    """A line from a turn at or before the person asked to forget what it
    says: never written back. A turn's time is when it was kept, after its
    reply, so the turn that asked (by id, in ``turn_times``: turn id to
    the time it was kept) counts as before."""
    def cut(when: str, asked_by: str) -> str:
        kept = (turn_times or {}).get(asked_by) if asked_by else None
        return max(when[:26], kept[:26]) if kept else when[:26]

    return any(at[:26] <= cut(when, asked_by) and _holds_hashed(text, hashes)
               for hashes, when, asked_by in forgotten)


def save_update(
    person_id: int,
    *,
    title: str,
    kind: str,
    stands: str | None = None,
    known: list[dict[str, Any]] | None = None,
    done: list[dict[str, Any]] | None = None,
    drop_known: list[str] | None = None,
    private: bool = False,
    outside: bool = False,
    session_id: str = "",
    finished: bool | None = None,
    as_of: str = "",
    turn_times: dict[str, str] | None = None,
    now: datetime | None = None,
    db_path: Path | None = None,
) -> int | None:
    """Make or update ``person_id``'s page ``title``: ``stands`` replaces
    where it stands (when given), each ``known`` / ``done`` line
    (``{"text", "source", "at", "from_outside"}``) is added unless the page
    already has it, and each of ``drop_known`` (a line's text) is taken
    off. ``private``: the chat read their mailbox. ``outside``: the chat
    read outside text, so where it stands, and the title of a page it
    starts, are read back as untrusted. ``finished`` (a project only): True
    marks it finished, dropped or shelved, False puts it back in play, None
    leaves it. Returns the page id, or
    None when nothing could be saved. Never raises."""
    title = _clean(title, TITLE_MAX)
    if not title_key(title):
        return None
    kind = kind if kind in KINDS else "errand"
    if kind == "you":
        title = YOU_TITLE
    when = (now or _now()).isoformat()
    try:
        conn = _connect(db_path)
        try:
            # Their "You" page is found by kind, so it stays one page after
            # they rename it. Held from reading the forgets to the write, so a
            # forget made meanwhile can't be written past.
            conn.execute("BEGIN IMMEDIATE")
            forgotten = _forgotten(conn, person_id)
            said_at = as_of or max((str(line.get("at") or "") for line in (known or []) + (done or [])),
                                   default="") or when
            def forgot(text: str, at: str) -> bool:
                return _held_back_by_forget(forgotten, text, at, turn_times=turn_times)

            # The title and where it stands can draw on any turn covered:
            # held back when any of them came before the forget.
            covered = list((turn_times or {}).values()) or [said_at]

            def forgot_any(text: str) -> bool:
                return any(forgot(text, at) for at in covered)

            # A line on it from a turn after the forget (timed against the title).
            said_after = any(not forgot(title, str(line.get("at") or when))
                             for line in (known or []) + (done or []))
            if kind != "you" and forgot_any(title) and not said_after:
                # A page named for what they asked to forget, from a chat
                # before they asked: not made, nor added to, unless a line
                # on it was said after (that one is news).
                return None
            row = (conn.execute(f"SELECT * FROM {PAGES} WHERE person_id = ? AND kind = 'you' "  # noqa: S608
                                "ORDER BY id LIMIT 1", (person_id,)).fetchone()
                   if kind == "you" else _page_row(conn, person_id, title))
            if row is None and not (stands or known or done):
                # Nothing to put on a page that doesn't exist yet.
                return None
            if row is None:
                cur = conn.execute(
                    f"INSERT INTO {PAGES} (person_id, title, title_key, kind, private, private_session, "  # noqa: S608
                    "title_outside, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(person_id, title_key) DO NOTHING",
                    (person_id, title, title_key(title), kind, 1 if private and kind != "you" else 0,
                     str(session_id) if private and kind != "you" else "",
                     1 if outside and kind != "you" else 0, when, when),
                )
                # Another look-back for them may have made it a moment ago.
                made = _page_row(conn, person_id, title) if not cur.rowcount else None
                if made is not None and str(made["kind"]) != kind:
                    # The name is another kind of page's (one they renamed
                    # "You"): nothing goes on it.
                    return None
                page_id = int(made["id"]) if made is not None else int(cur.lastrowid or 0)
            else:
                page_id = int(row["id"])
            changed = False
            if stands is not None and forgot_any(stands):
                # Rewritten from a chat about what they asked to forget, from
                # before they asked.
                stands = None
            if stands is not None and _clean(stands, STANDS_MAX):
                conn.execute(
                    f"UPDATE {PAGES} SET stands = ?, stands_private = ?, stands_outside = ?, stands_session = ?, "  # noqa: S608
                    "stands_at = ? WHERE id = ?",
                    (_clean(stands, STANDS_MAX), 1 if private else 0, 1 if outside else 0, str(session_id), when,
                     page_id),
                )
                changed = True
            # The page's own kind decides, not the kind the pass sent: a
            # title can match a page of another kind.
            is_project = str(row["kind"]) == "project" if row is not None else kind == "project"
            if finished is not None and is_project:
                was = bool(str(row["finished_at"] or "")) if row is not None else False
                # A project the person marked finished on the page stays
                # finished until they put it back; a chat can't reopen it.
                by_hand = row is not None and str(row["finished_session"] or "") == FINISHED_BY_PERSON
                if was != finished and not (by_hand and not finished):
                    conn.execute(f"UPDATE {PAGES} SET finished_at = ?, finished_session = ? WHERE id = ?",  # noqa: S608
                                 (when if finished else "",
                                  _finishers_value([str(session_id)]) if finished else "", page_id))
                    changed = True
                elif finished and was and not by_hand and session_id:
                    # Said again in another chat: each chat that said so is
                    # kept, and forgetting one reopens it only when none is left.
                    held = _finishers(str(row["finished_session"] or "")) if row is not None else []
                    if str(session_id) not in held:
                        conn.execute(f"UPDATE {PAGES} SET finished_session = ? WHERE id = ?",  # noqa: S608
                                     (_finishers_value([*held, str(session_id)]), page_id))
            # Each line already there, and whether it came from their mailbox.
            # A line the person wrote is never stood in for by a copy.
            have = {(str(r["section"]), title_key(str(r["text"]))):
                    (int(r["id"]), bool(r["private"]) and str(r["by"]) != "person")
                    for r in conn.execute(f"SELECT id, section, text, private, by FROM {LINES} "  # noqa: S608
                                          "WHERE page_id = ?", (page_id,))}
            for section, lines in (("known", known or []), ("done", done or [])):
                for line in lines:
                    text = _clean(line.get("text"), LINE_MAX)
                    line_at = str(line.get("at") or when)
                    # On a page named for what they asked to forget, a line
                    # from before the forget goes whatever its own words.
                    if not title_key(text) or forgot(text, line_at) or (
                            kind != "you" and forgot(title, line_at)):
                        continue
                    there = have.get((section, title_key(text)))
                    # A line already there is skipped, unless it came from
                    # their mailbox and this chat said it openly: then this
                    # chat keeps its own copy (shown in place of the private
                    # one, and gone again if this chat is forgotten).
                    if there is not None and not (there[1] and not private):
                        continue
                    # A newer line may already say it differently: this one
                    # is kept all the same, shown only if that one goes
                    # (``_page_out``), whichever chat's look-back ran first.
                    # The company page keeps every rule: one comes off only when
                    # someone says it no longer holds, never because a newer
                    # rule shares its label ("Expense limit: meals …" and
                    # "Expense limit: travel …" both hold).
                    hidden = section == "known" and person_id != COMPANY and not _replace_label(
                        conn, page_id, text, line_at, private=private, from_outside=bool(line.get("from_outside")))
                    conn.execute(
                        f"INSERT INTO {LINES} (page_id, person_id, section, text, source, at, private, "  # noqa: S608
                        "from_outside, session_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (page_id, person_id, section, text, _clean(line.get("source"), SOURCE_MAX),
                         str(line.get("at") or when)[:32], 1 if private else 0,
                         1 if line.get("from_outside") else 0, session_id, when),
                    )
                    have[(section, title_key(text))] = (0, bool(private))
                    changed = changed or not hidden
            # Matched as the look-back saw them ("- Home: … (You said it in a
            # chat, 2026-12-01)"), by their words. A line the person wrote
            # themselves goes only when they remove it.
            drop = {title_key(_shown_text(t)) for t in drop_known or []} - {""}
            for line in conn.execute(f"SELECT id, text FROM {LINES} WHERE page_id = ? "  # noqa: S608
                                     "AND section = 'known' AND by != 'person'", (page_id,)).fetchall():
                if title_key(str(line["text"])) in drop:
                    conn.execute(f"DELETE FROM {LINES} WHERE id = ?", (int(line["id"]),))  # noqa: S608
                    changed = True
            for section, cap in (("known", MAX_KNOWN), ("done", MAX_DONE)):
                # The company's rules stay until someone takes one off: none
                # goes quietly to make room for a newer one.
                if section == "known" and person_id != COMPANY:
                    _drop_hidden(conn, page_id)
                if not (section == "known" and person_id == COMPANY):
                    _trim(conn, page_id, section, cap)
            if changed:
                conn.execute(f"UPDATE {PAGES} SET updated_at = ? WHERE id = ?", (when, page_id))  # noqa: S608
            conn.commit()
            return page_id
        finally:
            conn.close()
    except Exception:
        logger.warning("topics: couldn't save a page", exc_info=True)
        return None


def _one_value_label(text: str) -> str:
    """``text``'s label when it names a detail with one value at a time
    (a bookkeeper, a budget, an address), else ""."""
    label = label_of(text)
    words = label.split()
    if not words:
        return ""
    if words[-1] in _ONE_VALUE or (words[-1] in _ONE_AMOUNT and len(words) > 1):
        return label
    return ""


def _by_label(lines: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Known lines grouped by label, so only lines that share one are
    compared (a line without a label replaces nothing)."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for line in lines:
        if line.get("section", "known") == "known":
            label = label_of(str(line["text"]))
            if label:
                groups.setdefault(label, []).append(line)
    return groups


def _is_replaced(line: dict[str, Any], lines: list[dict[str, Any]],
                 groups: dict[str, list[dict[str, Any]]] | None = None) -> bool:
    """Whether a newer known line among ``lines`` is shown in place of ``line``."""
    label = label_of(str(line["text"]))
    if not label:
        return False
    same = (groups if groups is not None else _by_label(lines)).get(label, [])
    return any(other is not line and _replaces(other, line) for other in same)


def _replaces(newer: dict[str, Any], older: dict[str, Any]) -> bool:
    """Whether known line ``newer`` says what ``older`` said, changed
    ("Team lunch budget: $30" over "Team lunch budget: $25"). A line the
    person wrote is never replaced, a line from their mailbox doesn't replace
    an open one (the open page would lose it), and outside text never takes
    a line of theirs off."""
    label = _one_value_label(str(newer["text"]))
    return bool(label) and (
        label_of(str(older["text"])) == label
        and title_key(str(older["text"])) != title_key(str(newer["text"]))
        and str(older["at"])[:26] < str(newer["at"])[:26]
        and older["by"] != "person"
        and not (newer["private"] and not older["private"])
        and not (newer["from_outside"] and not older["from_outside"])
    )


def _replace_label(conn: sqlite3.Connection, page_id: int, text: str, at: str, *, private: bool = False,
                   from_outside: bool = False) -> bool:
    """False when a known line already there would show in place of
    ``text`` (``_replaces``: newer, same label, and allowed to: outside or
    mailbox text never stands in for their own). An older line with that
    label stays kept, and the page shows only the newer (``_page_out``):
    forgetting the chat that said the newer one shows the older again."""
    if not _one_value_label(text):
        return True
    new = {"text": text, "at": at, "private": private, "from_outside": from_outside, "by": "executive"}
    return not any(
        _replaces({"text": str(r["text"]), "at": str(r["at"]), "private": bool(r["private"]),
                   "from_outside": bool(r["from_outside"]), "by": str(r["by"])}, new)
        for r in conn.execute(f"SELECT text, at, private, from_outside, by FROM {LINES} "  # noqa: S608
                              "WHERE page_id = ? AND section = 'known'", (page_id,)).fetchall()
    )


HIDDEN_KEPT = 3


def _drop_hidden(conn: sqlite3.Connection, page_id: int) -> None:
    """Keep only the newest ``HIDDEN_KEPT`` older values of each label that
    a newer line is shown in place of (one comes back when the chat that
    changed it is forgotten), so a rule changed every week keeps a few
    lines, not one a week."""
    rows = conn.execute(f"SELECT id, text, at, private, from_outside, by FROM {LINES} "  # noqa: S608
                        "WHERE page_id = ? AND section = 'known' ORDER BY at DESC, id DESC", (page_id,)).fetchall()
    lines = [({"text": str(r["text"]), "at": str(r["at"]), "private": bool(r["private"]),
               "from_outside": bool(r["from_outside"]), "by": str(r["by"])}, int(r["id"])) for r in rows]
    groups = _by_label([x for x, _ in lines])
    kept: dict[str, int] = {}
    for line, line_id in lines:
        if not _is_replaced(line, [x for x, _ in lines], groups):
            continue
        label = label_of(str(line["text"]))
        kept[label] = kept.get(label, 0) + 1
        if kept[label] > HIDDEN_KEPT:
            conn.execute(f"DELETE FROM {LINES} WHERE id = ?", (line_id,))  # noqa: S608


def _trim(conn: sqlite3.Connection, page_id: int, section: str, cap: int) -> None:
    """Keep the newest ``cap`` of the Executive's lines in a section (the
    person's own are theirs to remove). A mail copy hidden behind an open
    line doesn't take a place, and goes with its open line; nor does an
    older value a newer line with the same label is shown in place of, and
    it goes with the newer."""
    rows = conn.execute(f"SELECT id, text, at, private, from_outside, by FROM {LINES} "  # noqa: S608
                        "WHERE page_id = ? AND section = ? ORDER BY at DESC, id DESC", (page_id, section)).fetchall()
    open_keys = {title_key(str(r["text"])) for r in rows if not r["private"]}
    # The person's own lines are never trimmed, nor taken as a hidden copy.
    twins = [r for r in rows if r["private"] and r["by"] != "person" and title_key(str(r["text"])) in open_keys]

    def as_line(r: sqlite3.Row) -> dict[str, Any]:
        return {"text": str(r["text"]), "at": str(r["at"]), "private": bool(r["private"]),
                "from_outside": bool(r["from_outside"]), "by": str(r["by"])}

    by_id = {int(r["id"]): as_line(r) for r in rows}
    groups: dict[str, list[int]] = {}
    for line_id, line in by_id.items():
        if label_of(str(line["text"])):
            groups.setdefault(label_of(str(line["text"])), []).append(line_id)
    # Only lines that share a label are compared.
    replaced = {r_id: [n_id for n_id in groups.get(label_of(str(line["text"])), [])
                       if n_id != r_id and _replaces(by_id[n_id], line)]
                for r_id, line in by_id.items() if section == "known"}
    hidden = [r for r in rows if replaced.get(int(r["id"]))]
    counted = [r for r in rows if r not in twins and r not in hidden and r["by"] != "person"]
    gone = counted[cap:]
    gone_keys = {title_key(str(r["text"])) for r in gone if not r["private"]}
    gone += [r for r in twins if title_key(str(r["text"])) in gone_keys]
    gone_ids = {int(r["id"]) for r in gone}
    # An older value goes once every line shown in its place has gone.
    gone += [r for r in hidden if r not in gone and set(replaced[int(r["id"])]) <= gone_ids]
    for r in gone:
        conn.execute(f"DELETE FROM {LINES} WHERE id = ?", (int(r["id"]),))  # noqa: S608


def _drop_mail_twins(conn: sqlite3.Connection, line_id: int, person_id: int) -> None:
    """Drop the copies from their mailbox that this open line is shown in
    place of (same page, section and words), before it changes or goes."""
    row = conn.execute(f"SELECT page_id, section, text, private FROM {LINES} WHERE id = ? AND person_id = ?",  # noqa: S608
                       (line_id, person_id)).fetchone()
    if row is None or row["private"]:
        return
    key = title_key(str(row["text"]))
    for twin in conn.execute(f"SELECT id, text FROM {LINES} WHERE page_id = ? AND section = ? "  # noqa: S608
                             "AND private = 1 AND by != 'person'", (int(row["page_id"]), str(row["section"]))).fetchall():
        if title_key(str(twin["text"])) == key:
            conn.execute(f"DELETE FROM {LINES} WHERE id = ?", (int(twin["id"]),))  # noqa: S608


def edit_line(line_id: int, *, person_id: int, text: str, db_path: Path | None = None) -> bool:
    """The person's own wording for one of their lines; it is theirs now
    (``by = person``, not from outside)."""
    text = _clean(text, LINE_MAX)
    if not title_key(text):
        return False
    conn = _connect(db_path)
    try:
        _drop_mail_twins(conn, line_id, person_id)
        cur = conn.execute(
            f"UPDATE {LINES} SET text = ?, by = 'person', from_outside = 0 "  # noqa: S608
            "WHERE id = ? AND person_id = ?",
            (text, line_id, person_id),
        )
        if cur.rowcount:
            conn.execute(
                f"UPDATE {PAGES} SET updated_at = ? WHERE id = (SELECT page_id FROM {LINES} WHERE id = ?)",  # noqa: S608
                (_now().isoformat(), line_id),
            )
        conn.commit()
        return bool(cur.rowcount)
    finally:
        conn.close()


def _page_ids(conn: sqlite3.Connection, sql: str, args: tuple[Any, ...]) -> list[int]:
    return [int(r[0]) for r in conn.execute(sql, args)]


def _drop_emptied(conn: sqlite3.Connection, page_ids: list[int]) -> None:
    """Remove the pages in ``page_ids`` that a cleanup left with nothing on
    them; no other page, so one a person emptied themselves stays."""
    for page_id in set(page_ids):
        conn.execute(f"DELETE FROM {PAGES} WHERE id = ? AND stands = '' "  # noqa: S608
                     f"AND NOT EXISTS (SELECT 1 FROM {LINES} WHERE page_id = ?)", (page_id, page_id))


def forget_conversation(person_id: int, channel: str, key: str, *, company: bool = False,
                        db_path: Path | None = None) -> None:
    """"Don't remember this" on a note: drop what the pages kept from the
    same conversation (``history.conversation_key(channel, chat id)``).
    ``company``: theirs is the company's own page too (the principal's)."""
    from openexecutive.memory import history

    whose = [person_id, *([COMPANY] if company else [])]
    try:
        conn = _connect(db_path)
    except sqlite3.Error:
        return
    try:
        sessions = {(int(r[0]), str(r[1])) for pid in whose for r in conn.execute(
            f"SELECT person_id, session_id FROM {LINES} WHERE person_id = ? AND session_id != '' "  # noqa: S608
            f"UNION SELECT person_id, stands_session FROM {PAGES} WHERE person_id = ? AND stands_session != ''",
            (pid, pid))}
    except sqlite3.OperationalError:
        return
    finally:
        conn.close()
    for pid, sid in sessions:
        if history.conversation_key(channel, sid) == key:
            forget_session(sid, person_id=pid, db_path=db_path)


def drop_older(person_id: int, *, days: int, now: datetime | None = None, db_path: Path | None = None) -> None:
    """Drop what the look-back kept for ``person_id`` more than ``days``
    ago, as their notes expire: its lines, where it stands when the
    look-back set it, and a page left with nothing on it. What they wrote
    themselves stays."""
    cutoff = ((now or _now()) - timedelta(days=days)).isoformat()
    try:
        conn = _connect(db_path)
    except sqlite3.Error:
        return
    try:
        touched = _page_ids(
            conn, f"SELECT page_id FROM {LINES} WHERE person_id = ? AND by != 'person' AND created_at < ? "  # noqa: S608
            f"UNION SELECT id FROM {PAGES} WHERE person_id = ? AND stands_session != '' AND stands_at < ?",
            (person_id, cutoff, person_id, cutoff))
        conn.execute(f"DELETE FROM {LINES} WHERE person_id = ? AND by != 'person' AND created_at < ?",  # noqa: S608
                     (person_id, cutoff))
        conn.execute(f"UPDATE {PAGES} SET stands = '', stands_outside = 0, stands_private = 0, "  # noqa: S608
                     "stands_session = '' WHERE person_id = ? AND stands_session != '' AND stands_at < ?",
                     (person_id, cutoff))
        # A page a mail chat named keeps that name private until they rename it.
        _drop_emptied(conn, touched)
        conn.commit()
    except sqlite3.OperationalError:
        return
    finally:
        conn.close()


def sweep_expired(*, now: datetime | None = None, db_path: Path | None = None) -> None:
    """Expire what the pages kept for each person by their notes' length
    (``history.effective_retention``), from the same sweep that expires
    their notes. A DB without pages is a no-op. Never raises."""
    from openexecutive.memory import history
    from openexecutive.memory.episodic import _resolve_db_path

    try:
        if not _resolve_db_path(db_path).exists():
            return
        conn = sqlite3.connect(str(_resolve_db_path(db_path)))
        try:
            if conn.execute(f"SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = '{PAGES}'").fetchone() is None:
                return
            # The company's page is the company's: it doesn't expire with
            # anyone's notes, as a team fact doesn't.
            people = [int(r[0]) for r in conn.execute(f"SELECT DISTINCT person_id FROM {PAGES} "  # noqa: S608
                                                      "WHERE person_id != ?", (COMPANY,))]
        finally:
            conn.close()
        for person_id in people:
            days = history.effective_retention(person_id, db_path=db_path)
            if days:
                drop_older(person_id, days=int(days), now=now, db_path=db_path)
    except Exception:  # noqa: BLE001 - the sweep goes on next time
        logger.warning("topics: expiry sweep failed", exc_info=True)


def forget_session(session_id: str, *, person_id: int | None = None, db_path: Path | None = None) -> None:
    """Drop what the look-back kept from one chat: its lines (not ones the
    person rewrote, which are theirs), where it stands when that chat set it
    last, a finished mark that chat made, and a page left with nothing on it. Deleting a chat drops it for
    everyone in it; ``person_id`` keeps it to one person ("Don't remember
    this" is their own choice)."""
    if not session_id:
        return
    try:
        conn = _connect(db_path)
    except sqlite3.Error:
        return
    try:
        sid = str(session_id)
        whose = "" if person_id is None else " AND person_id = ?"
        one: tuple[Any, ...] = () if person_id is None else (int(person_id),)
        touched = _page_ids(
            conn, f"SELECT page_id FROM {LINES} WHERE session_id = ? AND by != 'person'{whose} "  # noqa: S608
            f"UNION SELECT id FROM {PAGES} WHERE stands_session = ?{whose} "
            f"UNION SELECT id FROM {PAGES} WHERE private_session = ?{whose}",
            (sid, *one, sid, *one, sid, *one))
        conn.execute(f"DELETE FROM {LINES} WHERE session_id = ? AND by != 'person'{whose}",  # noqa: S608
                     (sid, *one))
        conn.execute(f"UPDATE {PAGES} SET stands = '', stands_outside = 0, stands_private = 0, "  # noqa: S608
                     f"stands_session = '' WHERE stands_session = ?{whose}", (sid, *one))
        # A project that chat marked finished is back in play once no other
        # chat that said so is left.
        for page in conn.execute(f"SELECT id, finished_session FROM {PAGES} "  # noqa: S608
                                 f"WHERE finished_session != '' AND finished_session != ?{whose}",
                                 (FINISHED_BY_PERSON, *one)).fetchall():
            held = _finishers(str(page["finished_session"]))
            if sid not in held:
                continue
            left = [x for x in held if x != sid]
            conn.execute(f"UPDATE {PAGES} SET finished_session = ?, "  # noqa: S608
                         "finished_at = CASE WHEN ? THEN finished_at ELSE '' END WHERE id = ?",
                         (_finishers_value(left), bool(left), int(page["id"])))
        # A page that chat named keeps that name private until they rename it
        # (and goes if nothing else is on it).
        _drop_emptied(conn, touched)
        conn.commit()
    except sqlite3.OperationalError:
        return
    finally:
        conn.close()


def edit_page(page_id: int, *, person_id: int, title: str | None = None, stands: str | None = None,
              finished: bool | None = None, db_path: Path | None = None) -> bool:
    """Rename a page or set where it stands, in the person's own words.
    ``finished`` (a project page only) marks it finished or puts it back in
    play; None leaves it as it is."""
    conn = _connect(db_path)
    try:
        row = conn.execute(f"SELECT * FROM {PAGES} WHERE id = ? AND person_id = ?",  # noqa: S608
                           (page_id, person_id)).fetchone()
        if row is None:
            return False
        new_title = _clean(title, TITLE_MAX) if title is not None else str(row["title"])
        if not title_key(new_title):
            return False
        if title_key(new_title) != str(row["title_key"]) and _page_row(conn, person_id, new_title) is not None:
            return False
        new_stands = _clean(stands, STANDS_MAX) if stands is not None else str(row["stands"])
        # Only a value they changed becomes theirs; one sent back as it was
        # keeps its mark (from outside) and its chat.
        stands_changed = new_stands != str(row["stands"])
        title_changed = new_title != str(row["title"])
        outside = 0 if stands_changed else int(row["stands_outside"])
        title_outside = 0 if title_changed else int(row["title_outside"])
        conn.execute(
            f"UPDATE {PAGES} SET title = ?, title_key = ?, stands = ?, stands_outside = ?, title_outside = ?, "  # noqa: S608
            "stands_session = CASE WHEN ? THEN '' ELSE stands_session END, "
            "stands_private = CASE WHEN ? THEN 0 ELSE stands_private END, "
            "private = CASE WHEN ? THEN 0 ELSE private END, "
            "private_session = CASE WHEN ? THEN '' ELSE private_session END, "
            "stands_at = CASE WHEN ? THEN ? ELSE stands_at END, "
            "updated_at = ? WHERE id = ?",
            (new_title, title_key(new_title), new_stands, outside, title_outside, stands_changed, stands_changed,
             title_changed, title_changed, stands_changed, _now().isoformat(), _now().isoformat(), page_id),
        )
        if finished is not None and str(row["kind"]) == "project":
            was = bool(str(row["finished_at"] or ""))
            if was != finished:
                conn.execute(f"UPDATE {PAGES} SET finished_at = ?, finished_session = ? WHERE id = ?",  # noqa: S608
                             (_now().isoformat() if finished else "", FINISHED_BY_PERSON if finished else "",
                              page_id))
        conn.commit()
        return True
    finally:
        conn.close()


def remove_line(line_id: int, *, person_id: int, db_path: Path | None = None) -> bool:
    """Take one line off, and any copy of it from their mailbox that the
    open one was shown in place of, and any older value of it that it was
    shown in place of ("Bookkeeper: Dana Lee" under "Bookkeeper: Dana
    Leigh"): taking it off by hand says the detail no longer holds, so an
    older value must not come back."""
    conn = _connect(db_path)
    try:
        _drop_mail_twins(conn, line_id, person_id)
        _drop_replaced(conn, line_id, person_id)
        cur = conn.execute(f"DELETE FROM {LINES} WHERE id = ? AND person_id = ?",  # noqa: S608
                           (line_id, person_id))
        conn.commit()
        return bool(cur.rowcount)
    finally:
        conn.close()


def _drop_replaced(conn: sqlite3.Connection, line_id: int, person_id: int) -> None:
    def as_line(r: sqlite3.Row) -> dict[str, Any]:
        return {"text": str(r["text"]), "at": str(r["at"]), "private": bool(r["private"]),
                "from_outside": bool(r["from_outside"]), "by": str(r["by"])}

    row = conn.execute(f"SELECT page_id, section, text, at, private, from_outside, by FROM {LINES} "  # noqa: S608
                       "WHERE id = ? AND person_id = ?", (line_id, person_id)).fetchone()
    if (person_id == COMPANY or row is None or str(row["section"]) != "known"
            or not _one_value_label(str(row["text"]))):
        return
    removed = as_line(row)
    older = [int(r["id"]) for r in conn.execute(
        f"SELECT id, text, at, private, from_outside, by FROM {LINES} "  # noqa: S608
        "WHERE page_id = ? AND person_id = ? AND section = 'known' AND id != ?",
        (int(row["page_id"]), person_id, line_id)) if _replaces(removed, as_line(r))]
    if older:
        conn.execute(f"DELETE FROM {LINES} WHERE id IN ({','.join('?' * len(older))})",  # noqa: S608
                     older)


def forget_page(page_id: int, *, person_id: int, db_path: Path | None = None) -> bool:
    conn = _connect(db_path)
    try:
        cur = conn.execute(f"DELETE FROM {PAGES} WHERE id = ? AND person_id = ?",  # noqa: S608
                           (page_id, person_id))
        if cur.rowcount:
            conn.execute(f"DELETE FROM {LINES} WHERE page_id = ?", (page_id,))  # noqa: S608
        conn.commit()
        return bool(cur.rowcount)
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #


# How many of the company page's rules a reader sees in full, newest
# first, and at most how many older ones that share words with what is asked.
COMPANY_SHOWN = 60
COMPANY_MATCHED = 20
# Words that say nothing of which rule is meant: nearly every rule has one.
_RULE_WORDS = frozenset({
    "about", "after", "also", "been", "before", "from", "have", "into", "just", "like", "more", "most",
    "much", "only", "over", "some", "than", "that", "their", "them", "then", "there", "they", "this",
    "what", "when", "where", "which", "while", "will", "with", "would", "your", "ours", "team", "teams",
    "company", "everyone", "everybody", "staff", "office", "policy", "policies", "rule", "rules", "need",
    "needs", "must", "should", "always", "never", "please",
})


def _rule_words(text: str) -> set[str]:
    return {w for w in title_key(text).split() if len(w) > 3 and w not in _RULE_WORDS}


def company_cut(page: dict[str, Any], words: str) -> dict[str, Any]:
    """A long company page as one reader sees it: its newest rules, and the
    older ones sharing the most words with ``words`` (at most
    ``COMPANY_MATCHED``; every rule stays kept)."""
    if not page.get("company") or len(page["known"]) <= COMPANY_SHOWN:
        return page
    said = _rule_words(words)
    older = [(len(said & _rule_words(str(x["text"]))), i) for i, x in enumerate(page["known"][COMPANY_SHOWN:],
                                                                             start=COMPANY_SHOWN)]
    best = {i for n, i in sorted((t for t in older if t[0]), key=lambda t: (-t[0], t[1]))[:COMPANY_MATCHED]}
    return {**page, "known": [x for i, x in enumerate(page["known"]) if i < COMPANY_SHOWN or i in best]}


def _page_out(row: sqlite3.Row, lines: list[sqlite3.Row], now: datetime) -> dict[str, Any]:
    def line(r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(r["id"]), "section": str(r["section"]), "text": str(r["text"]),
            "source": str(r["source"]), "at": str(r["at"]), "private": bool(r["private"]),
            "from_outside": bool(r["from_outside"]), "by": str(r["by"]),
            "created_at": str(r["created_at"]),
            "new": str(r["created_at"]) >= (now - NEW_FOR).isoformat(),
        }

    out = [line(r) for r in lines]
    # A line from their mailbox that a chat also said openly shows once, open.
    said_openly = {(x["section"], title_key(x["text"])) for x in out if not x["private"]}
    # (One the person wrote is never hidden that way: no copy stands in for it.)
    out = [x for x in out if not (x["private"] and x["by"] != "person"
                                  and (x["section"], title_key(x["text"])) in said_openly)]
    # A detail said again changed shows once, as last said.
    # (Not on the company page: every rule there holds until taken off.)
    if int(row["person_id"]) != COMPANY:
        groups = _by_label(out)
        out = [x for x in out if x["section"] != "known" or not _is_replaced(x, out, groups)]
    return {
        "id": int(row["id"]), "title": str(row["title"]), "kind": str(row["kind"]),
        # The company's own page, read by everyone on the team.
        "company": int(row["person_id"]) == COMPANY,
        "stands": str(row["stands"]), "stands_private": bool(row["stands_private"]),
        "stands_at": str(row["stands_at"] or ""),
        "stands_outside": bool(row["stands_outside"]),
        "title_outside": bool(row["title_outside"]),
        # Private while something from their mailbox is on it: a line, where
        # it stands, or its name (a page a mail chat started, until they
        # rename it).
        "private": bool(row["private"]) or (bool(row["stands_private"]) and bool(str(row["stands"])))
        or any(x["private"] for x in out),
        # Its name came from their mailbox: the whole page is theirs alone.
        "name_private": bool(row["private"]),
        "finished": bool(str(row["finished_at"] or "")),
        "created_at": str(row["created_at"]), "updated_at": str(row["updated_at"]),
        "known": [x for x in out if x["section"] == "known"],
        "done": [x for x in out if x["section"] == "done"],
        "new_lines": sum(1 for x in out if x["new"]),
    }


def list_pages(person_id: int, *, db_path: Path | None = None, now: datetime | None = None) -> list[dict[str, Any]]:
    """The person's pages, newest first, each with its lines."""
    current = now or _now()
    try:
        conn = _connect(db_path)
        try:
            rows = conn.execute(
                f"SELECT * FROM {PAGES} WHERE person_id = ? ORDER BY kind = 'you' DESC, updated_at DESC, id DESC",  # noqa: S608
                (person_id,),
            ).fetchall()
            lines = conn.execute(
                f"SELECT * FROM {LINES} WHERE person_id = ? ORDER BY at DESC, id DESC",  # noqa: S608
                (person_id,),
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        logger.warning("topics: couldn't read pages", exc_info=True)
        return []
    by_page: dict[int, list[sqlite3.Row]] = {}
    for r in lines:
        by_page.setdefault(int(r["page_id"]), []).append(r)
    return [_page_out(r, by_page.get(int(r["id"]), []), current) for r in rows]


def with_company(person_id: int, *, db_path: Path | None = None, now: datetime | None = None) -> list[dict[str, Any]]:
    """The person's pages and the company's own page after their You page:
    everything their turns read."""
    own = list_pages(person_id, db_path=db_path, now=now)
    if person_id == COMPANY or not _on_the_team(person_id):
        return own
    company = list_pages(COMPANY, db_path=db_path, now=now)
    you = [p for p in own if p["kind"] == "you"]
    return you + company + [p for p in own if p["kind"] != "you"]


def _on_the_team(person_id: int) -> bool:
    """Whether the person works here (a team member, not archived): a
    contact never reads the company's own page."""
    try:
        from openexecutive.memory.history import can_keep_notes
        from openexecutive.people.store import get_person

        return can_keep_notes(get_person(person_id))
    except Exception:
        return False


def get_page(page_id: int, *, person_id: int, company: bool = False,
             db_path: Path | None = None) -> dict[str, Any] | None:
    """One of the person's pages; with ``company``, the company's own page too."""
    pages = with_company(person_id, db_path=db_path) if company else list_pages(person_id, db_path=db_path)
    return next((p for p in pages if p["id"] == page_id), None)


def _page_text(page: dict[str, Any]) -> str:
    return " ".join([page["title"], page["stands"], *(x["text"] for x in page["known"] + page["done"])])


def pages_for(person_id: int, query: str, *, limit: int = MAX_FOUND, shared: bool = False,
              db_path: Path | None = None) -> list[dict[str, Any]]:
    """Up to ``limit`` of the person's pages that bear on ``query`` (and up
    to ``limit`` more of their private ones), by the
    words in the title (two points each) and on the page, and by meaning
    (``memory.meaning``), best first. ``shared``: only what isn't from their
    mailbox, matched on that alone (``shared_part``)."""
    from openexecutive.memory import meaning
    from openexecutive.memory.lessons import _stems

    pages = with_company(person_id, db_path=db_path)
    if shared:
        pages = shared_pages(pages)
    want = _stems(query)
    if not pages or not want:
        return []
    close = meaning.close_to(query, [f"{p['title']}: {p['stands']}" for p in pages])
    scored: list[tuple[float, str, dict[str, Any]]] = []
    for i, page in enumerate(pages):
        score = 2.0 * len(want & _stems(page["title"])) + len(want & _stems(_page_text(page)))
        sim = close[i] if close is not None else 0.0
        # A page kept from their mailbox keeps the turn theirs once read, so
        # it is never brought in by a loose match.
        close_at = PRIVATE_CLOSE_AT if page["private"] else meaning.CLOSE_AT
        if score or sim >= close_at:
            scored.append((score + max(sim, 0.0), page["updated_at"], page))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    # Up to ``limit`` of each kind, so pages a caller leaves out (private
    # ones, where the turn can't be kept theirs) never crowd out the rest.
    open_ones = [t for t in scored if not t[2]["private"]][:limit]
    private = [t for t in scored if t[2]["private"]][:limit]
    return [p for _, _, p in sorted(open_ones + private, key=lambda t: (t[0], t[1]), reverse=True)]


def shared_part(page: dict[str, Any]) -> dict[str, Any] | None:
    """The page without what came from their mailbox (its private lines,
    and where it stands when a mail chat set it), for a reader that can't
    keep the turn theirs. None when its name came from mail, or nothing is
    left."""
    if not page["private"]:
        return page
    if page["name_private"]:
        return None
    out = dict(page)
    out["known"] = [x for x in page["known"] if not x["private"]]
    out["done"] = [x for x in page["done"] if not x["private"]]
    if page["stands_private"]:
        out["stands"], out["stands_private"], out["stands_outside"] = "", False, False
    out["private"] = False
    if not (out["stands"] or out["known"] or out["done"]):
        return None
    # When the newest change was the part held back (a mail chat writes its
    # lines, where it stands and the page's time at one moment), the page is
    # dated by what is left, so that change doesn't show as when. Any other
    # change (a hand edit, an open chat) keeps the page's own time.
    held = [x["created_at"] for x in page["known"] + page["done"] if x["private"]]
    if page["stands_private"]:
        held.append(page["stands_at"])
    if page["updated_at"] in held:
        out["updated_at"] = max([page["created_at"], *(x["created_at"] for x in out["known"] + out["done"]),
                                 *([page["stands_at"]] if out["stands"] else [])])
    return out


def held_back_matches(page: dict[str, Any], query: str) -> bool:
    """Whether what ``shared_part`` holds back from ``page`` shares a word
    with ``query``."""
    from openexecutive.memory.lessons import _stems

    want = _stems(query)
    hidden = [x["text"] for x in page["known"] + page["done"] if x["private"]]
    if page["stands_private"]:
        hidden.append(page["stands"])
    return bool(want and hidden and want & _stems(" ".join(hidden)))


def shared_pages(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each page's ``shared_part``, the You page first, then newest first by
    what is left on it."""
    kept = [s for p in pages if (s := shared_part(p)) is not None]
    return sorted(kept, key=lambda p: (p["kind"] == "you", str(p["updated_at"])), reverse=True)


def own_projects(person_id: int | None, *, now: datetime | None = None,
                 quiet_too: bool = False, db_path: Path | None = None) -> list[dict[str, Any]]:
    """The person's project pages still in play (changed within
    ``PROJECT_IN_PLAY``, not marked finished), for a read that goes to them alone (their morning
    brief, their weekly review): ``{id, title, updated_at}``, the least
    recently changed first. Only what isn't from their mailbox counts
    (``shared_part``), and a page named from outside text is left out. []
    with pages off, no person, or nothing in play. ``quiet_too`` keeps
    every unfinished project, however long it has been quiet (the weekly
    review's quiet projects). Never raises."""
    if person_id is None or not enabled():
        return []
    try:
        current = now or _now()
        cutoff = "" if quiet_too else (current - PROJECT_IN_PLAY).isoformat()
        pages = [p for p in shared_pages(list_pages(person_id, db_path=db_path, now=current))
                 if p["kind"] == "project" and not p["finished"] and not p["title_outside"]
                 and str(p["updated_at"]) >= cutoff]
    except Exception:  # noqa: BLE001 - the brief goes on without them
        logger.warning("topics: couldn't read project pages", exc_info=True)
        return []
    pages.sort(key=lambda p: (str(p["updated_at"]), p["id"]))
    return [{"id": p["id"], "title": p["title"], "updated_at": p["updated_at"]} for p in pages]


def render_page(page: dict[str, Any], *, outside_ok: bool = True) -> tuple[str, str]:
    """(the page as plain lines, the lines from outside text as plain
    lines). Lines from outside go in the second part, for the caller to wrap
    as untrusted; with ``outside_ok`` False they are left out."""
    from openexecutive.utils.prompt_blocks import no_tags

    # A title the look-back took from outside text is read with that text.
    named = "(named from something read, below)" if page["title_outside"] else page["title"]
    state = "finished project, " if page.get("finished") else ""
    own: list[str] = [f"Topic: {named} ({state}updated {page['updated_at'][:10]})"]
    outside: list[str] = []
    if page["stands"]:
        (outside if page["stands_outside"] else own).append(f"Where it stands: {page['stands']}")
    for line in page["known"]:
        text = f"- {line['text']} ({line['source'] or 'kept'}, {line['at'][:10]})"
        (outside if line["from_outside"] else own).append(text)
    for line in page["done"]:
        text = f"- Did on {line['at'][:10]}: {line['text']}"
        (outside if line["from_outside"] else own).append(text)
    if not outside_ok:
        outside = []
    if outside or (page["title_outside"] and outside_ok):
        outside.insert(0, f"Topic: {page['title']}, lines kept while reading outside text")
    return no_tags("\n".join(own)), no_tags("\n".join(outside))


ANSWERED_PREFIX = "Answered \u201c"


def answers_only(page: dict[str, Any]) -> bool:
    """Whether a page holds nothing but answers to quick questions (the lines
    the look-back keeps for a question it otherwise left alone)."""
    lines = [*page.get("known", []), *page.get("done", [])]
    return (page.get("kind") == "errand" and not str(page.get("stands") or "") and bool(lines)
            and all(str(x["text"]).startswith(ANSWERED_PREFIX) for x in lines))


def index_block(person_id: int | None, session: Any, *, db_path: Path | None = None) -> str:
    """The body of the turn's ``<topics>`` block: the titles of the
    speaker's own pages, newest first, so the Executive knows what memory
    holds before it searches earlier chats. Only on a turn that is theirs
    alone; a page named from their mailbox is left out (recall reads it,
    and keeps the turn theirs). "" when there are none. Never raises."""
    try:
        from openexecutive.memory import replay as chat_replay
        from openexecutive.memory.worked_out import _their_own_turn
        from openexecutive.orchestrator.chat_search_tools import search_person

        if not enabled() or person_id is None or session is None or chat_replay.is_replay(session):
            return ""
        # Only where recall is offered, and on a turn that is theirs alone.
        speaker = search_person(session)
        if speaker is None or speaker.id != person_id or not _their_own_turn(session, person_id):
            return ""
        # Left out: a page named from their mailbox (recall reads it, and
        # keeps the turn theirs) and one named from outside text. A page with
        # only some lines from mail is listed: its title isn't from mail.
        pages = [p for p in with_company(person_id, db_path=db_path)
                 if not p["name_private"] and not p["title_outside"]]
        # A page that only holds answers to quick questions comes after the
        # rest, so a week of one-off questions never pushes a real topic out
        # of the list (recall still reads every page).
        pages = sorted(pages, key=answers_only)[:INDEX_SHOWN]
        if not pages:
            return ""
        from openexecutive.utils.prompt_blocks import no_tags

        lines = [f"- {no_tags(p['title'])}" for p in pages]
        return (
            "Pages you keep for this person, one per topic (titles only, newest first). When their "
            "message touches one, call recall with its title before searching earlier chats.\n"
            + "\n".join(lines)
        )
    except Exception:
        logger.debug("topics: index build failed", exc_info=True)
        return ""
