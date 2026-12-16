"""A brief's first move, as one plain line ("Sign the Pine View lease — Dana
needs it by noon"), or None when the brief says nothing new.

It is what a brief's opening line names (``scheduler.notices``): the same
fact wherever the brief reaches its reader.
"""

from __future__ import annotations

import re

_HEADING = re.compile(r"^\s*(#+\s.*|\*\*[^*\n]{1,60}\*\*\s*:?\s*[—-]?\s*)$")
# Parts that aren't a move to make: the setup steps a new company's brief
# opens with, and what already happened or is only news.
_SKIPPED_PARTS = frozenset({
    "getting started", "done for you", "handled overnight", "today", "what changed",
    "new since yesterday", "from your notes", "what i found", "sleep on this", "still open",
    # Messages held for the brief (people.held_messages): someone else's words.
    "while you were away",
})
_LIST_MARK = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
# The action link a Do today item ends with ("[Approve](…)",
# narrative.LINK_RULE): a button in the app, not part of the sentence.
_TRAILING_LINK = re.compile(r"\s*[—–-]?\s*\[[^\]]+\]\([^)]*\)[\s.]*$")
_REF = re.compile(r"\s*\[[A-Z]{1,3}\d{1,3}\]")


def _part_name(heading: str) -> str:
    return " ".join(re.sub(r"[#*:—-]", " ", heading).split()).casefold()


def top_line(text: str) -> str | None:
    """The brief's first move, as plain text, or None when it has nothing
    new to say."""
    from openexecutive.briefing.brief_items import _INLINE_HEADING, _PART_NAMES
    from openexecutive.briefing.narrative import (
        NOTHING_NEW,
        NOTHING_NEW_BRIEF,
        QUIET_PRINCIPAL,
        QUIET_VIEWER,
    )

    skipping = False
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if _HEADING.match(line):
            skipping = _part_name(line) in _SKIPPED_PARTS
            continue
        part = _INLINE_HEADING.match(line)
        if part and (name := _part_name(part.group(1))) in _PART_NAMES:
            # "**Do today** — Sign it", "**Do today:** Sign it": the move.
            skipping = name in _SKIPPED_PARTS
            line = part.group(2)
        if skipping:
            continue
        line = _LIST_MARK.sub("", line)
        line = _REF.sub("", line)
        while (trimmed := _TRAILING_LINK.sub("", line)) != line:
            line = trimmed
        line = _LINK.sub(r"\1", line)
        line = " ".join(line.replace("**", "").replace("__", "").split())
        if not line:
            continue
        if any(line.startswith(q) for q in (NOTHING_NEW_BRIEF, NOTHING_NEW, QUIET_PRINCIPAL, QUIET_VIEWER)):
            return None
        return line
    return None


__all__ = ["top_line"]
