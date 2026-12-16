# ruff: noqa: F811 - the fixtures are imported from test_links
"""Forgetting what the person asks, everywhere it was kept, and finding the
answer to an earlier ask again (orchestrator/fact_tools.py ``forget_fact``
with ``about``, memory/topics.py ``forget_words``,
memory/session_store.py ``search_past_messages``)."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from openexecutive.memory import facts, session_store, topic_pass, topics
from openexecutive.memory import history as h
from openexecutive.orchestrator import chat_search_tools, fact_tools
from openexecutive.orchestrator.schedule_tools import set_session

from .test_links import NOW, _note, _web, db, roster  # noqa: F401 - fixtures

BEFORE = (NOW - timedelta(minutes=5)).isoformat()
# A turn after the forget, however long the run takes before it.
AFTER = (NOW + timedelta(days=1)).isoformat()


@pytest.fixture(autouse=True)
def plain_words(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # The own-words check has its own tests; these are about what goes.
    monkeypatch.setattr(fact_tools, "words_checked", lambda: False)
    monkeypatch.setattr(topics, "enabled", lambda: True)
    yield


def _forget(person_id: int, **tool_input: Any) -> dict[str, Any]:
    async def go() -> str:
        with set_session(_web(person_id)):
            return await fact_tools.handle_forget_fact(
                {"rationale": "They asked to forget it.", "source_quote": "forget it", **tool_input})

    return json.loads(asyncio.run(go()))


def _keypad_page(person_id: int, at: str = BEFORE) -> int | None:
    return topics.save_update(
        person_id, title="Storage room", kind="errand", stands="Backup keypad code is 4417.",
        known=[{"text": "Keypad backup code: 4417", "source": topic_pass.SAID, "at": at},
               {"text": "Shelves: 6, along the back wall", "source": topic_pass.SAID, "at": at}],
    )


def _lines(person_id: int) -> list[str]:
    return [line["text"] for page in topics.list_pages(person_id) for line in page["known"]]


# --------------------------------------------------------------------------- #
# Forgetting by what it is about
# --------------------------------------------------------------------------- #


def test_forgetting_takes_off_the_notes_lines_and_private_facts_that_hold_it(roster: SimpleNamespace) -> None:
    me = roster.principal
    _keypad_page(me)
    _note(me, "Said the storage room keypad backup code is 4417", "the backup code is 4417", "")
    kept = _note(me, "Promised Dana the samples by Friday", "samples by Friday", "Dana")
    private, _ = facts.record_fact(subject="Storage keypad", statement="Backup keypad code is 4417.",
                                   source_quote="q", private_to_person_id=me)
    out = _forget(me, about="4417")
    assert out["status"] == "ok"
    assert out["forgotten"] == {"notes": 1, "topic_lines": 2, "facts": 1}
    assert "4417" not in json.dumps(out)
    assert _lines(me) == ["Shelves: 6, along the back wall"]
    assert topics.list_pages(me)[0]["stands"] == ""
    assert [n.id for n in h.list_notes(me)] == [kept]
    assert facts.get_fact(private.id).status != "active"  # type: ignore[union-attr]


def test_a_note_with_a_capital_beyond_plain_letters_is_forgotten_too(roster: SimpleNamespace) -> None:
    me = roster.principal
    _note(me, "Said \u00c9mile's gate code is 4417", "\u00c9mile's gate code is 4417", "")
    out = _forget(me, about="\u00c9mile gate")
    assert out["status"] == "ok"
    assert out["forgotten"]["notes"] == 1
    assert h.list_notes(me) == []


def test_an_older_note_past_the_newest_screenful_is_forgotten_too(roster: SimpleNamespace) -> None:
    me = roster.principal
    _note(me, "Said \u00c9mile's gate code is 4417", "\u00c9mile's gate code is 4417", "")
    h.add_notes(me, [h.NewNote("promised", f"Promised box {n} by Friday", f"box {n}", None)
                     for n in range(h.MAX_LIST + 5)],
                source=h.SOURCE_APPROVED_REPLY, channel=h.CHANNEL_EMAIL, conversation_ref="t2",
                counterpart="", subject="", trust="high", occurred_at=NOW)
    assert _forget(me, about="\u00c9mile")["forgotten"]["notes"] == 1


def test_a_short_name_takes_only_whole_words_not_longer_ones(roster: SimpleNamespace) -> None:
    me = roster.principal
    topics.save_update(me, title="Marketing plan", kind="project",
                       known=[{"text": "Market launch in March", "at": BEFORE}])
    topics.save_update(me, title="Mark", kind="person",
                       known=[{"text": "Mark's marks: 3 desks", "at": BEFORE}])
    assert _forget(me, about="Mark")["status"] == "ok"
    assert [p["title"] for p in topics.list_pages(me)] == ["Marketing plan"]
    assert _lines(me) == ["Market launch in March"]
    assert not topics.forgotten_in(me, "the marketing budget", BEFORE)
    assert topics.forgotten_in(me, "Mark's desk", BEFORE)
    assert topics.forgotten_in(me, "two Marks", BEFORE)


def test_a_forget_takes_what_still_waits_to_be_noted(
        roster: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    """Said, then forgotten before the chat went quiet: never noted."""
    from openexecutive.memory import chat_review
    from openexecutive.memory import history_chat as hc

    me = roster.principal
    monkeypatch.setattr(chat_review, "schedule_look_back", lambda *a, **k: None)
    hc._queue(me, text="I'm selling the boat to Sam for 9000.", channel="web", conversation_ref="s-1",
              context="", said_at=NOW, turn_id="t-1")
    hc._queue(me, text="Lunch with Pat on Friday.", channel="web", conversation_ref="s-1",
              context="", said_at=NOW, turn_id="t-2")
    out = _forget(me, about="boat")
    assert out["forgotten"]["notes"] == 1 and "note" not in out
    # Kept as forgotten though one common word: it held something of theirs.
    assert topics.forgotten_in(me, "The boat sale", BEFORE)
    from openexecutive.memory.history import _connect
    from openexecutive.memory.history_schema import WAITING_TABLE

    conn = _connect(None)
    try:
        left = [r[0] for r in conn.execute(f"SELECT text FROM {WAITING_TABLE}")]  # noqa: S608
    finally:
        conn.close()
    # Only the other message is left for the pass to note.
    assert left == ["Lunch with Pat on Friday."]


def test_a_forget_too_broad_leaves_what_waits(roster: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    from openexecutive.memory import chat_review
    from openexecutive.memory import history_chat as hc

    me = roster.principal
    monkeypatch.setattr(chat_review, "schedule_look_back", lambda *a, **k: None)
    monkeypatch.setattr(topics, "FORGET_MAX", 1)
    for i, text in enumerate(["The Acme renewal is due in March.", "Acme wants a new quote."]):
        hc._queue(me, text=text, channel="web", conversation_ref="s-1", context="", said_at=NOW, turn_id=f"t-{i}")
    assert "error" in _forget(me, about="Acme")
    assert len(hc.waiting_about(me, topics.words_of("Acme"))) == 2
    # One short word names nothing: what waits stays too.
    assert hc.waiting_about(me, topics.words_of("due"))
    _forget(me, about="due")
    assert len(hc.waiting_about(me, topics.words_of("Acme"))) == 2


def test_one_common_word_matching_nothing_is_not_kept_as_forgotten(roster: SimpleNamespace) -> None:
    me = roster.principal
    out = _forget(me, about="plan")
    assert out["forgotten"] == {"notes": 0, "topic_lines": 0, "facts": 0} and "isn't kept" in out["note"]
    assert "isn't kept" in _forget(me, about="Plan")["note"]
    assert "isn't kept" in _forget(me, about="My plan")["note"]
    assert not topics.forgotten_in(me, "The launch plan is ready", BEFORE)
    assert _forget(me, about="the Nils")["status"] == "ok"
    assert topics.forgotten_in(me, "Nils called", BEFORE)


def test_a_plural_ask_takes_the_singular_line_and_note(roster: SimpleNamespace) -> None:
    me = roster.principal
    topics.save_update(me, title="Office", kind="place", known=[{"text": "Door code: 4417", "at": BEFORE}])
    _note(me, "Said the door code is 4417", "the door code is 4417", "")
    out = _forget(me, about="my door codes")
    assert out["forgotten"] == {"notes": 1, "topic_lines": 1, "facts": 0}
    assert topics.forgotten_in(me, "The door code is 4417", BEFORE)


def test_a_team_fact_that_holds_it_is_listed_to_forget_by_its_number(roster: SimpleNamespace) -> None:
    team, _ = facts.record_fact(subject="Storage keypad", statement="Backup keypad code is 4417.", source_quote="q")
    out = _forget(roster.principal, about="keypad 4417")
    assert out["team_facts"] == [f"[fact {team.id}]"]
    assert facts.get_fact(team.id).status == "active"  # type: ignore[union-attr]
    assert _forget(roster.principal, fact_id=team.id)["status"] == "ok"


def test_words_that_name_nothing_or_too_much_take_nothing(roster: SimpleNamespace) -> None:
    me = roster.principal
    _keypad_page(me)
    assert "must name it" in _forget(me, about="it")["error"]
    topics.save_update(me, title="Notes", kind="errand",
                       known=[{"text": f"Shelf {n}: boxes", "at": BEFORE} for n in range(30)])
    assert "nothing went" in _forget(me, about="shelf")["error"]
    assert len(_lines(me)) == 32


def test_a_look_back_over_an_earlier_chat_doesnt_write_it_back(roster: SimpleNamespace) -> None:
    me = roster.principal
    assert _forget(me, about="Brightwater")["status"] == "ok"
    topics.save_update(
        me, title="Selling the company", kind="project", stands="Thinking of selling to Brightwater Group.",
        known=[{"text": "Possible buyer: Brightwater Group", "at": BEFORE},
               {"text": "Year-end party: December 19", "at": BEFORE}],
        as_of=BEFORE,
    )
    page = topics.list_pages(me)[0]
    assert page["stands"] == "" and _lines(me) == ["Year-end party: December 19"]
    # Nor in another form of the word.
    topics.save_update(me, title="Selling the company", kind="project",
                       known=[{"text": "Talks with the Brightwaters", "at": BEFORE}])
    assert _lines(me) == ["Year-end party: December 19"]
    # Said again after they asked: kept, it's news.
    topics.save_update(me, title="Selling the company", kind="project",
                       known=[{"text": "Brightwater Group called back", "at": AFTER}])
    assert "Brightwater Group called back" in _lines(me)
    topics.save_update(me, title="Selling the company", kind="project",
                       stands="Brightwater signed a letter of intent.", as_of=AFTER)
    assert topics.list_pages(me)[0]["stands"] == "Brightwater signed a letter of intent."
    # What they asked not to keep isn't kept to hold it back either.
    with topics._connect(None) as conn:
        assert "brightwater" not in json.dumps([tuple(r) for r in conn.execute("SELECT * FROM topic_forgotten")])


def test_a_teammate_forgets_their_own_fact_but_not_the_principals(roster: SimpleNamespace) -> None:
    mine, _ = facts.record_fact(subject="Cousin", statement="Nils is Ben's cousin, visiting in May.",
                                source_quote="q", private_to_person_id=roster.teammate,
                                recorded_by_person_id=roster.teammate)
    theirs, _ = facts.record_fact(subject="Fiscal year", statement="The fiscal year starts July 1.",
                                  source_quote="q", recorded_by_person_id=roster.principal)
    assert _forget(roster.teammate, fact_id=mine.id)["status"] == "ok"
    assert facts.get_fact(mine.id).status != "active"  # type: ignore[union-attr]
    assert _forget(roster.teammate, fact_id=theirs.id)["error"].startswith("refused")
    assert facts.get_fact(theirs.id).status == "active"  # type: ignore[union-attr]


def test_a_teammate_forgets_their_team_fact_until_the_principal_approves_it(roster: SimpleNamespace) -> None:
    def told() -> facts.Fact:
        row, _ = facts.record_fact(subject="Office", statement="The office opens at 8.", source_quote="q",
                                   recorded_by_person_id=roster.teammate, recorded_by_role="teammate")
        return row

    open_fact = told()
    assert _forget(roster.teammate, fact_id=open_fact.id)["status"] == "ok"
    approved = told()
    with facts._conn() as conn:
        conn.execute("UPDATE facts SET approved_at = ? WHERE id = ?", (AFTER, approved.id))
    assert _forget(roster.teammate, fact_id=approved.id)["error"].startswith("refused")
    assert facts.get_fact(approved.id).status == "active"  # type: ignore[union-attr]


def test_forgetting_touches_only_the_speakers_own_memory(roster: SimpleNamespace) -> None:
    _keypad_page(roster.teammate)
    _keypad_page(roster.principal)
    _forget(roster.principal, about="4417")
    assert "Keypad backup code: 4417" in _lines(roster.teammate)
    assert "Keypad backup code: 4417" not in _lines(roster.principal)


def test_a_teammate_is_told_a_company_page_line_is_the_owners_to_take_off(roster: SimpleNamespace) -> None:
    topics.save_update(topics.COMPANY, title=topics.COMPANY_TITLE, kind="company",
                       known=[{"text": "Team lunch budget: $30 a head", "source": topic_pass.SAID, "at": BEFORE}])
    out = _forget(roster.teammate, about="lunch budget")
    assert out["company_page_lines"] == 1 and "owner" in out["company_page"] and "note" not in out
    assert "Team lunch budget: $30 a head" in _lines(topics.COMPANY)
    # The owner takes it off.
    out = _forget(roster.principal, about="lunch budget")
    assert "company_page" not in out and _lines(topics.COMPANY) == []
    # ... and is told a line went from the page the whole team reads.
    assert out["forgotten"]["company_page_lines"] == 1 and out["forgotten"]["topic_lines"] == 0
    assert "whole team" in out["company_page_note"]


# --------------------------------------------------------------------------- #
# Finding what an earlier ask came to
# --------------------------------------------------------------------------- #


def test_a_past_chat_hit_on_the_ask_brings_the_answer_after_it(roster: SimpleNamespace, db: Any) -> None:
    me = roster.principal
    session_store.create_session("old", "Winter blend names", datetime.now(UTC).isoformat(), me)
    session_store.save_message("old", "user", "Give me three short name ideas for our new winter coffee blend.")
    session_store.save_message("old", "assistant", "1. Hearthside Roast 2. First Frost 3. Snowbound Blend")
    session_store.save_message("old", "user", "thanks, the winter blend launches in January")
    hits = session_store.search_past_messages(me, "winter blend", exclude_session_id="now", db_path=db)
    asked = [hit for hit in hits if hit["excerpt"].startswith("Give me")]
    assert asked and asked[0]["answer"] == "1. Hearthside Roast 2. First Frost 3. Snowbound Blend"
    # The last thing they said has no answer after it.
    assert all("answer" not in hit for hit in hits if hit["excerpt"].startswith("thanks"))
    shown = chat_search_tools.render_hits(asked)
    assert "they said: Give me three" in shown and "you answered: 1. Hearthside Roast" in shown
    # A reply they stopped isn't brought as the answer.
    with session_store._get_conn(db) as conn:
        conn.execute("UPDATE chat_messages SET stopped = 1 WHERE session_id = 'old' AND role = 'assistant'")
    again = session_store.search_past_messages(me, "winter blend", exclude_session_id="now", db_path=db)
    assert all("answer" not in hit for hit in again)


def test_past_chat_search_leaves_out_what_they_asked_to_forget(roster: SimpleNamespace) -> None:
    me = roster.principal
    hits = [{"said_at": BEFORE, "excerpt": "What is the storage keypad code?", "answer": "The backup code is 4417."},
            {"said_at": BEFORE, "excerpt": "The keypad code 4417 works", "answer": ""},
            {"said_at": AFTER, "excerpt": "New keypad code 4417 again", "answer": ""}]
    assert _forget(me, about="4417")["status"] == "ok"
    kept = chat_search_tools._without_forgotten(me, hits)
    assert [h["excerpt"] for h in kept] == ["What is the storage keypad code?", "New keypad code 4417 again"]
    assert "answer" not in kept[0]
    titled = [{"said_at": BEFORE, "title": "Storage keypad code 4417", "excerpt": "Where do the shelves go?"}]
    assert chat_search_tools._without_forgotten(me, titled)[0]["title"] == "an earlier chat"


def test_past_chat_search_leaves_out_the_message_that_asked(roster: SimpleNamespace) -> None:
    # The turn is saved when its reply ends, a few seconds after the forget.
    me = roster.principal
    assert _forget(me, about="4417")["status"] == "ok"
    saved = (datetime.now(UTC) + timedelta(seconds=5)).isoformat()
    hits = [{"said_at": saved, "role": "user", "excerpt": "Forget my keypad code 4417, it changed."},
            {"said_at": saved, "role": "assistant", "excerpt": "Done, 4417 is gone."}]
    assert chat_search_tools._without_forgotten(me, hits) == []


def test_the_look_back_is_told_to_keep_what_was_found_and_drop_what_was_forgotten() -> None:
    prompt = topic_pass._SYSTEM
    assert "even for a" in prompt and "quick question" in prompt
    assert "asked you to forget" in prompt


def test_pages_made_before_forgetting_get_its_table(roster: SimpleNamespace) -> None:
    me = roster.principal
    assert _keypad_page(me) is not None
    with topics._connect(None) as conn:
        conn.execute("DROP TABLE topic_forgotten")
        conn.commit()
    assert topics.save_update(me, title="Storage room", kind="errand",
                              known=[{"text": "Light switch by the door", "at": BEFORE}]) is not None
    assert _forget(me, about="4417")["status"] == "ok"
    assert "Keypad backup code: 4417" not in _lines(me)


def test_a_big_page_named_for_it_is_too_broad_to_forget(roster: SimpleNamespace) -> None:
    me = roster.principal
    topics.save_update(me, title="Brightwater launch", kind="project",
                       known=[{"text": f"Launch step {n}", "at": BEFORE} for n in range(topics.FORGET_MAX + 1)])
    out = _forget(me, about="Brightwater")
    assert out.get("status") != "ok" and "nothing went" in json.dumps(out)
    assert len(_lines(me)) >= topics.FORGET_MAX


def test_a_page_named_for_it_goes_and_isnt_made_again(roster: SimpleNamespace) -> None:
    me = roster.principal
    topics.save_update(me, title="Brightwater acquisition", kind="project",
                       known=[{"text": "Year-end party: December 19", "at": BEFORE}])
    assert _forget(me, about="Brightwater")["status"] == "ok"
    assert topics.list_pages(me) == []
    assert topics.save_update(me, title="Brightwater sale", kind="project", stands="Selling it.",
                              known=[{"text": "Board meets Monday", "at": BEFORE}], as_of=BEFORE) is None
    assert topics.list_pages(me) == []
    # Brought up again after the ask: a page again.
    assert topics.save_update(me, title="Brightwater sale", kind="project", stands="Talks restarted.",
                              as_of=AFTER) is not None


def test_the_turn_that_asked_counts_as_before_it(roster: SimpleNamespace) -> None:
    from openexecutive.audit.context import set_turn

    me = roster.principal
    with set_turn(session_id="now", turn_id="t-ask"):
        assert _forget(me, about="4417")["status"] == "ok"
    # The asking turn is kept after its reply, so after the forget; a later
    # turn comes after that.
    asked = (datetime.now(UTC) + timedelta(seconds=30)).isoformat()
    later = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()
    topics.save_update(me, title="Storage room", kind="errand", stands="Backup keypad code is 4417.",
                       known=[{"text": "Keypad backup code: 4417", "at": asked}],
                       as_of=asked, turn_times={"t-early": BEFORE, "t-ask": asked})
    assert _lines(me) == [] and all(p["stands"] == "" for p in topics.list_pages(me))
    # A turn kept at that time that isn't the one that asked came after it.
    topics.save_update(me, title="Storage room", kind="errand",
                       known=[{"text": "New keypad code 4417 set", "at": asked}],
                       as_of=asked, turn_times={"t-other": asked})
    assert "New keypad code 4417 set" in _lines(me)
    # A later look-back that no longer covers the asking turn keeps a later turn.
    topics.save_update(me, title="Storage room", kind="errand", stands="Code 4417 works again.",
                       as_of=later, turn_times={"t-later": later})
    assert topics.list_pages(me)[0]["stands"] == "Code 4417 works again."


def test_past_chat_search_still_leaves_it_out_long_after(roster: SimpleNamespace) -> None:
    me = roster.principal
    assert _forget(me, about="4417")["status"] == "ok"
    with topics._connect(None) as conn:  # asked to forget 400 days ago
        conn.execute("UPDATE topic_forgotten SET at = ?", ((NOW - timedelta(days=400)).isoformat(),))
        conn.commit()
    old = (NOW - timedelta(days=401)).isoformat()
    hits = [{"said_at": old, "excerpt": "The keypad code 4417 works", "answer": ""}]
    assert chat_search_tools._without_forgotten(me, hits) == []


def test_a_look_back_over_turns_from_before_and_after_holds_back_title_and_stands(
    roster: SimpleNamespace,
) -> None:
    me = roster.principal
    assert _forget(me, about="Brightwater")["status"] == "ok"
    times = {"t-1": BEFORE, "t-3": AFTER}
    assert topics.save_update(me, title="Brightwater", kind="project", stands="Offering 2.4M to Brightwater.",
                              as_of=AFTER, turn_times=times) is None
    topics.save_update(me, title="Year-end party", kind="project", stands="Brightwater invited too.",
                       known=[{"text": "Party on December 19", "at": AFTER}], as_of=AFTER, turn_times=times)
    [page] = topics.list_pages(me)
    assert page["title"] == "Year-end party" and page["stands"] == ""


def test_whose_and_which_words_dont_stop_it_matching(roster: SimpleNamespace) -> None:
    me = roster.principal
    _keypad_page(me)
    assert topics.words_of("my keypad code") == ["keypad", "code"]
    assert _forget(me, about="my keypad code")["forgotten"]["topic_lines"] >= 1
    assert _lines(me) == ["Shelves: 6, along the back wall"]


def test_a_line_said_after_the_forget_still_makes_its_page(roster: SimpleNamespace) -> None:
    me = roster.principal
    assert _forget(me, about="Brightwater")["status"] == "ok"
    times = {"t-1": BEFORE, "t-5": AFTER}
    assert topics.save_update(me, title="Brightwater", kind="project", stands="Old offer to Brightwater.",
                              known=[{"text": "Budget: $40k", "at": BEFORE},
                                     {"text": "Brightwater deal closed at $5M", "at": AFTER}],
                              as_of=AFTER, turn_times=times) is not None
    [page] = topics.list_pages(me)
    assert page["stands"] == "" and _lines(me) == ["Brightwater deal closed at $5M"]
