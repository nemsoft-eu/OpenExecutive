"""Do what it says (orchestrator.claim_check): a reply that claims a change no
tool call made gets one more round."""
from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import patch

import pytest

from openexecutive.orchestrator import claim_check
from openexecutive.orchestrator.executive import Executive
from tests.unit._agent_loop_fakes import FinalMsg, ScriptedProvider, TextBlock, ToolUseBlock


@pytest.fixture(autouse=True)
def _claim_check_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAIM_CHECK_ENABLED", "true")
    monkeypatch.setattr("openexecutive.orchestrator.executive.audit_log", lambda *a, **k: None)


def _run(provider: ScriptedProvider, message: str = "Remove it from the brief") -> list[Any]:
    async def _go() -> list[Any]:
        items: list[Any] = []
        with patch("openexecutive.orchestrator.executive.get_provider", return_value=provider):
            async for item in Executive()._stream_agent_loop(
                system_blocks=[],
                messages=[{"role": "user", "content": message}],
                model="claude-test",
            ):
                items.append(item)
        return items

    return asyncio.run(_go())


def _verdict(payload: dict[str, Any]):
    calls: list[str] = []

    async def fake(model: str, turn: str) -> dict[str, Any]:
        calls.append(turn)
        return payload

    return fake, calls


# --- the pure parts ----------------------------------------------------------


def test_word_check_skips_replies_that_claim_nothing() -> None:
    assert not claim_check.may_claim("Revenue was up 4% on last quarter.")
    assert not claim_check.may_claim("   ")
    assert not claim_check.may_claim("Let me know if you want the numbers.")
    assert claim_check.may_claim("Done.")
    assert claim_check.may_claim("I'll treat the draft as closed.")
    assert claim_check.may_claim("Removed it from the brief")
    # A repeat or a watch promised in so many words is checked too.
    assert claim_check.may_claim("Your recap goes out every Friday at 4pm.")
    assert claim_check.may_claim("Any email from Sam gets flagged; I'll ping you right away.")
    assert claim_check.may_claim("Keeping an eye out for Sam's email.")
    assert claim_check.may_claim("I’ll flag it the moment it lands.")
    for timetable in ("Your recap goes out each Friday.", "It goes out weekly on Fridays.",
                      "It goes out every other Friday.", "You get it every two weeks.",
                      "The board pack goes out quarterly.", "I'll check every 30 minutes."):
        assert claim_check.may_claim(timetable), timetable
    # Saying a message went to someone is checked, however it is put.
    for sent in ("I just messaged her that you've offered to help.", "Emailed Pat the numbers.",
                 "I let Kendall know you're on it.", "I texted Robin about the heater.",
                 "Reached out to Jamie this morning.", "I forwarded it to Sam.",
                 "I already asked the supplier for a quote."):
        assert claim_check.may_claim(sent), sent


def test_judge_is_told_a_message_backs_only_a_real_send() -> None:
    assert "only a call that sent that message to that person" in claim_check._SYSTEM
    assert "never that it went" in claim_check._SYSTEM


def test_nudge_sends_what_was_asked_and_offers_the_rest() -> None:
    text = claim_check.nudge("I just messaged her")
    assert "if the person asked for it, make it now" in text
    assert "offer it instead" in text
    assert "say plainly you couldn't" in text
    # A send already on a card is not made a second time.
    assert "don't make it again: say it's waiting for their OK" in text


def test_judge_is_told_a_call_backs_only_what_it_made() -> None:
    # A one-time step is no repeat, and a note in memory is no watch.
    assert "scheduled once does not back a claim that something is sent or run" in claim_check._SYSTEM
    assert "only the timetable that" in claim_check._SYSTEM
    # A standing change still backs "from now on": that rule is about timetables.
    assert 'still backs \"from now on\"' in claim_check._SYSTEM
    assert "kept in memory does not back a claim that something" in claim_check._SYSTEM
    # What does back them is named, so a true repeat or watch isn't redone.
    for backs in ("workflow saved switched on", "add_watchlist_entry", "propose_watch"):
        assert backs in claim_check._SYSTEM


