# ruff: noqa: F811 - the fixtures are imported from test_links
"""``recall``: one step that reads every store of memory for the speaker,
offered before ``search_past_chats``, and the meaning match behind it
(orchestrator/recall_tools.py, memory/meaning.py)."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from openexecutive.memory import facts, meaning, worked_out
from openexecutive.memory import history as h
from openexecutive.orchestrator import recall_tools as rt
from openexecutive.orchestrator.chat_search_tools import SEARCH_PAST_CHATS_TOOL
from openexecutive.orchestrator.schedule_tools import set_session
from openexecutive.orchestrator.session import Session

from .test_links import _chat, _dana_everywhere, _note, _web, db, roster  # noqa: F401 - fixtures

_TOPICS = (
    ("house", "home", "christmas", "rental", "check-in", "live"),
    ("december", "dec", "christmas", "holiday"),
    ("launch", "release", "go-live"),
)


def _fake_embed(texts: list[str]) -> list[list[float]]:
    """A stand-in for the embedding model: one axis per topic, plus one so
    no vector is all zeros. Texts on the same topics point the same way."""
    out = []
    for text in texts:
        low = text.lower()
        out.append([*(1.0 if any(w in low for w in words) else 0.0 for words in _TOPICS), 0.2])
    return out


@pytest.fixture
def meaning_on(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("MEMORY_MEANING_MATCH", "true")
    meaning.reset_for_tests(_fake_embed)
    yield
    meaning.reset_for_tests(None)


def _recall(session: Session | None, **tool_input: Any) -> dict[str, Any]:
    async def go() -> str:
        with set_session(session):
            return await rt.handle_recall(tool_input)

    return json.loads(asyncio.run(go()))


# --------------------------------------------------------------------------- #
# One step over every store
# --------------------------------------------------------------------------- #


def test_one_recall_reads_facts_notes_figures_and_links(roster: SimpleNamespace) -> None:
    _dana_everywhere(roster)
    out = _recall(_web(roster.principal), query="Dana Lee", notes=True)
    result = out["result"]
    assert result.startswith("<memory>\nDana Lee (a contact): Head of Buying, Northwind\n")
    assert "signs off on every Northwind order" in result
    assert "Dana Lee order total: $48,200" in result
    assert 'chat "Dana Lee renewal"' in result
    assert "I'll send the price list on Friday" in result and out["notes"] == 1
    assert "search_past_chats" in out["guidance"]


def test_a_name_inside_a_question_still_finds_who_it_is(roster: SimpleNamespace) -> None:
    _dana_everywhere(roster)
    result = _recall(_web(roster.principal), query="where are we with Dana's order")["result"]
    assert "Dana Lee (a contact)" in result and "$48,200" in result


def test_a_question_word_is_not_taken_for_the_start_of_a_name(roster: SimpleNamespace) -> None:
    from openexecutive.people import registry as people_registry
    from openexecutive.people import store as people_store

    people_store.upsert_person(full_name="Hasan Ali", email="hasan@other.example", kind="contact")
    people_store.upsert_person(full_name="Sam Ortiz", email="sam.o@other.example", kind="contact")
    people_registry.invalidate()
    result = _recall(_web(roster.principal), query="Has Sam replied?")["result"]
    assert "Sam Ortiz (a contact)" in result
    assert "Hasan" not in result


def test_a_fact_is_found_by_its_words_without_any_name(roster: SimpleNamespace) -> None:
    facts.record_fact(subject="Christmas house check-in", statement="Check-in is 4 PM on December 23.",
                      source_quote="check-in is 4 PM")
    result = _recall(_web(roster.principal), query="check-in time")["result"]
    assert "Check-in is 4 PM on December 23." in result


def test_nothing_of_anyone_elses_comes_back(roster: SimpleNamespace) -> None:
    _dana_everywhere(roster)
    mine = _recall(_web(roster.principal), query="Dana Lee")["result"]
    for theirs in ("recall on lot 7", "leaving in March", "12%", "Dana Lee complaint"):
        assert theirs not in mine, theirs


def test_notes_come_only_where_the_speaker_keeps_notes(roster: SimpleNamespace) -> None:
    _dana_everywhere(roster)
    h.set_person_settings(roster.principal, by="test", reply_notes=False)
    out = _recall(_web(roster.principal), query="Dana Lee")
    assert "price list on Friday" not in out["result"] and "notes" not in out
    assert "signs off on every" in out["result"]


def test_empty_query_lists_the_newest_notes(roster: SimpleNamespace) -> None:
    _note(roster.principal, "Agreed the venue.", "the venue is fine", "Kim")
    out = _recall(_web(roster.principal), notes=True)
    assert "the venue is fine" in out["result"] and out["notes"] == 1


def test_due_lists_only_notes_with_a_due_date(roster: SimpleNamespace) -> None:
    h.set_person_settings(roster.principal, by="test", reply_notes=True)
    soon = (datetime.now(UTC) + timedelta(days=2)).date().isoformat()
    h.add_notes(roster.principal, [h.NewNote("promised", "Send the deck.", "I'll send the deck", soon),
                                   h.NewNote("shared", "Likes tea.", "I like tea", None)],
                source=h.SOURCE_APPROVED_REPLY, channel=h.CHANNEL_EMAIL, conversation_ref="d1",
                counterpart="Kim", subject="", trust="high", occurred_at=datetime.now(UTC))
    result = _recall(_web(roster.principal), due=True)["result"]
    assert "I'll send the deck" in result and "I like tea" not in result


def test_reading_a_note_keeps_the_conversation_the_speakers(roster: SimpleNamespace) -> None:
    from openexecutive.memory import session_store

    _dana_everywhere(roster)
    _chat("live", roster.principal, "Chat")
    _recall(_web(roster.principal, session_id="live"), query="Dana Lee", notes=True)
    assert session_store.session_mail_private("live") is True


def test_a_recall_that_finds_no_note_leaves_the_turn_as_it_was(roster: SimpleNamespace, meaning_on: None) -> None:
    from openexecutive.delegation.settings import turn_delegation

    facts.record_fact(subject="Product launch", statement="Goes live on January 6.", source_quote="January 6")
    _note(roster.principal, "Agreed the venue.", "the venue is fine", "Kim")
    session = _web(roster.principal)
    out = _recall(session, query="launch date")
    assert "Goes live on January 6." in out["result"] and "notes" not in out
    pinned = turn_delegation(session)
    assert pinned is not None and not pinned.read_mail and not pinned.touched_mail


def test_a_note_close_only_loosely_in_meaning_stays_out(
    roster: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, meaning_on: None
) -> None:
    _note(roster.principal, "Agreed the venue.", "the venue is fine", "Kim")
    monkeypatch.setattr(meaning, "close_to", lambda q, texts: [rt.NOTE_CLOSE_AT - 0.05] * len(texts))
    assert "notes" not in _recall(_web(roster.principal), query="launch date")


def test_nothing_found_points_to_earlier_chats(roster: SimpleNamespace) -> None:
    out = _recall(_web(roster.principal), query="snorkel booking")
    assert out["hits"] == 0 and "search_past_chats" in out["result"]


def test_off_the_speakers_own_private_chat_it_is_not_available(roster: SimpleNamespace) -> None:
    _dana_everywhere(roster)
    out = _recall(_web(roster.principal, shared_chat=True), query="Dana Lee")
    assert out["status"] == "unavailable"


def test_it_is_redacted_and_classified() -> None:
    from openexecutive.audit.redaction import _is_sensitive_tool
    from openexecutive.delegation import lockdown
    from openexecutive.orchestrator import executive as ex

    assert _is_sensitive_tool(rt.RECALL)
    assert rt.RECALL in lockdown.MAIL_TOUCHED_ALLOWED_TOOLS
    assert rt.RECALL in ex._OWN_RECALL_TOOL_NAMES
    assert rt.RECALL in ex.builtin_tool_names()


# --------------------------------------------------------------------------- #
# Memory first
# --------------------------------------------------------------------------- #


def test_earlier_chats_come_after_memory() -> None:
    assert "Check recall first" in SEARCH_PAST_CHATS_TOOL["description"]
    assert "before search_past_chats" in rt.RECALL_TOOL["description"]


# --------------------------------------------------------------------------- #
# Matching by meaning
# --------------------------------------------------------------------------- #


def test_a_fact_is_found_by_meaning(roster: SimpleNamespace, meaning_on: None) -> None:
    facts.record_fact(subject="Christmas rental", statement="We arrive at 4 PM.", source_quote="4 PM")
    result = _recall(_web(roster.principal), query="when do we get into the house in December")["result"]
    assert "We arrive at 4 PM." in result


def test_without_meaning_the_same_question_misses(roster: SimpleNamespace) -> None:
    facts.record_fact(subject="Christmas rental", statement="We arrive at 4 PM.", source_quote="4 PM")
    out = _recall(_web(roster.principal), query="when do we get into the house in December")
    assert out["hits"] == 0


def test_the_facts_block_ranks_by_meaning_too(meaning_on: None) -> None:
    facts.record_fact(subject="Product launch", statement="Goes live on January 6.", source_quote="January 6")
    for i in range(12):
        facts.record_fact(subject=f"Supplier {i}", statement=f"Pays net {30 + i}.", source_quote=f"net {30 + i}")
    block = facts.render_facts_for_prompt(query="when is the release")
    assert "Goes live on January 6." in block
    assert block.index("Goes live") < block.index("Supplier")


def test_a_figure_is_found_by_meaning(roster: SimpleNamespace, meaning_on: None) -> None:
    worked_out.add_figures(
        roster.principal, [worked_out.Figure("Christmas rental total", "$3,400", "the booking email")],
        session_id="s", private=False,
    )
    found = worked_out.figures_for(roster.principal, "what do we pay for the house")
    assert [f["figure"] for f in found] == ["$3,400"]


def test_a_note_is_found_by_meaning_when_words_find_few(roster: SimpleNamespace, meaning_on: None) -> None:
    _note(roster.principal, "Said their starting point is 12 Oak Lane.", "We are starting from where I live",
          "Executive")
    result = _recall(_web(roster.principal), query="home", notes=True)["result"]
    assert "starting from where I live" in result


def test_meaning_off_or_failing_falls_back_to_words(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEMORY_MEANING_MATCH", "false")
    meaning.reset_for_tests(_fake_embed)
    assert meaning.close_to("house", ["home"]) is None

    def broken(texts: list[str]) -> list[list[float]]:
        raise RuntimeError("no model")

    monkeypatch.setenv("MEMORY_MEANING_MATCH", "true")
    meaning.reset_for_tests(broken)
    assert meaning.close_to("house", ["home"]) is None
    meaning.reset_for_tests(None)


def test_each_text_is_embedded_once(meaning_on: None) -> None:
    seen: list[str] = []

    def counting(texts: list[str]) -> list[list[float]]:
        seen.extend(texts)
        return _fake_embed(texts)

    meaning.reset_for_tests(counting)
    scores = meaning.close_to("house", ["home", "launch"])
    assert scores is not None and scores[0] >= meaning.CLOSE_AT > scores[1]
    meaning.close_to("house", ["home", "launch"])
    assert sorted(seen) == ["home", "house", "launch"]


def test_notes_are_counted_and_read_only_when_asked_for(roster: SimpleNamespace) -> None:
    from openexecutive.delegation.settings import turn_delegation
    from openexecutive.memory import session_store

    _note(roster.principal, "Said the launch pricing is $49 a month.", "launch pricing is $49", "Kim")
    _chat("research", roster.principal, "Chat")
    session = _web(roster.principal, session_id="research")
    out = _recall(session, query="launch pricing")
    # A research turn that only touches a note by its words stays as it was.
    assert "$49" not in out["result"] and "notes: true" in out["result"]
    pinned = turn_delegation(session)
    assert pinned is not None and not pinned.read_mail and not pinned.touched_mail
    assert session_store.session_mail_private("research") is False
    out = _recall(session, query="launch pricing", notes=True)
    assert "launch pricing is $49" in out["result"]
    assert session_store.session_mail_private("research") is True


def test_a_month_or_an_opening_word_is_not_taken_for_a_name(roster: SimpleNamespace) -> None:
    from openexecutive.people import registry as people_registry
    from openexecutive.people import store as people_store

    people_store.upsert_person(full_name="Will Ortiz", email="will@ortiz.example", kind="contact")
    people_store.upsert_person(full_name="May Chen", email="may@chen.example", kind="contact")
    people_registry.invalidate()
    session = _web(roster.principal)
    assert "Will Ortiz" not in _recall(session, query="Will the deal close")["result"]
    assert "May Chen" not in _recall(session, query="launch in May")["result"]
    assert "Will Ortiz" in _recall(session, query="Will's order")["result"]


def test_facts_keep_the_order_they_bear_on_the_query(roster: SimpleNamespace, meaning_on: None) -> None:
    facts.record_fact(subject="Office", statement="The office launch party is in the lobby.", source_quote="lobby")
    facts.record_fact(subject="Launch date", statement="The launch goes live on January 6.", source_quote="Jan 6")
    result = _recall(_web(roster.principal), query="launch date release")["result"]
    assert result.index("January 6") < result.index("lobby")


def test_a_cold_cache_is_warmed_in_the_background_and_the_turn_uses_words(
        monkeypatch: pytest.MonkeyPatch, meaning_on: None) -> None:
    import threading

    calls: list[int] = []
    started = threading.Event()
    release = threading.Event()

    def slow(texts: list[str]) -> list[list[float]]:
        calls.append(len(texts))
        started.set()
        release.wait(5)
        return _fake_embed(texts)

    meaning.reset_for_tests(slow)
    rows = [f"row {i} about the house" for i in range(meaning._COLD_MAX + 10)]
    assert meaning.close_to("house", rows) is None
    assert started.wait(5)
    # Another turn while it warms doesn't start a second warm-up.
    assert meaning.close_to("house", rows) is None
    release.set()
    for _ in range(100):
        if not meaning._warming:
            break
        threading.Event().wait(0.05)
    scores = meaning.close_to("house", rows)
    assert scores is not None and len(scores) == len(rows)
    assert sum(calls) == len(rows) + 1


def test_a_model_that_fails_when_run_switches_to_words_for_good(meaning_on: None) -> None:
    tries: list[int] = []

    def broken(texts: list[str]) -> list[list[float]]:
        tries.append(1)
        raise OSError("no network to fetch the model")

    meaning.reset_for_tests(broken)
    assert meaning.close_to("house", ["home"]) is None
    assert meaning.close_to("house", ["home"]) is None
    assert len(tries) == 1


def test_a_mail_private_chats_documents_stay_out_unless_notes_are_read(roster: SimpleNamespace) -> None:
    from openexecutive.memory import links, session_store

    _dana_everywhere(roster)
    _chat("mailchat", roster.principal, "Dana Lee term sheet", sources={"sources": [
        {"kind": "document", "title": "Term sheet v3.pdf", "url": None}]})
    session_store.mark_mail_private("mailchat", roster.principal, history_len=0)
    links.ensure_fresh()
    result = _recall(_web(roster.principal), query="Dana Lee")["result"]
    assert "Renewal terms.docx" in result
    assert "Term sheet v3.pdf" not in result and "Dana Lee term sheet" not in result
    result = _recall(_web(roster.principal, session_id="other"), query="Dana Lee", notes=True)["result"]
    assert "Term sheet v3.pdf" in result
