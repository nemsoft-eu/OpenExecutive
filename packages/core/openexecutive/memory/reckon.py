"""Reckoning a date or a sum in code, from what the person said.

What the Executive keeps as the person's word must be theirs, so a stored
figure has to be one they wrote. Some figures are worked out from theirs:
"three weeks from today" is a date, "$25 a head for 8" is $200. The model
names the working; this module does it, so what is kept is right by
construction and never the model's guess:

- ``resolve_when`` turns a time they named ("three weeks from today", "in
  10 days", "next Friday", "two weeks from this Friday", "tomorrow") into a date, counted from when they
  said it, in the workspace's zone.
- ``calculate`` does a sum over numbers ("25 * 8", "2400 / 2"), with only
  + - * / and brackets.
- ``dates_in`` finds every such time in a message, for a check that only
  has the text (the look-back).
"""

from __future__ import annotations

import ast
import calendar
import operator
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timedelta

_UNITS = {"day": 1, "week": 7, "fortnight": 14}
_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30,
}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_ONES = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
# Number words this module doesn't read: a count right after one of them is
# part of a bigger number ("a hundred and one days"), so it names no time.
_NUMBERISH = re.compile(
    r"(?:\d|\b(?:" + "|".join(list(_TENS) + _ONES + ["ten", "eleven", "twelve", "hundred", "thousand", "hundred and", "thousand and"]) + r"))[\s-]*$"
)
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_DAYS_RE = "|".join(_WEEKDAYS)
_COMPOUND = r"(?:" + "|".join(_TENS) + r")[\s-](?:" + "|".join(_ONES) + r")"
_COUNT = r"(\d{1,3}|" + _COMPOUND + "|" + "|".join(_TENS) + "|" + "|".join(sorted((re.escape(w) for w in _WORDS), key=len, reverse=True)) + r")"
_UNIT = r"(days?|weeks?|fortnights?|months?|years?)"
# "in 3 weeks", "three weeks from today", "10 days from now", "two weeks out",
# "a week ago". A bare "3 weeks" says how long, not when.
_SPAN = re.compile(
    rf"(?<![\w.,-])(?:(in)\s+{_COUNT}\s+{_UNIT}|{_COUNT}\s+{_UNIT}\s+(from\s+(?:today|now)|out|ago|from\s+tomorrow))\b"
)
# "2.5 weeks from today": a part count names no day this can work out, and
# its "today" isn't the time they named.
_PART_SPAN = re.compile(rf"\d+[.,]\d+\s+{_UNIT}\s+(?:from\s+(?:today|now|tomorrow)|out|ago)")
# A count that is part of a fraction or a range names no one day: "half a
# week from now", "two to three weeks from now", "in a week or two", "one
# or two days from now".
_RANGE_BEFORE = re.compile(rf"(?:\bhalf(?:\s+of)?|\b{_COUNT}\s*(?:to|or|-|\u2013))\s*$")
_RANGE_AFTER = re.compile(rf"^\s*(?:or|to|-|\u2013)\s*(?:{_COUNT}|so|more|less)\b")
# One piece of a longer length names no one day by itself: "three weeks
# and two days from today", "in 1 week and 2 days", "in a week and a half".
_PIECE_BEFORE = re.compile(rf"\b{_COUNT}\s+{_UNIT}\s*(?:,|and|plus|&)?\s*$")
_PIECE_AFTER = re.compile(rf"^\s*(?:,|and|plus|&)\s*(?:{_COUNT}\s+{_UNIT}|(?:a\s+)?half)\b")
# A day something else is counted from ("... from today", "... after
# tomorrow"), not the day it names.
_COUNTED_FROM = re.compile(r"\b(?:from|after|since|before)\s+(?:this\s+)?$")
# "in two weeks" followed by "from Friday": counted from which day.
_THEN_FROM_DAY = re.compile(rf"^[\s,]+(?:from|after)\s+(?:(?:next|this|coming)\s+)?(?:{_DAYS_RE})\b(?!['\u2019])")
# "... from Friday the 18th", "from Friday, December 18", "from Friday
# week", "from Friday next week", "from Friday after next", "from Friday of
# the week after": words right after the weekday that say which one, so it
# isn't taken as this week's. Only words that pick a week or a date count:
# "two weeks from Friday may be too late" keeps its date.
_ORDINALS = (
    "first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|eleventh|twelfth|thirteenth|"
    "fourteenth|fifteenth|sixteenth|seventeenth|eighteenth|nineteenth|twentieth|twenty[- ]\\w+|"
    "thirtieth|thirty[- ]first"
)
_MONTHS_RE = "|".join(sorted({m.casefold() for m in [*calendar.month_name[1:], *calendar.month_abbr[1:], "Sept"]},
                             key=len, reverse=True))
