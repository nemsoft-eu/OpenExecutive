"""Working a date or a sum out in code (memory.reckon), and keeping a fact
worked out from the person's words (remember_fact's worked_out)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from openexecutive.memory import facts, reckon
from openexecutive.orchestrator import fact_tools

from .test_facts import _call, principal  # noqa: F401 - fixtures

# A Sunday, at noon UTC (still Sunday in the Americas).
SUNDAY = datetime(2026, 12, 6, 17, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _utc(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("openexecutive.memory.workspace_settings.get_user_timezone", lambda: UTC)


@pytest.mark.parametrize(
    ("said", "day"),
    [
        ("three weeks from today", date(2026, 12, 27)),
        ("The tax review starts three weeks from today.", date(2026, 12, 27)),
        ("in 10 days", date(2026, 12, 16)),
        ("10 days from now", date(2026, 12, 16)),
        ("a week ago", date(2026, 11, 29)),
        ("in two months", date(2027, 2, 6)),
        ("next Sunday", date(2026, 12, 13)),
        ("this Sunday", date(2026, 12, 6)),
        ("tomorrow", date(2026, 12, 7)),
        ("twenty-one days from now", date(2026, 12, 27)),
        ("twenty five days from today", date(2026, 12, 31)),
        ("in thirty one days", date(2027, 1, 6)),
        ("forty-one days from now", date(2027, 1, 16)),
        ("seventeen days from today", date(2026, 12, 23)),
    ],
)
def test_a_time_they_named_works_out_to_its_date(said: str, day: date) -> None:
    assert reckon.resolve_when(said, SUNDAY) == day


@pytest.mark.parametrize("said", ["it took 3 weeks", "soon", "the 3rd", "today or tomorrow", "a hundred and one days from now",
                                  "next week", "next month", "Friday next week", "the 15th of next month",
                                  "by the end of next month", "in a few days", "a couple of weeks from now", "in a couple days", "the deposit is due 5 days later",
                                  "half a week from now", "two to three weeks from now", "one or two days from now",
                                  "in a week or two", "in 2-3 weeks", "2 or 3 days from now", "in a week or so",
                                  "eighteen hundred days from today", "1000 days from today", "a few days from today",
                                  "a hundred days from tomorrow",
                                  "2.5 weeks from today", "1,5 weeks from now"])
def test_a_length_or_a_vague_time_works_out_to_nothing(said: str) -> None:
    assert reckon.resolve_when(said, SUNDAY) is None


@pytest.mark.parametrize("said", ["three weeks and two days from today", "in 1 week and 2 days",
                                  "in 2 weeks plus 3 days", "in a week and a half", "2 weeks, 3 days from now"])
def test_one_piece_of_a_longer_length_works_out_to_nothing(said: str) -> None:
    assert reckon.resolve_when(said, SUNDAY) is None
    assert reckon.dates_in(f"The review is {said}.", SUNDAY) == []


def test_next_weekday_later_this_week_names_no_one_day() -> None:
    thursday = datetime(2026, 12, 10, 12, tzinfo=UTC)
    assert reckon.resolve_when("next Friday", thursday) is None
    assert reckon.resolve_when("this Friday", thursday) == date(2026, 12, 11)
    assert reckon.resolve_when("next Tuesday", thursday) == date(2026, 12, 15)
    assert reckon.resolve_when("next Thursday", thursday) == date(2026, 12, 17)
    # "This Monday" said once Monday has gone may be the one past or the next.
    wednesday = datetime(2026, 12, 9, 12, tzinfo=UTC)
    assert reckon.resolve_when("this Monday", wednesday) is None
    assert reckon.resolve_when("this Friday", wednesday) == date(2026, 12, 11)
    assert reckon.resolve_when("coming Monday", wednesday) == date(2026, 12, 14)
    # Said on a Sunday, the start of the week for many: no one day either.
    assert reckon.resolve_when("next Friday", SUNDAY) is None
    assert reckon.resolve_when("next Monday", SUNDAY) is None
    assert reckon.resolve_when("this Friday", SUNDAY) == date(2026, 12, 11)
    # A weekday counted from that may be either of two days, a day counted
    # back from, or one of two times, names no one day.
    saturday = datetime(2026, 12, 5, 12, tzinfo=UTC)
    for said in ("two weeks from this Friday", "3 days before next Monday"):
        assert reckon.resolve_when(said, saturday) is None, said
    assert reckon.resolve_when("next friday and tomorrow", SUNDAY) is None


def test_a_length_counted_from_a_weekday_is_counted_from_that_day() -> None:
    # Said on Sunday 6 December: this Friday is the 11th.
    assert reckon.resolve_when("two weeks from this Friday", SUNDAY) == date(2026, 12, 25)
    assert reckon.dates_in("The audit starts two weeks from this Friday.", SUNDAY) == [date(2026, 12, 25)]
    assert reckon.resolve_when("10 days after this Friday", SUNDAY) == date(2026, 12, 21)
    assert reckon.resolve_when("a week from coming Monday", SUNDAY) == date(2026, 12, 14)
    assert reckon.named_in("two weeks from this Friday", "It starts two weeks from this Friday.")
    # "Next Friday" counted from is read as "next Friday" is.
    saturday = datetime(2026, 12, 5, 12, tzinfo=UTC)
    assert reckon.resolve_when("a week from next Friday", saturday) == date(2026, 12, 18)
    assert reckon.resolve_when("two weeks from next Friday", SUNDAY) is None
    # A bare weekday said on that weekday may be today or a week on, and a
    # length read two ways names no one day.
    assert reckon.resolve_when("two weeks from Friday", datetime(2026, 12, 11, 12, tzinfo=UTC)) is None
    assert reckon.dates_in("in two weeks from Friday", SUNDAY) == []
    assert reckon.resolve_when("in two weeks, from friday", SUNDAY) is None
    assert reckon.resolve_when("two weeks out from this friday", SUNDAY) is None
    assert reckon.resolve_when("a week from this coming friday", SUNDAY) is None
    # A later clause that only mentions a Friday leaves the length alone.
    for said in ("in two weeks, after friday's offsite we decide", "we decide in two weeks after friday's vote"):
        assert reckon.resolve_when(said, SUNDAY) == date(2026, 12, 20), said
    assert reckon.dates_in("two days after this Friday's launch", SUNDAY) == []
    assert reckon.dates_in("the audit starts two weeks from friday next week", SUNDAY) == []
    # Words after it that don't say which Friday leave it this week's.
    assert reckon.dates_in("two weeks from this Friday, so book the room", SUNDAY) == [date(2026, 12, 25)]
    assert reckon.dates_in("Two weeks from this Friday may be too late", SUNDAY) == [date(2026, 12, 25)]
    assert reckon.dates_in("three weeks after this friday the team meets", SUNDAY) == [date(2027, 1, 1)]
    # A bare weekday may be the one just past: no one day.
    monday = datetime(2026, 12, 7, 12, tzinfo=UTC)
    for said in ("the offer expired two days after friday", "we shipped it a week after friday",
                 "two weeks from Friday"):
        assert reckon.dates_in(said, monday) == [], said
    # A weekday said beside it that the date doesn't fall on.
    for said in ("the monday two weeks from this friday", "two weeks from friday, a monday"):
        assert reckon.dates_in(said, SUNDAY) == [], said
    # A Monday already gone, a length that isn't one, or a range: no one day.
    wednesday = datetime(2026, 12, 9, 12, tzinfo=UTC)
    for said in ("two weeks from this Monday", "two weeks from Monday"):
        assert reckon.resolve_when(said, wednesday) is None, said
    for said in ("two to three weeks from this Friday", "a week and two days from this Friday",
                 "a hundred and one days from this Friday", "two weeks from this Friday or so",
                 "a week from this friday or two", "two weeks from this friday and two days",
                 "two weeks from this Friday or Saturday", "two weeks from this Friday the 18th",
                 "two weeks from this Friday, December 18", "two weeks from this friday week",
                 "two weeks from this Friday or next", "two weeks from this friday, or saturday",
                 "two weeks from this friday next week", "two weeks from this friday after next",
                 "two weeks from this friday of next week", "two weeks from this friday of the following week",
                 "two weeks from this friday/saturday", "two weeks from this friday & saturday",
                 "two weeks from this friday and saturday", "two weeks from this friday through monday",
                 "two weeks from this friday thru monday", "two weeks from this friday until monday"):
        assert reckon.resolve_when(said, SUNDAY) is None, said


def test_a_small_or_negative_figure_is_shown_as_it_is() -> None:
    assert reckon.figure(0.003) == "0.003" and reckon.figure(-0.0000001) == "0"
    assert reckon.figure(10 / 3) == "3.33"


def test_the_month_end_is_kept_inside_the_month() -> None:
    assert reckon.resolve_when("in one month", datetime(2027, 1, 31, 12, tzinfo=UTC)) == date(2027, 2, 28)


@pytest.mark.parametrize(
    ("expr", "value"),
    [("25 * 8", 200.0), ("2,400 / 2", 1200.0), ("(30 - 25) x 8", 40.0), ("25 × 8", 200.0), ("10 / 3", 10 / 3),
     ("3 / 1000", 0.003)],
)
def test_a_sum_is_done_in_code(expr: str, value: float) -> None:
    done = reckon.calculate(expr)
    assert done is not None and done[0] == value


@pytest.mark.parametrize("expr", ["__import__('os')", "2 ** 64", "1 / 0", "abs(-2)", "", "25,5 * 2", "1,23 + 4"])
def test_anything_but_a_plain_sum_is_refused(expr: str) -> None:
    assert reckon.calculate(expr) is None


def test_a_date_worked_out_from_their_words_is_kept_marked(
    principal: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    said = "The tax review starts three weeks from today."
    principal.turn_delegation.speaker_text = said
    monkeypatch.setattr(fact_tools, "datetime", SimpleNamespace(now=lambda tz=None: SUNDAY))
    refused = _call(fact_tools.handle_remember_fact, subject="Tax review", source_quote=said,
                    statement="The tax review starts Sunday 27 December 2026.")
    assert "worked_out" in refused["error"]
    wrong = _call(fact_tools.handle_remember_fact, subject="Tax review", source_quote=said,
                  statement="The tax review starts Sunday 20 December 2026.",
                  worked_out=[{"when": "three weeks from today"}])
    assert "Sunday 27 December 2026" in wrong["error"]
    out = _call(fact_tools.handle_remember_fact, subject="Tax review", source_quote=said,
                statement="The tax review starts Sunday 27 December 2026.",
                worked_out=[{"when": "three weeks from today"}])
    assert out["status"] == "ok", out
    # The right date with the wrong weekday: refused, with the right one.
    misdated = _call(fact_tools.handle_remember_fact, subject="Tax review 2", source_quote=said,
                     statement="The tax review starts Monday 27 December 2026.",
                     worked_out=[{"when": "three weeks from today"}])
    assert "Sunday 27 December 2026" in misdated["error"] and "Monday" in misdated["error"]
    [kept] = [f for f in facts.list_facts(limit=10) if f.subject == "Tax review"]
    assert "27 December 2026" in kept.statement and "worked out" in kept.statement
    assert "three weeks from today, said 06 Dec 2026" in kept.statement



def test_a_worked_out_time_must_be_a_whole_one_they_named(
    principal: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    said = "The lease review is 13 weeks from today, and the inspection is the day after tomorrow."
    principal.turn_delegation.speaker_text = said
    monkeypatch.setattr(fact_tools, "datetime", SimpleNamespace(now=lambda tz=None: SUNDAY))
    for part in ("3 weeks from today", "tomorrow"):
        out = _call(fact_tools.handle_remember_fact, subject="Lease review", source_quote=said,
                    statement="The lease review is on Sunday 27 December 2026.", worked_out=[{"when": part}])
        assert "whole time" in out["error"], part
    out = _call(fact_tools.handle_remember_fact, subject="Lease review", source_quote=said,
                statement="The lease review is on Sunday 7 March 2027.", worked_out=[{"when": "13 weeks from today"}])
    assert out["status"] == "ok", out
    assert not reckon.named_in("tomorrow", said) and reckon.named_in("day after tomorrow", said)


def test_next_weekday_said_on_saturday_is_kept_through_worked_out(
    principal: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    said = "The report is due next friday please."
    saturday = datetime(2026, 12, 5, 12, tzinfo=UTC)
    principal.turn_delegation.speaker_text = said
    monkeypatch.setattr(fact_tools, "datetime", SimpleNamespace(now=lambda tz=None: saturday))
    # Which words name a time doesn't depend on the day it is checked.
    for phrase in ("next friday", "next tuesday", "next monday"):
        assert reckon.named_in(phrase, f"due {phrase} please"), phrase
    out = _call(fact_tools.handle_remember_fact, subject="Report", source_quote=said,
                statement="The report is due Friday 11 December 2026.", worked_out=[{"when": "next friday"}])
    assert out["status"] == "ok", out


def test_a_weekday_said_beside_a_time_must_be_the_day_it_falls_on(
    principal: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    # Three weeks from Sunday 6 Dec 2026 is Sunday 27 Dec.
    assert reckon.resolve_when("Friday 3 weeks from today", SUNDAY) is None
    assert reckon.resolve_when("Sunday 3 weeks from today", SUNDAY) == date(2026, 12, 27)
    assert reckon.resolve_when("tomorrow, Tuesday", SUNDAY) is None
    assert reckon.resolve_when("tomorrow, Monday", SUNDAY) == date(2026, 12, 7)
    # A weekday in another sentence is not beside it.
    assert reckon.dates_in("Lunch on Friday. The review is three weeks from today.", SUNDAY) == [date(2026, 12, 27)]
    said = "The audit is the Friday three weeks from today."
    principal.turn_delegation.speaker_text = said
    monkeypatch.setattr(fact_tools, "datetime", SimpleNamespace(now=lambda tz=None: SUNDAY))
    out = _call(fact_tools.handle_remember_fact, subject="Audit", source_quote=said,
                statement="The audit is on Sunday 27 December 2026.", worked_out=[{"when": "three weeks from today"}])
    assert "different weekday" in out["error"]


def test_a_worked_out_item_takes_one_of_when_or_sum(
    principal: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    said = "The tax review starts three weeks from today, 25 people at 8 hours each."
    principal.turn_delegation.speaker_text = said
    monkeypatch.setattr(fact_tools, "datetime", SimpleNamespace(now=lambda tz=None: SUNDAY))
    out = _call(fact_tools.handle_remember_fact, subject="Tax review", source_quote=said,
                statement="The tax review starts Sunday 27 December 2026 and takes 200 hours.",
                worked_out=[{"when": "three weeks from today", "sum": "25 * 8"}])
    assert "one of when or sum" in out["error"]


def test_a_worked_out_date_lets_its_numbers_through_only_as_that_date(
    principal: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    said = "tomorrow works, the budget is whatever the doc says"
    principal.turn_delegation.speaker_text = said
    monkeypatch.setattr(fact_tools, "datetime", SimpleNamespace(now=lambda tz=None: SUNDAY))
    sneaked = _call(fact_tools.handle_remember_fact, subject="Offsite", source_quote=said,
                    statement="Offsite budget: $12k, on Monday 7 December 2026.",
                    worked_out=[{"when": "tomorrow"}])
    assert "12" in sneaked["error"]
    for written in ("Monday 7 December 2026", "Dec 7, 2026", "2026-12-07", "12/7"):
        out = _call(fact_tools.handle_remember_fact, subject=f"Offsite {written}", source_quote=said,
                    statement=f"The offsite is on {written}.", worked_out=[{"when": "tomorrow"}])
        assert out["status"] == "ok", (written, out)


def test_a_sum_over_their_numbers_is_kept(principal: SimpleNamespace) -> None:  # noqa: F811
    said = "Team lunch is $25 a head for 8 people"
    principal.turn_delegation.speaker_text = said
    out = _call(fact_tools.handle_remember_fact, subject="Team lunch cost", source_quote=said,
                statement="Team lunch costs $200 ($25 a head for 8).", worked_out=[{"sum": "25 * 8"}])
    assert out["status"] == "ok", out


def test_a_big_sum_is_shown_in_full(principal: SimpleNamespace) -> None:  # noqa: F811
    assert reckon.figure(2400 * 1000) == "2400000" and reckon.figure(123456.7) == "123456.7"
    said = "The order is 12345.67 a unit for 10 units"
    principal.turn_delegation.speaker_text = said
    rounded = _call(fact_tools.handle_remember_fact, subject="Order total", source_quote=said,
                    statement="The order totals 123457.", worked_out=[{"sum": "12345.67 * 10"}])
    assert "12345.67 * 10 = 123456.7" in rounded["error"]
    out = _call(fact_tools.handle_remember_fact, subject="Order total", source_quote=said,
                statement="The order totals 123456.7.", worked_out=[{"sum": "12345.67 * 10"}])
    assert out["status"] == "ok", out


@pytest.mark.parametrize(("said", "statement", "expr"), [
    ("Ads cost $3 per 1000 impressions", "Ads cost $0.003 per impression.", "3 / 1000"),
    ("Split $10 between 3 of us", "Each share is $3.33.", "10 / 3"),
])
def test_a_sum_that_isnt_whole_is_kept(principal: SimpleNamespace, said: str,  # noqa: F811
                                       statement: str, expr: str) -> None:
    principal.turn_delegation.speaker_text = said
    out = _call(fact_tools.handle_remember_fact, subject="Cost", source_quote=said,
                statement=statement, worked_out=[{"sum": expr}])
    assert out["status"] == "ok", out


def test_working_must_use_their_words_and_numbers(principal: SimpleNamespace) -> None:  # noqa: F811
    said = "Team lunch is $25 a head for 8 people, in 10 days"
    principal.turn_delegation.speaker_text = said
    sneaked = _call(fact_tools.handle_remember_fact, subject="Lunch", source_quote=said,
                    statement="Lunch costs $300.", worked_out=[{"sum": "25 * 12"}])
    assert "12" in sneaked["error"] and "not a number the speaker wrote" in sneaked["error"]
    built = _call(fact_tools.handle_remember_fact, subject="Lunch", source_quote=said,
                  statement="Lunch costs $625.", worked_out=[{"sum": "25 * 25"}])
    assert "more often than the speaker wrote it" in built["error"]
    unsaid = _call(fact_tools.handle_remember_fact, subject="Lunch", source_quote=said,
                   statement="Lunch is on 20 December.", worked_out=[{"when": "in two weeks"}])
    assert "not in what the speaker wrote" in unsaid["error"]


def test_a_date_read_later_counts_from_when_they_said_it(
    principal: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    """A review after midnight reads a turn said the day before."""
    said = "The audit is due three weeks from today."
    principal.turn_delegation.speaker_text = said
    late = datetime(2026, 12, 6, 23, 50, tzinfo=UTC)
    monkeypatch.setattr(fact_tools, "datetime", SimpleNamespace(now=lambda tz=None: late + timedelta(minutes=30)))
    with reckon.said_at([(said, late)]):
        out = _call(fact_tools.handle_remember_fact, subject="Audit", source_quote=said,
                    statement="The audit is due Sunday 27 December 2026.",
                    worked_out=[{"when": "three weeks from today"}])
    assert out["status"] == "ok", out
    [kept] = [f for f in facts.list_facts(limit=10) if f.subject == "Audit"]
    assert "said 06 Dec 2026" in kept.statement


def test_a_date_read_later_must_copy_the_words_of_one_message(
    principal: SimpleNamespace, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    said = "The board pack is due in 3 weeks\u2019 time."
    principal.turn_delegation.speaker_text = said
    monkeypatch.setattr(fact_tools, "datetime", SimpleNamespace(now=lambda tz=None: SUNDAY))
    with reckon.said_at([(said, SUNDAY)]):
        straight = _call(fact_tools.handle_remember_fact, subject="Board pack", source_quote="due in 3 weeks",
                         statement="The board pack is due Sunday 27 December 2026.",
                         worked_out=[{"when": "in 3 weeks' time"}])
        assert straight["status"] == "ok", straight
    assert reckon.when_said("in three weeks", SUNDAY) == SUNDAY  # live turn: from now
    with reckon.said_at([(said, SUNDAY)]):
        assert reckon.when_said("in three weeks", SUNDAY) is None


def test_a_phrase_said_on_two_days_counts_from_neither() -> None:
    before = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
    after = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    with reckon.said_at([("The filing deadline is tomorrow.", before), ("I'll call Pat tomorrow.", after)]):
        assert reckon.when_said("tomorrow", SUNDAY) is None
        assert reckon.when_said("filing deadline is tomorrow", SUNDAY) == before
    with reckon.said_at([("Due tomorrow.", before), ("Remind me tomorrow.", before + timedelta(hours=1))]):
        assert reckon.when_said("tomorrow", SUNDAY) == before + timedelta(hours=1)