def test_a_promise_to_do_it_later_needs_what_will_do_it() -> None:
    # Test lab 12-03: "Once it's shared, I'll schedule the recap" with nothing
    # booked, and "I'll post the download link here" for a file that never came.
    for promise in (
        "Once it's shared, I'll schedule the recap for Fridays at 4:00 pm.",
        "I'm building the spreadsheet now and will post the download link here when it's done.",
        "Once Drew shares it, I'll set it up.",
    ):
        assert claim_check.may_claim(promise), promise
    # Advice that only starts with "once" is no promise and costs no check.
    assert not claim_check.may_claim("Once revenue is recognized, book it as deferred.")
    assert "is a claim that something is set up to do it" in claim_check._SYSTEM
    assert "still running and will be posted" in claim_check._SYSTEM
    assert "is not such a promise" in claim_check._SYSTEM
    text = claim_check.nudge("Once it's shared, I'll schedule the recap")
    assert "set up now what will do it" in text
    assert "nothing will happen unless they ask again" in text


def test_a_call_or_talk_with_someone_is_checked() -> None:
    # Test lab 12-05 (8576): a file reply added "when I called Pat today, they
    # confirmed Saturday", with only call cards waiting. No claim word was in
    # it, so no check ran.
    for said in (
        "But when I called Pat today, they confirmed pickup for Saturday.",
        "I spoke with Sam and he can come Wednesday.",
        "Pat confirmed it on the phone.",
        "And yes, it's already set up.",
        "The recap is all set.",
    ):
        assert claim_check.may_claim(said), said
    # "Called" naming a thing, or a call still to come, is no claim.
    for plain in ("The file called Q3 plan has the numbers.", "We can cover it on the call tomorrow."):
        assert not claim_check.may_claim(plain), plain
    assert "A call or a talk with someone is a change too" in claim_check._SYSTEM
    assert "call card still waiting, backs only that it is" in claim_check._SYSTEM
    assert "are still claims, because a lookup can check them" in claim_check._SYSTEM


def test_a_retry_that_keeps_the_claim_gets_one_last_round() -> None:
    # Test lab 12-05 (8933): after the nudge the retry still said "it's
    # already set up". It is checked again, and no more after that.
    provider = ScriptedProvider([
        FinalMsg([TextBlock("You'll get the recap every Friday.")], "end_turn"),
        FinalMsg([TextBlock("It's already set up: every Friday.")], "end_turn"),
        FinalMsg([TextBlock("Only the Dec 11 recap is set up.")], "end_turn"),
    ])
    verdicts = iter([
        {"unbacked": True, "claim": "every Friday", "when": claim_check.WHEN_THIS_REPLY},
        {"unbacked": True, "claim": "It's already set up", "when": claim_check.WHEN_BEFORE},
        {"unbacked": True, "claim": "Only the Dec 11 recap is set up", "when": claim_check.WHEN_BEFORE},
    ])
    calls: list[str] = []

    async def fake(model: str, turn: str) -> dict[str, Any]:
        calls.append(turn)
        return next(verdicts)

    with patch.object(claim_check, "_call_model", fake):
        _run(provider, "Is the recap set up?")
    assert len(provider.calls) == 3
    assert len(calls) == claim_check.MAX_CHECKS == 2
    assert "Look it up now" in provider.calls[2]["messages"][-1]["content"][0]["text"]


def test_a_retry_that_keeps_an_earlier_claim_without_a_lookup_gets_the_last_round() -> None:
    # Only earlier work a lookup can check is flagged, so a retry that looked
    # nothing up and repeats it has checked nothing: it gets the last round.
    provider = ScriptedProvider([
        FinalMsg([TextBlock("It's already set up, every Friday.")], "end_turn"),
        FinalMsg([TextBlock("It's already set up: every Friday.")], "end_turn"),
        FinalMsg([TextBlock("I can't see a Friday recap set up. Want me to set one up?")], "end_turn"),
    ])
    verdict = {"unbacked": True, "claim": "It's already set up", "when": claim_check.WHEN_BEFORE}
    fake, calls = _verdict(verdict)
    with patch.object(claim_check, "_call_model", fake):
        _run(provider, "Is the recap set up?")
    assert len(provider.calls) == 3
    assert len(calls) == claim_check.MAX_CHECKS