_WHICH_WEEKDAY = re.compile(
    rf"^[\s,]*(?:\d|the\s+(?:\d|(?:{_ORDINALS})\b)|of\s+(?:the|next|this)\s+(?:\w+\s+)?week\b|after\s+next\b|"
    rf"next\s+week\b|week\b|(?:{_MONTHS_RE})\.?\s*\d)"
)
# "... from Friday or Saturday": counted from one of two days.
_OR_WEEKDAY = re.compile(
    rf"^\s*,?\s*(?:or|to|-|\u2013|/|&|and|through|thru|until|till)\s*(?:the\s+)?"
    rf"(?:{_DAYS_RE}|next|following|one after)\b"
)
_NEXT_DAY = re.compile(r"\b(next|this|coming)\s+(" + "|".join(_WEEKDAYS) + r")\b")
# "two weeks from this Friday", "10 days after next Friday": a length counted
# from a weekday, which is worked out as that weekday is, then counted on.
_FROM_DAY = re.compile(
    rf"(?<![\w.,-]){_COUNT}\s+{_UNIT}\s+(?:from|after)\s+(?:(next|this|coming)\s+)?({_DAYS_RE})\b(?!['\u2019])"
)
_DAY = re.compile(r"\b(day after tomorrow|tomorrow|today|tonight|yesterday)\b")
# A day named as one of two: "tomorrow or the day after", "today or
# tomorrow", "the day before or yesterday".
_DAY_OR = re.compile(r"^\s*(?:or|to|-|\u2013)\s")
_OR_DAY = re.compile(r"\s(?:or|to|-|\u2013)\s*$")
# A weekday said right beside a time ("the Friday three weeks from today",
# "tomorrow, Tuesday"): the time must fall on it.
_DAYS = "|".join(_WEEKDAYS)
_DAY_BEFORE = re.compile(rf"(?<!next )(?<!this )(?<!coming )\b({_DAYS})\b[\s,]*(?:(?:on|is|which is|that's|the)\s+)?$")
_DAY_AFTER = re.compile(rf"^[\s,(]*(?:(?:on|a|the|which is|that's|so)\s+)?({_DAYS})\b")


# The messages being read after the fact (a conversation review) and when
# each was said, so a time they named counts from when they said it, not
# from when the review runs. Empty in a live turn: it counts from now.
_SAID: ContextVar[tuple[tuple[str, datetime], ...]] = ContextVar("reckon_said", default=())


@contextmanager
def said_at(messages: list[tuple[str, datetime]]) -> Iterator[None]:
    """While reading these earlier messages, count from when each was said."""
    token = _SAID.set(tuple(messages))
    try:
        yield
    finally:
        _SAID.reset(token)


def _plain(text: str) -> str:
    return " ".join(text.casefold().replace("\u2019", "'").replace("\u2018", "'").split())


def when_said(phrase: str, default: datetime) -> datetime | None:
    """When the message holding ``phrase`` was said; ``default`` in a live
    turn (nothing being read after the fact), and None when earlier messages
    are being read and none holds it, or messages said on different days
    hold it, so a date is never counted from the wrong day."""
    said = _SAID.get()
    if not said:
        return default
    holding = [at for text, at in said if named_in(phrase, text)]
    if not holding or len({local_day(at) for at in holding}) > 1:
        return None
    return holding[-1]


