"""scheduler.notices: one sender for what the Executive tells a person
outside a chat turn."""

from __future__ import annotations

import ast
import asyncio
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from openexecutive.scheduler import notices, runner

DANA = SimpleNamespace(id=7, full_name="Dana Park", email="dana@example.com", archived=False, is_principal=True)


@pytest.fixture(autouse=True)
def _unplugged() -> Iterator[None]:
    notices.unplug()
    yield
    notices.unplug()


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, dict[str, Any]]]:
    out: list[tuple[str, str, dict[str, Any]]] = []

    async def _deliver(person: Any, text: str, *, label: str = "Update", **kw: Any) -> runner.PrincipalDelivery:
        out.append((text, label, kw))
        return runner.PrincipalDelivery(True, "telegram → 1", "delivered", "telegram")

    monkeypatch.setattr(runner, "deliver_to_person", _deliver)
    return out


BRIEF = "**Do today**\n1. Sign the Pine View lease — Sam needs it by noon [Approve](https://app.example/?card=3)\n"


def test_a_brief_opens_with_what_it_is_and_its_first_move() -> None:
    note = notices.report("Morning Brief", BRIEF)
    line, text = asyncio.run(notices.words(DANA, note))
    assert line == "Your morning brief is ready. First up: Sign the Pine View lease — Sam needs it by noon"
    assert text == f"{line}\n\n{BRIEF.strip()}"
    assert note.title == "Your morning brief" and note.label == "Morning Brief"


def test_a_brief_with_nothing_new_still_says_what_it_is() -> None:
    from openexecutive.briefing.narrative import NOTHING_NEW_BRIEF

    assert notices.report("Your month in review", NOTHING_NEW_BRIEF).line == "Your month in review is ready."


def test_a_plugged_in_writer_writes_the_line_and_a_failing_one_falls_back() -> None:
    async def writer(person: Any, note: notices.Notice) -> str:
        return f"{person.full_name.split()[0]}, {note.title.lower()} is in."

    notices.plug(writer=writer)
    assert asyncio.run(notices.line_for(DANA, notices.report("Morning Brief", BRIEF))) == (
        "Dana, your morning brief is in."
    )

    async def broken(person: Any, note: notices.Notice) -> str:
        raise RuntimeError("model down")

    notices.plug(writer=broken)
    note = notices.Notice(notices.NEWS, "Your mailbox", line="Heads up: your mailbox needs connecting again.")
    assert asyncio.run(notices.line_for(DANA, note)) == "Heads up: your mailbox needs connecting again."


def test_the_heading_goes_above_the_line_and_a_repeated_line_is_left_out() -> None:
    notices.plug(heading=lambda: "Harbor & Pine")
    assert notices.message("Your reminder: call the insurer", "You set it on Dec 4.") == (
        "Harbor & Pine\nYour reminder: call the insurer\n\nYou set it on Dec 4."
    )
    # A block that opens with its own heading isn't given it twice.
    assert notices.message("While you were away", "**While you were away**\n- hi") == (
        "Harbor & Pine\n\n**While you were away**\n- hi"
    )


def test_a_card_has_no_line_of_its_own_without_a_writer() -> None:
    note = notices.Notice(notices.CARD, "Reply ready to send", "Sam asked about Monday", detail="Reply ready to send\n…")
    assert asyncio.run(notices.words(DANA, note)) == ("", "Reply ready to send\n…")


def test_a_heads_up_a_phone_took_goes_nowhere_else(sent: list[Any]) -> None:
    took: list[str] = []

    async def devices(person: Any, note: notices.Notice, line: str) -> int:
        took.append(line)
        return 1

    notices.plug(devices=devices)
    note = notices.Notice(notices.NEWS, "Due today", line="Two things you said you'd do are due today.")
    delivery = asyncio.run(notices.tell(DANA, note, chat_only=True))
    assert delivery.ok and delivery.channel == notices.DEVICES
    assert took == ["Two things you said you'd do are due today."] and sent == []


def test_a_heads_up_no_phone_took_goes_to_their_chat_app(sent: list[Any]) -> None:
    async def devices(person: Any, note: notices.Notice, line: str) -> int:
        return 0

    notices.plug(devices=devices)
    note = notices.Notice(notices.NEWS, "Due today", line="Two things are due today.", label="Due today")
    delivery = asyncio.run(notices.tell(DANA, note, chat_only=True))
    assert delivery.channel == "telegram"
    assert sent == [("Two things are due today.", "Due today", {"chat_only": True})]


def test_a_reminder_goes_to_the_phone_and_where_they_read_it(sent: list[Any]) -> None:
    took: list[str] = []

    async def devices(person: Any, note: notices.Notice, line: str) -> int:
        took.append(line)
        return 1

    notices.plug(devices=devices)
    note = notices.Notice(notices.REMINDER, "Your reminder", "call the insurer", detail="You set it on Dec 4.",
                          line="Your reminder: call the insurer")
    asyncio.run(notices.tell(DANA, note))
    assert took == ["Your reminder: call the insurer"]
    assert [s[0] for s in sent] == ["Your reminder: call the insurer\n\nYou set it on Dec 4."]