def test_a_retry_on_earlier_work_that_claims_a_new_change_is_checked() -> None:
    # Review on #1200: after the earlier-work note, a retry with no call that
    # says "so I've set it up now" is still checked, and gets its last round.
    provider = ScriptedProvider([
        FinalMsg([TextBlock("It's already set up, every Friday.")], "end_turn"),
        FinalMsg([TextBlock("It wasn't, so I've set it up now: every Friday.")], "end_turn"),
        FinalMsg([TextBlock("It isn't set up. Want me to set it up?")], "end_turn"),
    ])
    verdicts = iter([
        {"unbacked": True, "claim": "It's already set up", "when": claim_check.WHEN_BEFORE},
        {"unbacked": True, "claim": "I've set it up now", "when": claim_check.WHEN_THIS_REPLY},
    ])

    async def fake(model: str, turn: str) -> dict[str, Any]:
        return next(verdicts)

    with patch.object(claim_check, "_call_model", fake):
        _run(provider, "Is the weekly recap set up?")
    assert len(provider.calls) == 3


def test_a_new_earlier_claim_in_a_no_call_retry_still_counts() -> None:
    # Review on #1200: only the claim already nudged is let go; a new one
    # ("when I called Pat this morning") gets the last round.
    provider = ScriptedProvider([
        FinalMsg([TextBlock("It's already set up, every Friday.")], "end_turn"),
        FinalMsg([TextBlock("When I called Pat this morning, he confirmed it's already set up.")], "end_turn"),
        FinalMsg([TextBlock("I can't confirm the recap is set up.")], "end_turn"),
    ])
    verdicts = iter([
        {"unbacked": True, "claim": "It's already set up", "when": claim_check.WHEN_BEFORE},
        {"unbacked": True, "claim": "When I called Pat this morning", "when": claim_check.WHEN_BEFORE},
    ])

    async def fake(model: str, turn: str) -> dict[str, Any]:
        return next(verdicts)

    with patch.object(claim_check, "_call_model", fake):
        _run(provider, "Is the recap set up?")
    assert len(provider.calls) == 3


def test_claim_must_be_in_the_reply_word_for_word() -> None:
    reply = "Done — I’ll treat the draft as closed."
    assert claim_check.accept_claim({"unbacked": True, "claim": "I'll treat the draft as closed"}, reply) == (
        claim_check.Claim("I'll treat the draft as closed")
    )
    assert claim_check.accept_claim({"unbacked": True, "claim": "I sent the email"}, reply) is None
    assert claim_check.accept_claim({"unbacked": False, "claim": "Done"}, reply) is None
    assert claim_check.accept_claim({"unbacked": True, "claim": ""}, reply) is None
    assert claim_check.accept_claim({"unbacked": True, "claim": "x" * 300}, "x" * 300) is None


def test_last_person_message_skips_tool_result_turns() -> None:
    messages = [
        {"role": "user", "content": "I sent it"},
        {"role": "assistant", "content": [{"type": "tool_use", "id": "t", "name": "x", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}]},
    ]
    assert claim_check.last_person_message(messages) == "I sent it"


def test_check_is_off_without_the_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAIM_CHECK_ENABLED", "false")
    fake, calls = _verdict({"unbacked": True, "claim": "Done"})
    with patch.object(claim_check, "_call_model", fake):
        assert asyncio.run(claim_check.unbacked_claim("x", "Done", [])) is None
    assert calls == []


def test_a_failed_check_lets_the_reply_through() -> None:
    async def boom(model: str, turn: str) -> dict[str, Any]:
        raise RuntimeError("provider down")

    with patch.object(claim_check, "_call_model", boom):
        assert asyncio.run(claim_check.unbacked_claim("x", "Done", [])) is None


def test_the_check_sees_the_turns_calls() -> None:
    fake, calls = _verdict({"unbacked": False, "claim": ""})
    with patch.object(claim_check, "_call_model", fake):
        asyncio.run(claim_check.unbacked_claim(
            "close it", "Closed it.", [("close_open_loop", '{"status": "closed"}')],
        ))
    assert "close_open_loop" in calls[0]
    assert "<assistant_reply>\nClosed it." in calls[0]


# --- in the agent loop -------------------------------------------------------


