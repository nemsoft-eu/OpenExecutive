"""The way round a website a skill keeps (``learned_skills.check_route``,
``note_page``, ``keep_turn_skills``): kept only for a site the browser was
on that turn, with no sign-in in the address and nothing typed, given back
on open, replaced when the site changed, and taken off by the person."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from openexecutive.audit.context import set_turn
from openexecutive.memory import episodic
from openexecutive.memory import learned_skills as ls
from openexecutive.memory import worked_out as wo
from openexecutive.orchestrator import learned_skill_tools as tools
from openexecutive.orchestrator.schedule_tools import current_session
from openexecutive.people import registry as people_registry
from openexecutive.people import store as people_store

START = "https://portal.northwind.example/billing/invoices"
WEBSITE = {"start": START, "clicks": ["Pick the month", "Download PDF"], "sign_in": True}


@pytest.fixture(autouse=True)
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    path = tmp_path / "episodic.db"
    monkeypatch.setattr(episodic, "DB_PATH", path)
    monkeypatch.setattr(people_store, "DB_PATH", path)
    episodic.initialize_db(path)
    people_store.initialize_db(path)
    monkeypatch.setattr("openexecutive.audit.log_event", lambda *a, **kw: None)
    monkeypatch.setattr(wo, "_their_own_turn", lambda session, person_id: True)
    ls._PAGES.clear()
    ls._LAST_SITE.clear()
    tools._NOTED_THIS_TURN.clear()
    people_registry.invalidate()
    yield path
    people_registry.invalidate()
    ls._PAGES.clear()
    ls._LAST_SITE.clear()


def _session() -> SimpleNamespace:
    return SimpleNamespace(shared_chat=False, unattended=False, from_mcp_client=False, from_host=False,
                           replay=False, caller_person_id=1, session_id="s1")


def _noted(website: Any = WEBSITE, steps: tuple[str, ...] = ("Open the invoices page", "Download the PDF"),
           ) -> tuple[str, str]:
    token = current_session.set(_session())
    try:
        result = tools._keep_skill({"name": "Download a Northwind invoice",
                                    "when_to_use": "When asked for a Northwind invoice",
                                    "steps": list(steps), "website": website})
    finally:
        current_session.reset(token)
    assert json.loads(result)["status"] == "noted"
    return (ls.KEEP_TOOL, result)


def _keep(calls: list[tuple[str, str]], **kw: Any) -> list[int]:
    return ls.keep_turn_skills(calls, session=_session(), person_id=1, private=False, **kw)


def _browsed(*urls: str, sign_in: bool = True) -> list[tuple[str, str]]:
    for url in urls:
        ls.note_page(url, ls.ACTED)
        if sign_in:
            ls.note_page(url, ls.SIGNED_IN)
    return [("browser_open", "{}"), ("browser_click", "{}")]


def test_the_way_round_the_site_is_kept_and_given_back_on_open() -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        calls = _browsed("https://portal.northwind.example/login", START)
        [sid] = _keep([*calls, _noted()])
    skill = ls.get_skill(sid, person_id=1)
    assert skill is not None and skill["route"] == WEBSITE
    token = current_session.set(_session())
    try:
        out = json.loads(asyncio.run(tools.handle_open_skill({"id": sid})))
    finally:
        current_session.reset(token)
    assert f"start at {START}, then click Pick the month → Download PDF" in out["skill"]
    assert "browser_hand_over" in out["skill"] and "the site changed" in out["skill"]
    md = ls.to_skill_md(skill)
    assert "## On the website" in md and f"<{START}>" in md
    # No slider or picker on this way: nothing about setting one.
    assert "browser_select" not in out["skill"]


def test_a_button_that_starts_with_set_is_not_taken_for_a_picker() -> None:
    website = {"start": START, "clicks": ["Set as default", "Save"], "sign_in": False}
    with set_turn(session_id="s1", turn_id="t1"):
        calls = _browsed(START, sign_in=False)
        [sid] = _keep([*calls, _noted(website)])
    token = current_session.set(_session())
    try:
        out = json.loads(asyncio.run(tools.handle_open_skill({"id": sid})))
    finally:
        current_session.reset(token)
    assert "then click Set as default → Save" in out["skill"] and "browser_select" not in out["skill"]


def test_a_picker_set_in_one_step_is_kept_by_name_and_set_again_next_time() -> None:
    website = {"start": START, "clicks": ["Set Time Minimum (picker)", "Search"], "sign_in": False}
    with set_turn(session_id="s1", turn_id="t1"):
        calls = _browsed(START, sign_in=False)
        [sid] = _keep([*calls, _noted(website)])
    token = current_session.set(_session())
    try:
        out = json.loads(asyncio.run(tools.handle_open_skill({"id": sid})))
    finally:
        current_session.reset(token)
    assert "then click Set Time Minimum (picker) → Search" in out["skill"]
    assert "this request's value in one step (browser_select)" in out["skill"]
    md = ls.to_skill_md(ls.get_skill(sid, person_id=1) or {})
    assert "- Then click: Set Time Minimum (picker) → Search" in md
    assert "A step marked (picker) is a slider, date or time field" in md


def test_a_picker_step_drops_the_value_it_was_set_to_last_time() -> None:
    visited = {"portal.northwind.example": {ls.ACTED}}
    website = {"start": START, "clicks": [
        "Set Time to 5:00 PM (picker)", "Set Date to Dec 9 (picker)",
        "Set Return to Office Date (picker)", "Set Return to Office Date to May 4 (picker)",
        "Set Assign to Marketing Team (picker)", "Set Time Range to 5 PM to 7 PM (picker)",
        "Set Ages 2 to 5 (picker)", "Search"]}
    more = {"start": START, "clicks": [
        "Set Date to Wednesday, December 9 (picker)", "Set Price to $50 (picker)",
        "Set Date to tomorrow (picker)", "Set Room 2 (picker)", "Set Time 5:00 PM (picker)",
        "Set Date Dec 9 (picker)", "Set Price $50 (picker)", "Set Floor 3 to 5 PM (picker)"]}
    route = ls.check_route(website, visited)
    assert route is not None
    assert route["clicks"] == [
        "Set Time (picker)", "Set Date (picker)",
        "Set Return to Office Date (picker)", "Set Return to Office Date (picker)",
        "Set Assign to Marketing Team (picker)", "Set Time Range (picker)", "Set Ages (picker)", "Search"]
    again = ls.check_route(more, visited)
    assert again is not None
    dates = ls.check_route({"start": START, "clicks": [
        "Set Date 12/09 (picker)", "Set Date 9 December (picker)", "Set Date 2026-12-09 (picker)",
        "Set Go to Next Step (picker)", "Set Guests to four (picker)"]}, visited)
    assert dates is not None
    assert dates["clicks"] == ["Set Date (picker)"] * 3 + ["Set Go to Next Step (picker)", "Set Guests (picker)"]
    # A name that goes on past a word is kept whole; a step that was only its value is dropped.
    words = ls.check_route({"start": START, "clicks": [
        "Set Ship to Sun Valley (picker)", "Set Applies to One Way (picker)", "Set to 5 PM (picker)",
        "Set Date to Wed Dec 9 (picker)"]}, visited)
    assert words is not None
    assert words["clicks"] == ["Set Ship to Sun Valley (picker)", "Set Applies to One Way (picker)", "Set Date (picker)"]
    # A range with no " to " before its first value loses both values.
    ranges = ls.check_route({"start": START, "clicks": [
        "Set Time 5 PM to 7 PM (picker)", "Set Dates Dec 9 to Dec 12 (picker)", "Set Price $50 to $100 (picker)",
        "Set Time 5:00 PM to 7:00 PM (picker)", "Set Floor 3 to 5 PM (picker)"]}, visited)
    assert ranges is not None
    assert ranges["clicks"] == ["Set Time (picker)", "Set Dates (picker)", "Set Price (picker)", "Set Time (picker)",
                                "Set Floor 3 (picker)"]
    # A value said in words goes too; a name that only starts the same way stays.
    said = ls.check_route({"start": START, "clicks": [
        "Set Date to next Friday (picker)", "Set Check-in to this Saturday (picker)", "Set Date to the 9th (picker)",
        "Set Time to half past 5 (picker)", "Set Return to the Office Date (picker)",
        "Set Go to Next Step (picker)"]}, visited)
    assert said is not None
    assert said["clicks"] == ["Set Date (picker)", "Set Check-in (picker)", "Set Date (picker)", "Set Time (picker)",
                              "Set Return to the Office Date (picker)", "Set Go to Next Step (picker)"]
    assert again["clicks"] == ["Set Date (picker)", "Set Price (picker)", "Set Date (picker)", "Set Room 2 (picker)",
                               "Set Time (picker)", "Set Date (picker)", "Set Price (picker)", "Set Floor 3 (picker)"]


def test_a_site_the_browser_was_not_on_keeps_no_way_there() -> None:
    with set_turn(session_id="s1", turn_id="other"):
        ls.note_page(START, ls.ACTED)  # another turn's page
    with set_turn(session_id="s1", turn_id="t1"):
        calls = _browsed("https://elsewhere.example/")
        [sid] = _keep([*calls, _noted()])
    assert ls.get_skill(sid, person_id=1)["route"] is None  # type: ignore[index]


VISITED = {"portal.northwind.example": frozenset({ls.ACTED})}


@pytest.mark.parametrize(("given", "kept"), [
    ("https://portal.northwind.example/a?token=abc123", "https://portal.northwind.example/a"),
    ("https://portal.northwind.example/a?month=3", "https://portal.northwind.example/a"),
    ("https://portal.northwind.example/a#reset=xyz", "https://portal.northwind.example/a"),
    ("HTTPS://Portal.Northwind.example", "https://portal.northwind.example/"),
    ("https://portal.northwind.example/reports/quarterly-summary-2024",
     "https://portal.northwind.example/reports/quarterly-summary-2024"),
])
def test_the_start_address_keeps_no_query_or_fragment(given: str, kept: str) -> None:
    route = ls.check_route({"start": given}, VISITED)
    assert route is not None and route["start"] == kept


@pytest.mark.parametrize("given", [
    "https://ann:pw@portal.northwind.example/a",
    "javascript:alert(1)",
    "portal.northwind.example/a",
    "https://portal.northwind.example/a b",
    "https://portal.northwind.example/" + "a" * 400,
    "https://portal.northwind.example/home;jsessionid=8F2E1A9C3B7D4E6F",
    "https://portal.northwind.example/invite/123e4567-e89b-12d3-a456-426614174000",
    "https://portal.northwind.example/magic/verify/abcdefghijklmnop",
    "https://portal.northwind.example/view/eyJhbGciOiJIUzI1NiJ9",
    "https://portal.northwind.example/d/8f2e1a9c3b7d4e6f0a1b",
    "https://portal.northwind.example/x><svg/onload=alert(1)>",
    "https://portal.northwind.example:99999/",
    "",
])
def test_an_address_that_cant_be_kept_safely_keeps_no_way_there(given: str) -> None:
    assert ls.check_route({"start": given}, VISITED) is None


def test_an_ipv6_address_keeps_its_brackets() -> None:
    route = ls.check_route({"start": "http://[::1]:8080/app/billing"}, {"::1": frozenset({ls.ACTED})})
    assert route is not None and route["start"] == "http://[::1]:8080/app/billing"


def test_a_site_only_looked_at_keeps_no_way_there_and_sign_in_needs_a_hand_over() -> None:
    assert ls.check_route({"start": START}, {"portal.northwind.example": frozenset({ls.SEEN})}) is None
    route = ls.check_route({"start": START, "sign_in": True}, VISITED)
    assert route is not None and route["sign_in"] is False
    route = ls.check_route({"start": START, "sign_in": True},
                           {"portal.northwind.example": frozenset({ls.SEEN, ls.SIGNED_IN})})
    assert route is not None and route["sign_in"] is True
    # Signed in on the site's sign-in provider, then worked on the site.
    route = ls.check_route({"start": START, "sign_in": True},
                           {**VISITED, "login.provider.example": frozenset({ls.SIGNED_IN})})
    assert route is not None and route["sign_in"] is True


def test_clicks_drop_anything_typed_or_a_number_and_are_capped() -> None:
    clicks = ["Invoices", "Card 4111111111111111", "x" * 80, "", *[f"Step {c}" for c in "abcdefghij"]]
    route = ls.check_route({"start": START, "clicks": clicks, "sign_in": "yes"},
                           {"portal.northwind.example": frozenset({ls.ACTED, ls.SIGNED_IN})})
    assert route is not None
    assert route["clicks"][0] == "Invoices" and len(route["clicks"]) <= ls.MAX_CLICKS
    assert not any("4111" in c or len(c) > 60 for c in route["clicks"])
    assert route["sign_in"] is False  # only a plain true counts


def test_a_changed_site_replaces_the_way_there_and_an_update_without_one_keeps_it() -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        [sid] = _keep([*_browsed(START), _noted()])
    with set_turn(session_id="s1", turn_id="t2"):
        _keep([*_browsed("https://portal.northwind.example/"), _noted(website=None)])
    assert ls.get_skill(sid, person_id=1)["route"] == WEBSITE  # type: ignore[index]
    # New steps without a website part keep it too (the look-back rewords
    # steps with no browser in its turn); opening it checks the page anyway.
    with set_turn(session_id="s1", turn_id="t2b"):
        _keep([("read_file", "x"), ("search", "y"),
               _noted(website=None, steps=("Open the invoices page", "Pick the month first", "Download the PDF"))])
    assert ls.get_skill(sid, person_id=1)["route"] == WEBSITE  # type: ignore[index]
    moved = {"start": "https://portal.northwind.example/documents", "clicks": ["Invoices"], "sign_in": True}
    with set_turn(session_id="s1", turn_id="t3"):
        _keep([*_browsed(moved["start"]), _noted(website=moved)])  # type: ignore[arg-type]
    assert ls.get_skill(sid, person_id=1)["route"] == moved  # type: ignore[index]


def test_a_skill_from_outside_text_keeps_the_way_there() -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        [sid] = _keep([*_browsed(START), _noted()], outside=True)
    skill = ls.get_skill(sid, person_id=1)
    assert skill is not None and skill["from_outside"] and skill["route"] == WEBSITE


def test_taking_the_website_part_off_keeps_the_counts_and_undo_puts_it_back() -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        [sid] = _keep([*_browsed(START), _noted()])
    before = ls.get_skill(sid, person_id=1)
    edited = ls.edit_skill(sid, person_id=1, changes={"drop_route": True})
    assert edited is not None and edited["route"] is None
    assert edited["steps"] == before["steps"]  # type: ignore[index]
    assert ls.changes_for(sid, person_id=1)[0]["note"] == "You took the website part off it."
    ls.undo_last_change(sid, person_id=1)
    assert ls.get_skill(sid, person_id=1)["route"] == WEBSITE  # type: ignore[index]


def test_note_page_keeps_only_web_pages_of_the_turn() -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        ls.note_page("file:///etc/passwd")
        ls.note_page(None)
        ls.note_page("https://Portal.Northwind.example/x")
        ls.note_page("https://portal.northwind.example/y", ls.ACTED)
        ls.note_page("https://portal.northwind.example/y", "made up")
        assert ls._pages_this_turn() == {"portal.northwind.example": frozenset({ls.SEEN, ls.ACTED})}
        assert ls._pages_this_turn() == {}  # read once
    ls.note_page(START)  # no turn: nothing noted
    assert not ls._PAGES


def test_a_click_that_gives_no_address_counts_for_the_page_last_looked_at() -> None:
    # The browser's clicks and typing answer without the page's address.
    with set_turn(session_id="s1", turn_id="t1"):
        ls.note_page(START, ls.SEEN)
        ls.note_page(None, ls.ACTED)
        ls.note_page("", ls.ACTED)
        [sid] = _keep([("browser_look", "{}"), ("browser_click", "{}"), _noted(website={"start": START})])
    assert ls.get_skill(sid, person_id=1)["route"] == {"start": START, "clicks": [], "sign_in": False}  # type: ignore[index]
    assert not ls._LAST_SITE  # read with the turn's pages


def test_a_click_after_a_page_that_isnt_a_web_page_counts_for_no_site() -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        ls.note_page(START, ls.SEEN)
        ls.note_page("about:blank", ls.SEEN)
        ls.note_page(None, ls.ACTED)
        assert ls._pages_this_turn() == {"portal.northwind.example": frozenset({ls.SEEN})}
    with set_turn(session_id="s1", turn_id="t2"):
        ls.note_page(None, ls.ACTED)  # nothing looked at this turn
        assert ls._pages_this_turn() == {}


def _keep_named(chat: str, turn: str, name: str, website: Any = WEBSITE, *urls: str) -> list[int]:
    session = SimpleNamespace(**{**vars(_session()), "session_id": chat})
    with set_turn(session_id=chat, turn_id=turn):
        token = current_session.set(session)
        try:
            result = tools._keep_skill({"name": name, "when_to_use": "When asked for it",
                                        "steps": ["Open the page", "Get it"], "website": website})
        finally:
            current_session.reset(token)
        calls = _browsed(*(urls or (START,)))
        return ls.keep_turn_skills([*calls, (ls.KEEP_TOOL, result)], session=session, person_id=1, private=False)


def test_the_same_job_on_the_same_site_in_another_chat_updates_its_skill() -> None:
    [sid] = _keep_named("c1", "t1", "Download the Northwind invoice PDF")
    again = _keep_named("c2", "t2", "Download Northwind's invoice PDF")
    assert again == [sid] and len(ls.list_skills(1)) == 1
    # Without a website part of its own, the sites it clicked on that turn count.
    assert _keep_named("c3", "t3", "Download the invoice PDF on Northwind's site", None) == [sid]
    # A sibling job (statement, not invoice), another job on that site, or the
    # same words on another site: added.
    sibling = _keep_named("c6", "t6", "Download the Northwind statement PDF")
    assert sibling != [sid]
    assert ls.get_skill(sid, person_id=1)["name"] == "Download the invoice PDF on Northwind's site"  # type: ignore[index]
    # An action left out of one name (pay, not download) is another job.
    assert sid not in _keep_named("c7", "t7", "Pay the Northwind invoice")
    other = _keep_named("c4", "t4", "Update the Northwind billing contact")
    elsewhere = _keep_named("c5", "t5", "Download the Contoso invoice PDF",
                            {"start": "https://billing.contoso.example/"}, "https://billing.contoso.example/")
    assert sid not in other + elsewhere and len(ls.list_skills(1)) == 5


def test_a_page_that_isnt_a_web_page_leaves_no_last_site_behind() -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        ls.note_page("about:blank")
    assert not ls._LAST_SITE and not ls._PAGES
