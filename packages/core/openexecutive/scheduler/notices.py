"""One sender for what the Executive tells a person outside a chat turn.

A brief, a card waiting on them, an alert, a reminder, a follow-up, a short
heads-up ("your mailbox needs connecting again"): each feature hands over
only the facts, as a :class:`Notice`, and this module does the rest, so no
two features word the same kind of thing differently:

- the opening line: one plain sentence saying what this is and, when they
  need to do something, what. Every channel opens with the same line, so the
  person reads the same words wherever it reaches them;
- what goes under it where there is room to read it (a chat app, email):
  the brief itself, the card, the alert's details;
- where it goes. A chat app or email always gets reports, briefs, follow-ups
  and reminders, the things read there. A short heads-up, a card or an
  alert goes to the chat app only when nothing else told them already (a
  phone or browser notification, where an install adds one).

An install can plug in its own opening line (``plug(writer=...)``), its own
devices (``devices``: a phone or browser notification, returning how many
took it), the check that one already reached them (``reached``), and a
heading for chat app messages (``heading``). Without them the line is put
together from the facts and only chat apps and email are used.

Sending itself stays in ``scheduler.runner`` (``deliver_to_person`` and the
channels it tries). Never raises from a send: a failure is returned as a
not-ok delivery.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, Literal

if TYPE_CHECKING:
    from openexecutive.scheduler.runner import PrincipalDelivery

logger = logging.getLogger(__name__)

# What a notice is, which says where it goes (``_POLICY``).
REPORT: Final = "report"        # a brief, a digest, a monthly summary: read in full
CARD: Final = "card"            # a card waiting on them (its buttons go with it)
ALERT: Final = "alert"          # something urgent on Home
REMINDER: Final = "reminder"    # a reminder they set
FOLLOW_UP: Final = "follow_up"  # a follow-up they asked for: the message is the content
NEWS: Final = "news"            # a short heads-up that needs no reading beyond its line
AWAY: Final = "away"            # messages kept for after their quiet hours
TASK: Final = "task"            # a task a teammate gave them: answered in their chat app

Kind = Literal["report", "card", "alert", "reminder", "follow_up", "news", "away", "task"]

# The channel used when a phone or browser took it and nothing else went.
DEVICES = "devices"

# How long an opening line may be; a written one is cut to this.
LINE_MAX = 200
# How long a send waits on the devices before it goes on without them.
DEVICES_TIMEOUT_S = 10.0
# How long a plugged-in writer may take before the line is put together
# from the facts instead.
WRITER_TIMEOUT_S = 15.0


@dataclass(frozen=True)
class _Policy:
    # Whether a phone or browser notification goes too (``devices``). Cards
    # and alerts reach devices on their own, outside this module.
    devices: bool
    # Whether the chat app or email copy goes only when nothing else
    # reached them (``devices`` took it, or ``reached`` says so).
    only_when_missed: bool
    # Whether the opening line goes above the message in a chat app or
    # email. A follow-up is the Executive's own message: it goes as written.
    opens: bool = True
    # Whether a line is put together from the facts when no writer wrote
    # one. A card opens with its own heading already.
    plain_line: bool = True


_POLICY: dict[str, _Policy] = {
    REPORT: _Policy(devices=False, only_when_missed=False),
    CARD: _Policy(devices=False, only_when_missed=True, plain_line=False),
    ALERT: _Policy(devices=False, only_when_missed=True),
    REMINDER: _Policy(devices=True, only_when_missed=False),
    FOLLOW_UP: _Policy(devices=True, only_when_missed=False, opens=False),
    NEWS: _Policy(devices=True, only_when_missed=True),
    AWAY: _Policy(devices=False, only_when_missed=False),
    TASK: _Policy(devices=True, only_when_missed=False),
}

_EMPTY: Mapping[str, Any] = MappingProxyType({})


@dataclass(frozen=True)
class Notice:
    """What a feature hands over: the facts, never the words."""

    kind: Kind
    # What this is, short: "Your morning brief", "Reply ready to send".
    title: str
    # The one fact that matters most: "First up: sign the lease".
    body: str = ""
    # Markdown shown under the line where there is room (a chat app, email).
    detail: str = ""
    # The line when no writer is plugged in, or it can't write one. Empty:
    # put together from ``title`` and ``body``.
    line: str = ""
    # The email's subject; ``title`` when empty.
    label: str = ""
    # What it is about, for a device's tap and ``reached``: ``decision_id``,
    # ``alert_id``, ``run_id``, ``session_id``.
    ref: Mapping[str, Any] = field(default_factory=dict)


# Words of a report's name said in lower case ("Morning Brief" reads "your
# morning brief"); any other word (a name, "Harbor") keeps its capitals.
_PLAIN_WORDS: Final = frozenset({
    "brief", "digest", "review", "summary", "report", "update", "check-in", "check", "in", "of", "for",
    "the", "your", "morning", "evening", "daily", "weekly", "monthly", "month", "week", "day", "client",
    "clients", "team", "teammate", "end", "start", "ahead",
})


def report(
    name: str, text: str, *, label: str = "", ref: Mapping[str, Any] | None = None, first_up: bool = True,
) -> Notice:
    """A brief, digest or summary called ``name`` ("Morning Brief"), whose
    whole ``text`` goes under the line: "Your morning brief is ready. First
    up: <its first move>" (``briefing.top_line``). ``first_up=False`` for a
    report without moves to make (a month's counts): "<name> is ready."."""
    from openexecutive.briefing.top_line import top_line

    name = _one_line(name) or "Update"
    # "Morning Brief" reads "Your morning brief"; a word in capitals stays.
    said = " ".join(
        "-".join(p.lower() if p.lower() in _PLAIN_WORDS else p for p in w.split("-")) for w in name.split()
    )
    title = said[0].upper() + said[1:] if said.startswith("your ") else f"Your {said}"
    top = top_line(text) if first_up else ""
    body = f"First up: {top}" if top else ""
    line = f"{title} is ready.{f' {body}' if body else ''}"
    return Notice(REPORT, title, body, detail=text, line=line, label=label or name, ref=ref or _EMPTY)


Writer = Callable[[Any, Notice], Awaitable[str]]
Devices = Callable[[Any, Notice, str], Awaitable[int]]
Reached = Callable[[Any, Notice], bool]
Heading = Callable[[], str]

_writer: Writer | None = None
_devices: Devices | None = None
_reached: Reached | None = None
_heading: Heading | None = None


def plug(
    *,
    writer: Writer | None = None,
    devices: Devices | None = None,
    reached: Reached | None = None,
    heading: Heading | None = None,
) -> None:
    """Plug in an install's own parts (see the module's docstring). Each one
    given replaces the one before; the others stay."""
    global _writer, _devices, _reached, _heading
    if writer is not None:
        _writer = writer
    if devices is not None:
        _devices = devices
    if reached is not None:
        _reached = reached
    if heading is not None:
        _heading = heading


def unplug() -> None:
    """Back to the built-in parts (tests)."""
    global _writer, _devices, _reached, _heading
    _writer = _devices = _reached = _heading = None


def _one_line(text: str) -> str:
    return " ".join(str(text or "").split())


def _cut(text: str) -> str:
    return text if len(text) <= LINE_MAX else text[: LINE_MAX - 1].rstrip() + "…"


def plain(title: str, body: str) -> str:
    """The line put together from the facts: the title, then the body when
    it adds something."""
    head, rest = _one_line(title), _one_line(body)
    if rest.startswith(head):
        rest = rest[len(head):].lstrip(" .:-–—")
    if not head:
        return _cut(rest)
    if not rest:
        return _cut(head)
    return _cut(f"{head}{'' if head[-1] in '.?!:' else '.'} {rest}")


def fallback(notice: Notice) -> str:
    """The line when nothing writes one: ``notice.line``, else one put
    together from its facts where its kind has one ("" for a card)."""
    if notice.line.strip():
        return _cut(_one_line(notice.line))
    return plain(notice.title, notice.body) if _POLICY[notice.kind].plain_line else ""


async def line_for(person: Any, notice: Notice) -> str:
    """The opening line for ``person``: the plugged-in writer's, else
    ``fallback``. Never raises."""
    if _writer is not None:
        try:
            from openexecutive.alerts.card_refs import keep_app_links

            # A written line can quote outside mail: only app links stay.
            said = await asyncio.wait_for(_writer(person, notice), timeout=WRITER_TIMEOUT_S)
            written = _cut(_one_line(keep_app_links(said)))
            if written:
                return written
        except Exception:
            logger.warning("notices: the writer failed; using the facts", exc_info=True)
    return fallback(notice)


def message(line: str, detail: str) -> str:
    """A chat app's or email's text: the heading (an install's, e.g. the
    company's name), the line, then the detail. The line is left out when
    the detail already opens with it."""
    heading = ""
    if _heading is not None:
        try:
            heading = _one_line(_heading())
        except Exception:
            logger.warning("notices: the heading failed", exc_info=True)
    body = detail.strip()
    line = line.strip()
    if line and _one_line(body).lstrip("*#_ ").startswith(line.rstrip(".:")):
        line = ""
    top = "\n".join(p for p in (heading, line) if p)
    return "\n\n".join(p for p in (top, body) if p)


async def words(person: Any, notice: Notice) -> tuple[str, str]:
    """The opening line and the chat app's or email's text, for a caller
    that sends on its own path (a brief through ``_deliver_to_principal``)."""
    line = await line_for(person, notice)
    opens = _POLICY[notice.kind].opens
    shown, detail = line, notice.detail
    # A feature's own line longer than a notification holds (a long
    # reminder, a task's words) is cut for the phone, never for the chat
    # app or email: there it is whole, as the line or above the detail.
    own = _one_line(notice.line)
    if len(own) > LINE_MAX:
        if line == _cut(own):
            shown = own
        elif notice.kind != REPORT and own not in _one_line(detail):
            # A report's detail is the whole brief already; its own line is
            # only an opener, never said twice.
            detail = f"{own}\n\n{detail}".strip()
    return line, message(shown if opens else "", detail or ("" if opens else shown))


async def principal_words(notice: Notice) -> str:
    """``words``' text for the principal, for a brief or digest sent through
    ``scheduler.runner._deliver_to_principal``. Never raises: without a
    principal to read, the line is put together from the facts."""
    try:
        from openexecutive.people.store import find_principal_person

        principal = find_principal_person()
    except Exception:
        logger.warning("notices: couldn't read the principal", exc_info=True)
        principal = None
    return (await words(principal, notice))[1]


async def to_devices(person: Any, notice: Notice, line: str | None = None) -> int:
    """``notice`` to ``person``'s phones and browsers, where an install has
    them. How many took it; 0 without devices. Never raises."""
    if _devices is None or person is None:
        return 0
    try:
        said = line if line is not None else await line_for(person, notice)
        return int(await asyncio.wait_for(_devices(person, notice, said), timeout=DEVICES_TIMEOUT_S))
    except Exception:
        logger.warning("notices: devices failed for a %s", notice.kind, exc_info=True)
        return 0


_soon: set[asyncio.Task[int]] = set()


def to_devices_soon(person: Any, notice: Notice) -> None:
    """``to_devices`` apart from the caller, for one that has already sent
    the message and must finish now (a scheduled run marks itself done, so a
    restart while the devices are slow never sends it twice). Never raises."""
    if _devices is None or person is None:
        return
    try:
        task = asyncio.get_running_loop().create_task(to_devices(person, notice), name="notice-devices")
    except RuntimeError:
        logger.warning("notices: no loop to tell the devices of a %s", notice.kind)
        return
    _soon.add(task)
    task.add_done_callback(_soon.discard)


async def reached(person: Any, notice: Notice) -> bool:
    """Whether a phone or browser notification already told ``person`` of
    ``notice`` (an install's ``reached``, off the event loop, since it may
    read a database). Never raises; False when unknown."""
    if _reached is None or person is None:
        return False
    try:
        return bool(await asyncio.wait_for(
            asyncio.to_thread(_reached, person, notice), timeout=DEVICES_TIMEOUT_S,
        ))
    except Exception:
        logger.warning("notices: couldn't tell whether a %s reached them", notice.kind, exc_info=True)
        return False


def _quiet_now(person: Any) -> bool:
    """Whether ``person`` is in their own quiet hours now, or asked for
    these in their brief (``people.notifications``). Never raises; False
    when unknown."""
    try:
        from openexecutive.people.notifications import (
            get_notification_settings,
            in_quiet_hours,
            quiet_applies,
        )

        person_id = getattr(person, "id", None)
        if person_id is None:
            return False
        # They asked for these in their brief: the held copy is the one.
        if get_notification_settings(person_id).delivery == "digest":
            return True
        settings = quiet_applies(person_id)
        return settings is not None and in_quiet_hours(settings, datetime.now(UTC))
    except Exception:
        logger.warning("notices: couldn't read quiet hours", exc_info=True)
        return False


async def tell(
    person: Any, notice: Notice, *, first: str | None = None,
    chat_only: bool = False, email_only: bool = False,
) -> PrincipalDelivery:
    """Tell ``person`` of ``notice``: its devices where its kind has them,
    then a chat app or email (``scheduler.runner.deliver_to_person``, with
    ``first``, ``chat_only`` and ``email_only`` as there) unless its kind
    goes there only when nothing else reached them. Never raises."""
    from openexecutive.scheduler.runner import PrincipalDelivery, deliver_to_person

    try:
        policy = _POLICY[notice.kind]
        shown = f"{DEVICES} → person {getattr(person, 'id', None)}"
        # Already on their phone: nothing to word or send.
        if policy.only_when_missed and await reached(person, notice):
            return PrincipalDelivery(True, shown, "delivered", DEVICES)
        line, text = await words(person, notice)
        # In their quiet hours the phone waits too: the chat app copy is
        # held until they end (people.held_messages), and that is the copy.
        took = (
            await to_devices(person, notice, line)
            if policy.devices and not email_only and not _quiet_now(person) else 0
        )
        if policy.only_when_missed and took:
            return PrincipalDelivery(True, f"{DEVICES} → person {getattr(person, 'id', None)}", "delivered", DEVICES)
        # Only what was asked for, as the feature itself would have sent it.
        options: dict[str, Any] = {}
        if first is not None:
            options["first"] = first
        if chat_only:
            options["chat_only"] = True
        if email_only:
            options["email_only"] = True
        delivery = await deliver_to_person(person, text, label=notice.label or notice.title, **options)
        if not delivery.ok and took:
            # Their phone or browser has it: it reached them, so a retry
            # never tells them again.
            return PrincipalDelivery(True, f"{DEVICES} → person {getattr(person, 'id', None)}", "delivered", DEVICES)
        return delivery
    except Exception as exc:
        logger.exception("notices: a %s didn't go", notice.kind)
        return PrincipalDelivery(False, f"{type(exc).__name__}: {exc}"[:200], "send_failed")


__all__ = [
    "ALERT",
    "CARD",
    "DEVICES",
    "FOLLOW_UP",
    "AWAY",
    "NEWS",
    "REMINDER",
    "REPORT",
    "TASK",
    "Notice",
    "fallback",
    "line_for",
    "message",
    "plain",
    "plug",
    "principal_words",
    "report",
    "reached",
    "tell",
    "to_devices",
    "to_devices_soon",
    "unplug",
    "words",
]