def test_unbacked_claim_gets_one_more_round_with_the_nudge() -> None:
    provider = ScriptedProvider([
        FinalMsg([TextBlock("Done.")], "end_turn"),
        FinalMsg([TextBlock("I can't remove items from the brief yet.")], "end_turn"),
    ])
    fake, calls = _verdict({"unbacked": True, "claim": "Done"})
    with patch.object(claim_check, "_call_model", fake):
        items = _run(provider)

    assert len(provider.calls) == 2
    second = provider.calls[1]["messages"]
    assert second[-2] == {"role": "assistant", "content": [{"type": "text", "text": "Done."}]}
    nudge = second[-1]["content"][0]["text"]
    assert "“Done”" in nudge and "no tool call" in nudge and "write your whole reply again" in nudge
    # The retry replaces the first reply wherever it is read, web and phone
    # included: they drop what streamed on ``rewrite``.
    assert {"type": "rewrite"} in items
    # Said first that it is the check's retry: a chat page keeps the first
    # reply up and marks what the new one changed.
    assert items.index({"type": "second_look", "claim": "Done"}) == items.index({"type": "rewrite"}) - 1
    # The break between the two replies comes from the next round's text
    # (test_reply_rounds.py); the retry itself streams nothing of its own.
    assert "\n\n" not in items
    # The retry is checked too, but uses no claim word: no second model call.
    assert len(calls) == 1


def test_backed_or_plain_reply_ends_the_turn() -> None:
    provider = ScriptedProvider([FinalMsg([TextBlock("Done.")], "end_turn")])
    fake, calls = _verdict({"unbacked": False, "claim": ""})
    with patch.object(claim_check, "_call_model", fake):
        _run(provider)
    assert len(provider.calls) == 1
    assert len(calls) == 1


def test_reply_without_claim_words_makes_no_check_call() -> None:
    provider = ScriptedProvider([FinalMsg([TextBlock("Revenue was up 4%.")], "end_turn")])
    fake, calls = _verdict({"unbacked": True, "claim": "Revenue"})
    with patch.object(claim_check, "_call_model", fake):
        _run(provider, "How did revenue do?")
    assert calls == []
    assert len(provider.calls) == 1


def test_tool_calls_this_turn_reach_the_check() -> None:
    provider = ScriptedProvider([
        FinalMsg([ToolUseBlock("t1", "list_open_loops", {})], "tool_use"),
        FinalMsg([TextBlock("Closed it.")], "end_turn"),
    ])
    fake, calls = _verdict({"unbacked": False, "claim": ""})

    async def handler(_input: dict[str, Any]) -> str:
        return '{"loops": []}'

    with (
        patch.object(claim_check, "_call_model", fake),
        patch.dict(
            "openexecutive.orchestrator.executive._ALL_SKILL_HANDLERS",
            {"list_open_loops": handler},
        ),
    ):
        _run(provider, "I sent it")
    assert len(calls) == 1
    assert "- list_open_loops:" in calls[0]


def test_the_turns_calls_reach_the_caller(monkeypatch: pytest.MonkeyPatch) -> None:
    """``calls_out`` hands the turn's calls to the conversation review's record."""
    monkeypatch.setenv("CLAIM_CHECK_ENABLED", "false")
    provider = ScriptedProvider([
        FinalMsg([ToolUseBlock("t1", "list_open_loops", {})], "tool_use"),
        FinalMsg([TextBlock("Nothing is open.")], "end_turn"),
    ])

    async def handler(_input: dict[str, Any]) -> str:
        return '{"loops": []}'

    calls: list[tuple[str, str]] = []

    async def _go() -> None:
        with patch("openexecutive.orchestrator.executive.get_provider", return_value=provider):
            async for _ in Executive()._stream_agent_loop(
                system_blocks=[], messages=[{"role": "user", "content": "anything open?"}],
                model="claude-test", calls_out=calls,
            ):
                pass

    with patch.dict("openexecutive.orchestrator.executive._ALL_SKILL_HANDLERS",
                    {"list_open_loops": handler}):
        asyncio.run(_go())
    assert calls == [("list_open_loops", '{"loops": []}')]


def test_the_check_sees_what_each_call_was_given() -> None:
    # A sheet write's result says only "updated range A9:B10"; the row it
    # moved and the formula it wrote are in what it was given.
    label = claim_check.call_label("call_tool", {
        "name": "google_workspace__modify_sheet_values",
        "arguments": {"range_name": "A9:B10", "values": [["Supplies", 600], ["Total", "=SUM(B2:B9)"]]},
    })
    assert label.startswith("google_workspace__modify_sheet_values ")
    assert "=SUM(B2:B9)" in label
    assert claim_check.call_label("list_open_loops", {}) == "list_open_loops"
    long = claim_check.call_label("note", {"text": "x" * 5000})
    assert len(long) < claim_check.CALL_INPUT_CHARS + 40
    rendered = claim_check.render_calls([(label, "Successfully updated range 'A9:B10'")])
    assert "=SUM(B2:B9)" in rendered