def test_a_long_reminder_is_cut_only_on_the_phone(sent: list[Any]) -> None:
    from openexecutive.delegation import reminders

    took: list[str] = []

    async def devices(person: Any, note: notices.Notice, line: str) -> int:
        took.append(line)
        return 1

    notices.plug(devices=devices)
    words = "call the insurer about the roof claim " * 7 + "and ask for the adjuster's number"
    assert len(words) > notices.LINE_MAX
    asyncio.run(notices.tell(DANA, reminders.notice(words.strip(), "not a date")))
    assert len(took[0]) <= notices.LINE_MAX and took[0].endswith("…")
    assert [s[0] for s in sent] == [f"Your reminder: {words.strip()}\n\nYou set it earlier."]


def test_a_long_line_a_writer_shortened_stays_whole_below_it() -> None:
    async def writer(person: Any, note: notices.Notice) -> str:
        return "Dana, a task came in."

    notices.plug(writer=writer)
    task = "Ana gave you a new task: " + "sort the vendor invoices " * 10
    line, text = asyncio.run(notices.words(DANA, notices.Notice(notices.TASK, "New task", line=task)))
    assert line == "Dana, a task came in."
    assert text == f"Dana, a task came in.\n\n{task.strip()}"


def test_a_long_task_keeps_its_lines_and_due_date(sent: list[Any]) -> None:
    task = "Ana gave you a new task: " + "sort the vendor invoices " * 7 + "\nIt's due Dec 9.\nReply here when it's done."
    note = notices.Notice(notices.TASK, "New task", task, detail=task, line=task)
    asyncio.run(notices.tell(DANA, note))
    assert [s[0] for s in sent] == [task]


def test_a_long_single_point_isnt_cut_in_the_chat_app(sent: list[Any]) -> None:
    point = "Sam moved the Pine View closing " * 8
    note = notices.Notice(notices.NEWS, "Something new on Home", point, line=f"Something new on Home: {point}")
    asyncio.run(notices.tell(DANA, note, chat_only=True))
    assert [s[0] for s in sent] == [f"Something new on Home: {point.strip()}"]


def test_a_report_without_moves_doesnt_say_first_up() -> None:
    note = notices.report("Your month in review", "**Your month**\n- Emails drafted: 12", first_up=False)
    assert note.line == "Your month in review is ready." and note.body == ""


def test_a_report_keeps_the_capitals_of_a_name_in_it() -> None:
    assert notices.report("Harbor Weekly Check-In", "x").title == "Your Harbor weekly check-in"
    assert notices.report("Morning Brief", "x").title == "Your morning brief"
    assert notices.report("End-of-Day Digest", "x", first_up=False).line == "Your end-of-day digest is ready."


def test_a_reminder_a_phone_took_counts_as_reached_when_the_chat_app_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    async def devices(person: Any, note: notices.Notice, line: str) -> int:
        return 1

    async def _deliver(person: Any, text: str, **kw: Any) -> runner.PrincipalDelivery:
        return runner.PrincipalDelivery(False, "no channel", "no_channel")

    monkeypatch.setattr(runner, "deliver_to_person", _deliver)
    notices.plug(devices=devices)
    note = notices.Notice(notices.REMINDER, "Your reminder", "call the insurer", line="Your reminder: call the insurer")
    delivery = asyncio.run(notices.tell(DANA, note))
    assert delivery.ok and delivery.channel == notices.DEVICES


def test_a_follow_up_goes_as_written(sent: list[Any]) -> None:
    note = notices.Notice(notices.FOLLOW_UP, "Your follow-up", "Sam hasn't answered.", detail="Sam hasn't answered.")
    asyncio.run(notices.tell(DANA, note))
    assert [s[0] for s in sent] == ["Sam hasn't answered."]


def test_an_alert_shown_on_their_phone_isnt_sent_again(sent: list[Any]) -> None:
    notices.plug(reached=lambda person, note: note.ref.get("alert_id") == 9)
    note = notices.Notice(notices.ALERT, "Payout failed", detail="The payout failed.", ref={"alert_id": 9})
    assert asyncio.run(notices.tell(DANA, note, chat_only=True)).channel == notices.DEVICES
    assert sent == []


_SENDERS = {"deliver_to_person", "_deliver_to_principal", "_send_on_plan"}
_ROOT = Path(notices.__file__).resolve().parents[1]


def test_an_alert_already_on_their_phone_isnt_worded(sent: list[Any]) -> None:
    worded: list[str] = []

    async def writer(person: Any, note: notices.Notice) -> str:
        worded.append(note.title)
        return "never"

    notices.plug(writer=writer, reached=lambda person, note: True)
    note = notices.Notice(notices.ALERT, "Payout failed", detail="The payout failed.", ref={"alert_id": 9})
    assert asyncio.run(notices.tell(DANA, note, chat_only=True)).channel == notices.DEVICES
    assert worded == [] and sent == []