def named_in(phrase: str, text: str) -> bool:
    """Whether ``phrase`` is in ``text`` and each time it names is a whole
    time ``text`` names ("13 weeks from today", never the "3 weeks from
    today" inside it; "day after tomorrow", never its "tomorrow")."""
    key, whole = _plain(phrase), _plain(text)
    if not key or key not in whole:
        return False
    anyday = date(2000, 1, 3)
    named = {m for m, _ in _resolve(whole, anyday, wording=True)[0]}
    own = [m for m, _ in _resolve(key, anyday, wording=True)[0]]
    return bool(own) and all(m in named for m in own)


def _day_beside(text: str, start: int, end: int) -> int | None:
    """The weekday said right beside ``text[start:end]``, if any."""
    m = _DAY_BEFORE.search(text[:start]) or _DAY_AFTER.search(text[end:])
    return _WEEKDAYS.index(m.group(1)) if m else None


def weekday_against(phrase: str, text: str, day: date) -> bool:
    """Whether ``text`` says ``phrase`` beside a weekday ``day`` doesn't fall
    on ("the Friday three weeks from today" when that is a Sunday)."""
    key, whole = _plain(phrase), _plain(text)
    at = whole.find(key) if key else -1
    while at >= 0:
        beside = _day_beside(whole, at, at + len(key))
        if beside is not None and beside != day.weekday():
            return True
        at = whole.find(key, at + 1)
    return False


def said_texts() -> list[str]:
    """The earlier messages being read, when a review reads them; [] live."""
    return [text for text, _ in _SAID.get()]


def local_day(said_at: datetime) -> date:
    """The day ``said_at`` falls on where the person is (the workspace's
    zone; UTC when it can't be read)."""
    try:
        from openexecutive.memory.workspace_settings import get_user_timezone

        return said_at.astimezone(get_user_timezone()).date()
    except Exception:  # noqa: BLE001 - a day in UTC beats none.
        return said_at.date()


def _count(raw: str) -> int:
    if raw.isdigit():
        return int(raw)
    if raw in _WORDS:
        return _WORDS[raw]
    tens, _, ones = raw.replace("-", " ").partition(" ")
    return _TENS[tens] + (_ONES.index(ones) + 1 if ones else 0)


def _add_months(day: date, months: int) -> date:
    month = day.month - 1 + months
    year, month = day.year + month // 12, month % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def _shift(day: date, count: int, unit: str) -> date:
    unit = unit.rstrip("s")
    if unit == "month":
        return _add_months(day, count)
    if unit == "year":
        return _add_months(day, 12 * count)
    return day + timedelta(days=count * _UNITS[unit])


def _ahead(kind: str, weekday: str, today: date, wording: bool) -> int | None:
    """How many days ahead "next/this/coming ``weekday``" is from ``today``,
    or None when it may be either of two days."""
    ahead = (_WEEKDAYS.index(weekday) - today.weekday()) % 7
    if kind == "next" and ahead == 0:
        return 7
    if not wording and kind == "next" and (today.weekday() + ahead <= 6 or today.weekday() == 6):
        # Later this same week: "next Friday" said on a Thursday may mean
        # tomorrow or the week after, so it names no one day. Said on a
        # Sunday, where many count the week from, it is the same.
        return None
    if kind == "this" and today.weekday() + ahead > 6 and today.weekday() != 6:
        # Already gone by this week: "this Monday" said on a Wednesday
        # may be the one just past or the one ahead, so no one day.
        # (Said on a Sunday, where many count the week from, it is ahead.)
        return None
    return ahead


