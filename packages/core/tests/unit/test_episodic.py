"""Unit tests for episodic memory CRUD helpers."""
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from openexecutive.memory.episodic import (
    delete_advice,
    delete_decision,
    delete_initiative,
    get_advice,
    get_decision,
    get_initiative,
    get_recent_advice,
    initialize_db,
    list_advice,
    list_decisions,
    list_initiatives,
    store_advice,
    store_decision,
    store_initiative,
    update_advice,
    update_decision,
    update_initiative,
)


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    db_path = tmp_path / "episodic.db"
    initialize_db(db_path)
    return db_path


@pytest.fixture(autouse=True)
def _no_audit_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep audit rows out of the default `./episodic_memory.db`: the audit
    logger targets it regardless of the `db_path` a test passes (the
    audit-log pollution trap in CLAUDE.md)."""
    monkeypatch.setattr(
        "openexecutive.audit.log_event", lambda *a, **kw: None, raising=False
    )


def test_decision_update_and_delete(db: Path) -> None:
    store_decision("strategy", "Expand to EU", rationale="Larger market", db_path=db)
    items = list_decisions(db_path=db)
    assert len(items) == 1
    decision_id = items[0].id
    assert decision_id is not None

    assert items[0].summary == "Expand to EU Larger market"

    assert update_decision(decision_id, outcome="approved", db_path=db) is True
    ok = update_decision(decision_id, summary="Expand to Germany only", db_path=db)
    assert ok is True
    # An edit replaces the fact, keeping it a decision with its outcome.
    [refreshed] = list_decisions(db_path=db)
    assert refreshed.id != decision_id
    assert refreshed.summary == "Expand to Germany only"
    assert refreshed.outcome == "approved"
    assert get_decision(decision_id, db_path=db) is None

    assert delete_decision(refreshed.id, db_path=db) is True
    assert list_decisions(db_path=db) == []


def test_decisions_that_only_start_alike_stay_apart(db: Path) -> None:
    from openexecutive.memory import facts

    facts.record_fact(subject="We're going with the Q1 hire", statement="The Q1 hire is a backend role.",
                      source_quote="", db_path=db)
    store_decision("people", "We're going with the Q1 hire. Backend engineer.", db_path=db)
    store_decision("people", "We're going with the Q1 hire. Designer, not engineer.", db_path=db)
    assert len(list_decisions(db_path=db)) == 2
    assert len(facts.list_facts(db_path=db)) == 3, "a plain fact that shares the first sentence stays"
    store_decision("people", "We're going with the Q1 hire. Designer, not engineer.", db_path=db)
    assert len(list_decisions(db_path=db)) == 2


def test_initiative_update_bumps_timestamp(db: Path) -> None:
    store_initiative("Hire CFO", "active", "Find a CFO by Q2", db_path=db)
    [initiative] = list_initiatives(db_path=db)
    assert initiative.id is not None
    initial_updated = initiative.updated_at

    ok = update_initiative(initiative.id, status="completed", db_path=db)
    assert ok is True
    refreshed = get_initiative(initiative.id, db_path=db)
    assert refreshed is not None
    assert refreshed.status == "completed"
    assert refreshed.updated_at >= initial_updated


def test_advice_crud(db: Path) -> None:
    store_advice("finance", "Should we raise?", "Yes, raise in Q3.", db_path=db)
    [advice] = list_advice(db_path=db)
    assert advice.id is not None

    ok = update_advice(advice.id, advice_summary="Raise in Q4 instead.", db_path=db)
    assert ok is True
    refreshed = get_advice(advice.id, db_path=db)
    assert refreshed is not None
    assert refreshed.advice_summary == "Raise in Q4 instead."

    assert delete_advice(advice.id, db_path=db) is True
    assert list_advice(db_path=db) == []


def _backdate_advice(db: Path, advice_id: int, days_ago: int) -> None:
    ts = (datetime.now(UTC) - timedelta(days=days_ago)).isoformat()
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE advice_given SET timestamp = ? WHERE id = ?", (ts, advice_id))


def test_advice_dedup_within_seven_days(db: Path) -> None:
    """Re-storing the same advice (domain + advice_summary prefix) within 7d should be a no-op."""
    store_advice("finance", "Should we raise?", "Yes, raise a Series A in Q3.", db_path=db)
    store_advice("finance", "Different question phrasing?", "Yes, raise a Series A in Q3.", db_path=db)
    assert len(list_advice(db_path=db)) == 1

    # Different domain → not a dup.
    store_advice("strategy", "Should we raise?", "Yes, raise a Series A in Q3.", db_path=db)
    assert len(list_advice(db_path=db)) == 2

    # Different advice_summary → not a dup.
    store_advice("finance", "Should we raise?", "No, focus on revenue first.", db_path=db)
    assert len(list_advice(db_path=db)) == 3


def test_advice_dedup_boundary_six_vs_eight_days(db: Path) -> None:
    """Advice dedup also uses a 7d window."""
    store_advice("finance", "Q1", "Raise now.", db_path=db)
    first_id = list_advice(db_path=db)[0].id
    assert first_id is not None

    _backdate_advice(db, first_id, days_ago=6)
    store_advice("finance", "Q1", "Raise now.", db_path=db)
    assert len(list_advice(db_path=db)) == 1

    _backdate_advice(db, first_id, days_ago=8)
    store_advice("finance", "Q1", "Raise now.", db_path=db)
    assert len(list_advice(db_path=db)) == 2


def test_missing_id_returns_false(db: Path) -> None:
    assert update_decision(99999, summary="nope", db_path=db) is False
    assert update_initiative(99999, status="completed", db_path=db) is False
    assert update_advice(99999, advice_summary="nope", db_path=db) is False
    assert delete_decision(99999, db_path=db) is False
    assert delete_initiative(99999, db_path=db) is False
    assert delete_advice(99999, db_path=db) is False
    assert get_decision(99999, db_path=db) is None
    assert get_initiative(99999, db_path=db) is None
    assert get_advice(99999, db_path=db) is None


# --------------------------------------------------------------------------- #
# Session-scoped episodic context (Phase 5)
# --------------------------------------------------------------------------- #

def test_store_decision_persists_session_id(db: Path) -> None:
    store_decision("finance", "Extend runway", session_id="discord:thread:111", db_path=db)
    items = list_decisions(db_path=db)
    assert len(items) == 1
    assert items[0].session_id == "discord:thread:111"


def test_store_advice_persists_session_id(db: Path) -> None:
    store_advice("hr", "hiring freeze", "Pause all non-critical hiring", session_id="telegram:42", db_path=db)
    items = list_advice(db_path=db)
    assert len(items) == 1
    assert items[0].session_id == "telegram:42"


def test_get_recent_advice_scoped_excludes_other_sessions(db: Path) -> None:
    store_advice("hr", "q1", "Prioritise culture", session_id="discord:thread:A", db_path=db)
    store_advice("legal", "q2", "Consult lawyer", session_id="discord:thread:B", db_path=db)

    scoped = get_recent_advice(db_path=db, session_id="discord:thread:A")
    assert len(scoped) == 1
    assert scoped[0].domain == "hr"


def test_dedup_still_works_within_same_session(db: Path) -> None:
    """Dedup should still prevent the same decision from being stored twice in
    the same session within 7 days."""
    store_decision("finance", "Cut costs", session_id="discord:thread:A", db_path=db)
    store_decision("finance", "Cut costs", session_id="discord:thread:A", db_path=db)

    all_items = list_decisions(db_path=db)
    assert len(all_items) == 1


def test_initialize_db_migration_idempotent(db: Path) -> None:
    """Calling initialize_db a second time on an existing DB must not fail —
    the PRAGMA-guarded ALTERs are no-ops when the column already exists."""
    initialize_db(db)  # second call — should not raise
    # Verify session_id column exists on both tables
    conn = sqlite3.connect(str(db))
    try:
        decisions_cols = {row[1] for row in conn.execute("PRAGMA table_info(decisions)")}
        advice_cols = {row[1] for row in conn.execute("PRAGMA table_info(advice_given)")}
    finally:
        conn.close()
    assert "session_id" in decisions_cols
    assert "session_id" in advice_cols


def test_is_valid_user_commitment_accepts_real_declarative_quote() -> None:
    from openexecutive.memory.episodic import _is_valid_user_commitment

    user = "OK, we're going with fixed POC over hourly for the first $30K deal."
    assert _is_valid_user_commitment("we're going with fixed POC", user) is True
    # Case + whitespace normalization tolerates light formatting drift.
    assert _is_valid_user_commitment("  We're Going With Fixed POC  ", user) is True


def test_is_valid_user_commitment_rejects_questions() -> None:
    """The dominant failure mode: LLM quotes the user's own question and
    pretends it's a commitment. The validator must reject quotes ending in '?'.
    """
    from openexecutive.memory.episodic import _is_valid_user_commitment

    user = "Should we scope the first $30K deal as fixed POC or hourly engagement?"
    # The exact user question — verbatim from msg, but it's a question.
    assert _is_valid_user_commitment(
        "Should we scope the first $30K deal as fixed POC or hourly engagement?",
        user,
    ) is False


def test_is_valid_user_commitment_rejects_quote_not_in_user_message() -> None:
    """Catch the LLM hallucinating a 'user said X' line. If the quote isn't
    in the user message, drop the item even if it reads plausibly.
    """
    from openexecutive.memory.episodic import _is_valid_user_commitment

    user = "Should we go with fixed POC?"
    # Plausible-sounding commitment, but the user never said it.
    assert _is_valid_user_commitment(
        "we're going with fixed POC",
        user,
    ) is False


def test_is_valid_user_commitment_rejects_empty_and_whitespace() -> None:
    from openexecutive.memory.episodic import _is_valid_user_commitment

    user = "we're shipping the rebrand on Friday"
    assert _is_valid_user_commitment("", user) is False
    assert _is_valid_user_commitment("   ", user) is False
    assert _is_valid_user_commitment("\n\t  \n", user) is False


def test_is_valid_user_commitment_handles_smart_quotes() -> None:
    """iOS / macOS auto-substitute straight apostrophes with U+2019. The LLM
    emits ASCII straight quotes. Without folding, every iPhone-typed "We're
    going with X" commitment is silently dropped — the validator must
    bridge that gap or it becomes invisibly Apple-hostile.
    """
    from openexecutive.memory.episodic import _is_valid_user_commitment

    # User typed on iPhone (curly), LLM quoted ASCII straight — must match.
    user_curly = "OK, we’re going with fixed POC."
    quote_ascii = "we're going with fixed POC"
    assert _is_valid_user_commitment(quote_ascii, user_curly) is True

    # And the reverse direction (LLM somehow quoted curly, user ASCII).
    user_ascii = "OK, we're going with fixed POC."
    quote_curly = "we’re going with fixed POC"
    assert _is_valid_user_commitment(quote_curly, user_ascii) is True


def test_is_valid_user_commitment_rejects_substring_inside_user_question() -> None:
    """The original PR #228 design rejected only quotes that themselves ended
    in '?'. Reviewer pointed out the obvious adjacent failure: the LLM lifts
    a fragment of a user's question that doesn't itself end in '?'. The
    validator must scan forward in the user message and reject when the
    next sentence terminator is '?'.
    """
    from openexecutive.memory.episodic import _is_valid_user_commitment

    # User asked a question; LLM tries to lift a fragment as a commitment.
    assert _is_valid_user_commitment(
        "killing project X",
        "Should we be killing project X or pivoting?",
    ) is False

    # Same shape as the May 27 incident's adjacent failure mode.
    assert _is_valid_user_commitment(
        "scope the first $30K deal as fixed POC",
        "Should we scope the first $30K deal as fixed POC or hourly engagement?",
    ) is False


def test_is_valid_user_commitment_accepts_when_terminator_is_period_then_question() -> None:
    """A turn that COMMITS in the first sentence and ASKS in the second is
    fine: 'We're killing X. Should we tell investors?' The quote 'killing X'
    sits inside a sentence terminated by '.', not '?'. Don't over-reject.
    """
    from openexecutive.memory.episodic import _is_valid_user_commitment

    assert _is_valid_user_commitment(
        "killing X",
        "We're killing X. Should we tell investors?",
    ) is True


def test_is_valid_user_commitment_accepts_quote_at_end_of_message_with_no_terminator() -> None:
    """A bare declarative without trailing punctuation should still pass —
    running off the end of the message without finding any terminator is
    a valid accepting condition.
    """
    from openexecutive.memory.episodic import _is_valid_user_commitment

    assert _is_valid_user_commitment(
        "we're going with fixed POC",
        "we're going with fixed POC",
    ) is True


def test_is_valid_user_commitment_rejects_embedded_question_mark() -> None:
    """A quote that itself contains a '?' anywhere isn't a clean commitment,
    even if it doesn't END with one. Cheap defensive check.
    """
    from openexecutive.memory.episodic import _is_valid_user_commitment

    user = "Hmm? OK we're going with X."
    # Quote contains '?' in the middle — reject.
    assert _is_valid_user_commitment("Hmm? OK we're going with X", user) is False


def test_is_valid_user_commitment_accepts_later_occurrence_after_self_correction() -> None:
    """User self-corrects in the same turn: asks the question, then commits.
    The FIRST occurrence of the quote sits inside the question; the SECOND
    occurrence is a real declarative commitment. The validator must walk
    occurrences and accept on the second one.

    Without this, a very common shape ("Should we kill X? Yes, kill X.")
    silently loses the commitment.
    """
    from openexecutive.memory.episodic import _is_valid_user_commitment

    assert _is_valid_user_commitment(
        "kill X",
        "Should we kill X? Yes, kill X.",
    ) is True

    # And the inverse — only the question occurrence — still rejects.
    assert _is_valid_user_commitment(
        "kill X",
        "Should we kill X or not?",
    ) is False


def test_is_valid_user_commitment_treats_newline_as_sentence_terminator() -> None:
    """A bare newline between a commitment and a follow-up question — common
    in chat, where users press Return instead of typing a period — must be
    treated as an accepting sentence boundary. Without this, the scanner
    walks across the newline and rejects on the trailing question mark.
    """
    from openexecutive.memory.episodic import _is_valid_user_commitment

    assert _is_valid_user_commitment(
        "killing X",
        "we are killing X\nShould we tell investors?",
    ) is True

    # Multiple newlines — same outcome.
    assert _is_valid_user_commitment(
        "going with fixed POC",
        "OK, going with fixed POC\n\nShould we do a midpoint demo?",
    ) is True