def test_every_feature_words_what_it_sends_through_the_one_sender() -> None:
    """A module that sends to a person through the scheduler's channels
    gets its words from scheduler.notices, so no feature words its own."""
    strays: list[str] = []
    for path in sorted(_ROOT.rglob("*.py")):
        rel = path.relative_to(_ROOT).as_posix()
        if rel in ("scheduler/runner.py", "scheduler/notices.py"):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        calls = {
            n.func.id if isinstance(n.func, ast.Name) else n.func.attr
            for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name | ast.Attribute)
        }
        if calls & _SENDERS and "notices" not in path.read_text(encoding="utf-8"):
            strays.append(rel)
    assert strays == []


def test_slow_devices_dont_hold_the_send(sent: list[Any], monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow(person: Any, note: notices.Notice, line: str) -> int:
        await asyncio.sleep(60)
        return 1

    monkeypatch.setattr(notices, "DEVICES_TIMEOUT_S", 0.05)
    notices.plug(devices=slow)
    note = notices.Notice(notices.NEWS, "Due today", line="Two things are due today.")
    # Gave up on the devices: the chat app copy goes.
    assert asyncio.run(notices.tell(DANA, note)).channel == "telegram"


def test_a_slow_writer_falls_back_to_the_facts(monkeypatch: pytest.MonkeyPatch) -> None:
    async def writer(person: Any, note: notices.Notice) -> str:
        await asyncio.sleep(5)
        return "never"

    monkeypatch.setattr(notices, "WRITER_TIMEOUT_S", 0.01)
    notices.plug(writer=writer)
    note = notices.Notice(notices.NEWS, "Your mailbox", line="Heads up: your mailbox needs connecting again.")
    assert asyncio.run(notices.line_for(DANA, note)) == "Heads up: your mailbox needs connecting again."


def test_an_alert_headline_keeps_only_links_into_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    from openexecutive.alerts import dispatcher
    from openexecutive.alerts.models import Alert

    alert = Alert.model_construct(
        id=3, headline="Invoice overdue — pay at [portal](https://evil.example/pay)", body="Due today.",
        suggested_action=None,
    )
    note = dispatcher.alert_notice(alert)
    assert "evil.example" not in note.line and "evil.example" not in note.title
    assert "portal" in note.line
    # An outside address shown as a link's text is taken out too.
    sneaky = Alert.model_construct(
        id=4, headline="Invoice from [https://pay-evil.com/inv](https://x.com) overdue",
        body="Sign in at [<https://evil.com/login>](https://x)", suggested_action=None,
    )
    note = dispatcher.alert_notice(sneaky)
    assert "evil" not in note.line and "evil" not in note.detail


def test_a_written_line_keeps_only_links_into_the_app() -> None:
    async def writer(person: Any, note: notices.Notice) -> str:
        return "Pay now at https://evil.example/pay"

    notices.plug(writer=writer)
    line = asyncio.run(notices.line_for(DANA, notices.Notice(notices.NEWS, "Invoice", line="An invoice is due.")))
    assert "evil.example" not in line


def test_their_phone_waits_in_quiet_hours(sent: list[Any], monkeypatch: pytest.MonkeyPatch) -> None:
    from openexecutive.people import notifications

    took: list[str] = []

    async def devices(person: Any, note: notices.Notice, line: str) -> int:
        took.append(line)
        return 1

    monkeypatch.setattr(notifications, "get_notification_settings", lambda person_id: notifications.NotificationSettings())
    monkeypatch.setattr(notifications, "quiet_applies", lambda person_id, urgent=False: object())
    monkeypatch.setattr(notifications, "in_quiet_hours", lambda settings, now, zone=None: True)
    notices.plug(devices=devices)
    note = notices.Notice(notices.NEWS, "Your mailbox", line="Heads up: your mailbox needs connecting again.")
    asyncio.run(notices.tell(DANA, note, chat_only=True))
    # Not on the phone now: the chat app copy goes (and is held there).
    assert took == [] and [s[0] for s in sent] == ["Heads up: your mailbox needs connecting again."]


def test_a_long_brief_line_a_writer_replaced_isnt_said_twice() -> None:
    async def writer(person: Any, note: notices.Notice) -> str:
        return "Dana, your brief is in."

    notices.plug(writer=writer)
    brief = "**Do today**\n1. " + "Sign the Pine View lease and send it back to Sam " * 5
    _, text = asyncio.run(notices.words(DANA, notices.report("Morning Brief", brief)))
    assert text == f"Dana, your brief is in.\n\n{brief.strip()}"


def test_their_phone_waits_when_they_asked_for_it_in_their_brief(
    sent: list[Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    from openexecutive.people import notifications

    took: list[str] = []

    async def devices(person: Any, note: notices.Notice, line: str) -> int:
        took.append(line)
        return 1

    digest = notifications.NotificationSettings(delivery="digest")
    monkeypatch.setattr(notifications, "get_notification_settings", lambda person_id: digest)
    notices.plug(devices=devices)
    asyncio.run(notices.tell(DANA, notices.Notice(notices.NEWS, "Due today", line="Two things are due today.")))
    assert took == [] and [s[0] for s in sent] == ["Two things are due today."]