def _resolve(text: str, today: date, *, wording: bool = False) -> tuple[list[tuple[str, date]], bool]:
    """Each time named in ``text`` (casefolded), with its date, and whether
    any time named there was left out as one this can't work out (a range,
    a day counted from, a "next Friday" that may mean either week).
    ``wording`` only asks which words name a time, so a "next Friday" is
    kept whatever day ``today`` is (its date is then not the point)."""
    found: list[tuple[str, date]] = []
    skipped = False
    taken: list[tuple[int, int]] = [(m.start(), m.end()) for m in _PART_SPAN.finditer(text)]
    for m in _SPAN.finditer(text):
        taken.append((m.start(), m.end()))
        if not m.group(1) and _NUMBERISH.search(text[: m.start()]):
            skipped = True  # "a hundred and one days from now": a count this can't read
            continue
        if (not m.group(1) and _RANGE_BEFORE.search(text[: m.start()])) or _RANGE_AFTER.search(text[m.end():]):
            skipped = True  # "two to three weeks from now", "in a week or two": no one day
            continue
        if (m.group(1) or m.group(6) == "out") and _THEN_FROM_DAY.search(text[m.end():]):
            skipped = True  # "in two weeks from Friday", "two weeks out from Friday": from which day
            continue
        if (not m.group(1) and _PIECE_BEFORE.search(text[: m.start()])) or _PIECE_AFTER.search(text[m.end():]):
            skipped = True  # "three weeks and two days from today": a length this can't add up
            continue
        if m.group(1):
            count, unit, tail = m.group(2), m.group(3), ""
        else:
            count, unit, tail = m.group(4), m.group(5), m.group(6) or ""
        start = today + timedelta(days=1) if "tomorrow" in tail else today
        n = _count(count) * (-1 if tail == "ago" else 1)
        day = _shift(start, n, unit)
        beside = None if wording else _day_beside(text, m.start(), m.end())
        if beside is not None and beside != day.weekday():
            skipped = True  # "the Friday three weeks from today", a Sunday: they meant some other day
            continue
        found.append((m.group(0), day))
    from_day: list[tuple[int, int]] = []
    for m in _FROM_DAY.finditer(text):
        from_day.append((m.start(), m.end()))
        if any(a < m.end() and m.start() < b for a, b in taken):
            skipped = True  # "in two weeks from Friday": two readings, no one day
            continue
        before, after = text[: m.start()], text[m.end():]
        if (_NUMBERISH.search(before) or _RANGE_BEFORE.search(before) or _PIECE_BEFORE.search(before)
                or _RANGE_AFTER.search(after) or _PIECE_AFTER.search(after) or _OR_WEEKDAY.search(after)
                or _WHICH_WEEKDAY.search(after)):
            skipped = True  # "two to three weeks from Friday", "... from Friday or so": no one day
            continue
        ahead = _ahead(m.group(3) or "this", m.group(4), today, wording)
        if ahead is None or (not wording and m.group(3) is None):
            # "two weeks from next Friday" said on a Thursday: which Friday.
            # A bare "Friday" may be the one just past ("we shipped a week
            # after Friday") or the one ahead, so only "this/next/coming
            # Friday" is counted from.
            skipped = True
            continue
        day = _shift(today + timedelta(days=ahead), _count(m.group(1)), m.group(2))
        beside = None if wording else _day_beside(text, m.start(), m.end())
        if beside is not None and beside != day.weekday():
            skipped = True  # "the Monday two weeks from this Friday": one of the two is wrong
            continue
        found.append((m.group(0), day))
    for m in _NEXT_DAY.finditer(text):
        if any(a <= m.start() < b for a, b in from_day):
            continue  # the "this Friday" of "two weeks from this Friday"
        if _COUNTED_FROM.search(text[: m.start()]):
            skipped = True  # "a hundred days from this Friday": a count this can't read
            continue
        ahead = _ahead(m.group(1), m.group(2), today, wording)
        if ahead is None:
            skipped = True
            continue
        found.append((m.group(0), today + timedelta(days=ahead)))
    for m in _DAY.finditer(text):
        if any(a <= m.start() < b for a, b in taken):
            continue  # the "today" of "three weeks from today"
        if _COUNTED_FROM.search(text[: m.start()]):
            skipped = True  # "seventeen days from today": counted from it, a count this can't read
            continue
        if _DAY_OR.search(text[m.end():]) or _OR_DAY.search(text[: m.start()]):
            skipped = True  # "tomorrow or the day after": no one day
            continue
        offset = {"today": 0, "tonight": 0, "tomorrow": 1, "day after tomorrow": 2, "yesterday": -1}[m.group(1)]
        day = today + timedelta(days=offset)
        beside = None if wording else _day_beside(text, m.start(), m.end())
        if beside is not None and beside != day.weekday():
            skipped = True  # "tomorrow, Friday" said on a Wednesday: one of the two is wrong
            continue
        found.append((m.group(0), day))
    return found, skipped