def test_every_call_of_a_long_turn_is_shown() -> None:
    """A save early in a long turn still backs "I saved it": no call is cut,
    the lines get shorter instead."""
    calls = [("save_file {\"name\": \"Logistics pack\"}", "Saved to Documents")]
    calls += [(f"update_department_plan {{\"step_id\": {i}}}", "ok " * 200) for i in range(40)]
    rendered = claim_check.render_calls(calls)
    lines = rendered.splitlines()
    assert len(lines) == 41 and "Logistics pack" in lines[0] and "Saved to Documents" in lines[0]
    assert all(len(line) <= max(claim_check.CALL_MIN_CHARS, claim_check.CALLS_BUDGET_CHARS // 41) for line in lines)


def test_a_claim_about_before_this_reply_is_checked_not_redone() -> None:
    reply = "Earlier today I also sent Sam approval cards for the other quotes. I sent the quote just now."
    earlier = {
        "unbacked": True,
        "claim": "Earlier today I also sent Sam approval cards for the other quotes.",
        "when": claim_check.WHEN_BEFORE,
    }
    # Test lab 12-05: "when I called Pat today" (no call ran) and "it's
    # already set up" (only a one-time recap was) went out as said.
    got = claim_check.accept_claim(earlier, reply)
    assert got is not None and got.earlier
    text = claim_check.nudge(got)
    assert "Look it up now" in text and "the same dates, times and how often" in text
    assert "waiting on a card is waiting, not done" in text
    assert "it isn't set up" in text
    # History is text only: a true earlier send can't be looked up, so the
    # note never has it taken back or sent again, and the judge only flags
    # the earlier work a lookup can check.
    assert "Never send or do anything a second time" in text
    assert "leave out any detail" in text
    assert "Any other earlier work" in claim_check._SYSTEM and "you can't see earlier turns" in claim_check._SYSTEM
    now = {"unbacked": True, "claim": "I sent the quote just now.", "when": claim_check.WHEN_THIS_REPLY}
    assert claim_check.accept_claim(now, reply) == claim_check.Claim("I sent the quote just now.")
    # The judge must say when; a time word in the claim alone decides nothing.
    assert claim_check._TOOL["input_schema"]["required"] == ["unbacked", "claim", "when"]
    noted = {"unbacked": True, "claim": "I saved the notes from yesterday's call.", "when": claim_check.WHEN_THIS_REPLY}
    assert claim_check.accept_claim(noted, "I saved the notes from yesterday's call.") is not None


def test_a_very_long_turn_drops_its_middle_calls() -> None:
    """Past the budget, with no reads to drop, the middle goes, never the
    start or the end."""
    calls = [("save_file {\"name\": \"Logistics pack\"}", "Saved to Documents")]
    calls += [(f"update_step {{\"id\": {i}}}", "ok " * 200) for i in range(500)]
    calls += [("send_email {\"to\": \"sam@example.com\"}", "sent")]
    rendered = claim_check.render_calls(calls)
    lines = rendered.splitlines()
    most = claim_check.CALLS_BUDGET_CHARS // claim_check.CALL_MIN_CHARS
    assert len(lines) == most
    assert "Logistics pack" in lines[0] and "sam@example.com" in lines[-1]
    assert any(f"{len(calls) - most + 1} more calls left out" in line for line in lines)
    assert len(rendered) <= claim_check.CALLS_BUDGET_CHARS + 2 * claim_check.CALL_MIN_CHARS + len(lines)


def test_a_long_turn_drops_reads_before_any_change() -> None:
    """A save in the middle of 150 calls still backs "I saved it": the reads
    go first."""
    calls = [(f"list_open_loops {{\"page\": {i}}}", "x " * 100) for i in range(150)]
    calls.insert(60, ("save_file {\"name\": \"Dock door plan\"}", "Saved to Documents"))
    rendered = claim_check.render_calls(calls)
    lines = rendered.splitlines()
    assert len(lines) == claim_check.CALLS_BUDGET_CHARS // claim_check.CALL_MIN_CHARS
    assert "Dock door plan" in rendered and "Saved to Documents" in rendered
    assert sum("more calls left out" in line for line in lines) == 1



# --- a second look that only rewords (rewrite_matters) -----------------------


def test_the_judge_is_told_saying_nothing_changed_is_no_claim() -> None:
    assert "nothing needed changing" in claim_check._SYSTEM
    assert "Facts about the world it reports" in claim_check._SYSTEM


def test_same_words_never_matter_and_ask_no_model(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(*_a: Any) -> dict[str, Any]:
        raise AssertionError("no model call")

    monkeypatch.setattr(claim_check, "_call_rewrite_model", boom)
    assert asyncio.run(claim_check.rewrite_matters("Same  answer.", "Same answer.")) is False


@pytest.mark.parametrize("verdict, expected", [({"changed": False}, False), ({"changed": True}, True), ({}, True)])
def test_the_verdict_decides_and_no_verdict_keeps_the_new_reply(
    monkeypatch: pytest.MonkeyPatch, verdict: dict[str, Any], expected: bool
) -> None:
    seen: list[tuple[str, str]] = []

    async def fake(_model: str, first: str, second: str, _claim: str = "") -> dict[str, Any]:
        seen.append((first, second))
        return verdict

    monkeypatch.setattr(claim_check, "_call_rewrite_model", fake)
    assert asyncio.run(claim_check.rewrite_matters("Leave at 8 AM.", "Leave around 8 AM.")) is expected
    assert seen == [("Leave at 8 AM.", "Leave around 8 AM.")]


def test_a_failed_compare_keeps_the_new_reply(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fails(*_a: Any) -> dict[str, Any]:
        raise RuntimeError("provider down")

    monkeypatch.setattr(claim_check, "_call_rewrite_model", fails)
    assert asyncio.run(claim_check.rewrite_matters("It starts at 3 PM.", "It starts at 1 PM.")) is True


def test_a_reply_too_long_to_compare_whole_keeps_the_new_one(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom(*_a: Any) -> dict[str, Any]:
        raise AssertionError("no model call")

    monkeypatch.setattr(claim_check, "_call_rewrite_model", boom)
    long = "word " * claim_check.REWRITE_MAX_CHARS
    assert asyncio.run(claim_check.rewrite_matters(long, long + "I did not cancel it.")) is True


def test_the_flagged_claim_goes_to_the_compare(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    async def fake(_model: str, _first: str, _second: str, claim: str = "") -> dict[str, Any]:
        seen.append(claim)
        return {"changed": True}

    monkeypatch.setattr(claim_check, "_call_rewrite_model", fake)
    asyncio.run(claim_check.rewrite_matters("I let Dana know.", "You may want to tell Dana.", "I let Dana know"))
    assert seen == ["I let Dana know"]


def test_a_step_on_a_card_is_marked_not_done() -> None:
    """A sheet write held on a card, and the reply said "Done.
    40 rows written, it's waiting on your tap". The check sees the held call
    marked NOT DONE up front, even when the write's rows fill the line, and
    is told a reply that says it went and waits still claims it went."""
    from openexecutive.orchestrator.levels import waiting_result

    with patch("openexecutive.orchestrator.levels._card_approver_name", return_value=None):
        held = waiting_result(108, "it's in training and this kind of step hasn't been allowed yet")
    rows = claim_check.call_label("call_tool", {
        "name": "google_workspace__modify_sheet_values",
        "arguments": {"range_name": "A1:H41", "values": [["Lookout Pointe LP", "Dade County", 17544.87]] * 40},
    })
    calls = [("google_workspace__create_spreadsheet", "Successfully created spreadsheet")]
    calls += [(f"read_file {{\"n\": {i}}}", "ok " * 200) for i in range(60)]
    calls.append((rows, held))
    lines = claim_check.render_calls(calls).splitlines()
    assert lines[-1].startswith("- NOT DONE, waiting on a card: google_workspace__modify_sheet_values")
    assert not any(line.startswith("- NOT DONE") for line in lines[:-1])
    # A result that isn't a waiting one, or isn't JSON, is left as it was.
    assert claim_check.render_calls([("save_file", '{"status": "saved"}')]) == '- save_file: {"status": "saved"}'
    assert "NOT DONE" not in claim_check.render_calls([("save_file", "not json")])
    assert "in the same breath that it waits" in claim_check._SYSTEM
    assert "A call marked NOT DONE was put up for approval" in claim_check._SYSTEM