def resolve_when(phrase: str, said_at: datetime) -> date | None:
    """The date ``phrase`` names, counted from the day it was said, or None
    when it names no time this can work out, or more than one."""
    found, skipped = _resolve(" ".join(phrase.casefold().split()), local_day(said_at))
    return found[0][1] if len(found) == 1 and not skipped else None


def dates_in(text: str, said_at: datetime) -> list[date]:
    """Every date a time named in ``text`` works out to."""
    return [d for _, d in _resolve(" ".join(text.casefold().split()), local_day(said_at))[0]]


def date_numbers(day: date) -> set[str]:
    """How a date's numbers are written: its day, month and year."""
    return {str(day.day), f"{day.day:02d}", str(day.month), f"{day.month:02d}", str(day.year)}


def _date_forms(day: date) -> str:
    months = rf"(?:{calendar.month_name[day.month]}|{calendar.month_abbr[day.month]}\.?)"
    d, m, y = rf"0?{day.day}(?:st|nd|rd|th)?", rf"0?{day.month}", rf"(?:,?\s*{day.year})?"
    forms = [
        rf"{day.year}-{day.month:02d}-{day.day:02d}",
        rf"{d}\s+(?:of\s+)?{months}{y}",
        rf"{months}\s+{d}{y}",
        rf"{d}/{m}(?:/{day.year})?",
        rf"{m}/{d}(?:/{day.year})?",
    ]
    return rf"(?<![\w/-])(?:{'|'.join(forms)})(?![\w/-])"


def without_date(text: str, day: date) -> str:
    """``text`` with each way of writing ``day`` taken out ("27 December
    2026", "Dec 27, 2026", "2026-12-27", "12/27"), with its own weekday
    before it, so a check of its other figures doesn't count the date's
    numbers as theirs."""
    weekday = rf"(?:\b{calendar.day_name[day.weekday()]},?\s+(?:the\s+)?)?"
    return re.sub(weekday + _date_forms(day), " ", text, flags=re.IGNORECASE)


def wrong_weekday(text: str, day: date) -> str | None:
    """The weekday ``text`` names right before ``day`` when it isn't that
    day's ("Monday 27 December 2026" for a Sunday), else None."""
    names = "|".join(calendar.day_name)
    for m in re.finditer(rf"\b({names}),?\s+(?:the\s+)?(?={_date_forms(day)})", text, flags=re.IGNORECASE):
        if m.group(1).casefold() != calendar.day_name[day.weekday()].casefold():
            return m.group(1)
    return None


def shown(day: date) -> str:
    """A date as a line keeps it: "Sunday 27 December 2026"."""
    return f"{calendar.day_name[day.weekday()]} {day.day} {calendar.month_name[day.month]} {day.year}"


_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
}
_EXPR = re.compile(r"^[\d\s.,+\-*/x×÷()]+$")


def figure(value: float) -> str:
    """A number written out in full, as a line keeps it: "123456.7", not
    "123457" or "1.23457e+05"."""
    shown = f"{value:.2f}" if abs(value) >= 0.01 else f"{value:.6f}"
    shown = shown.rstrip("0").rstrip(".")
    return "0" if shown in {"", "-0"} else shown


def calculate(expr: str) -> tuple[float, list[float]] | None:
    """``expr``'s value and the numbers it uses, when it is a sum of numbers
    with + - * / (× and ÷ too) and brackets; None otherwise."""
    if not expr or len(expr) > 200 or not _EXPR.match(expr):
        return None
    # A comma only as a thousands mark ("2,400"): "25,5" may be a decimal
    # comma, which this would read as 255.
    for number in re.findall(r"[\d.,]*,[\d.,]*", expr):
        if not re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", number):
            return None
    text = expr.replace("×", "*").replace("x", "*").replace("÷", "/").replace(",", "")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError:
        return None
    used: list[float] = []

    def walk(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, int | float) and not isinstance(node.value, bool):
            used.append(float(node.value))
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -walk(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            return float(_OPS[type(node.op)](walk(node.left), walk(node.right)))
        raise ValueError("not a sum")

    try:
        value = walk(tree)
    except (ValueError, ZeroDivisionError):
        return None
    return value, used
