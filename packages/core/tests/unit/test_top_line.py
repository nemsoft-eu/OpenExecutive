"""A brief's first move, as the line its notices name (briefing.top_line)."""
from __future__ import annotations

import pytest

from openexecutive.briefing.top_line import top_line


def test_the_first_move_in_plain_words() -> None:
    brief = (
        "**Do today**\n"
        "1. **Sign the Pine View lease** — Dana needs it by noon. [M1]\n"
        "2. Reply to Lee\n\n"
        "**New since yesterday**\n- Dana sent the lease."
    )
    assert top_line(brief) == "Sign the Pine View lease — Dana needs it by noon."
    assert top_line("**Do today** — Call [Dana](https://x/people/3) back") == "Call Dana back"


def test_action_links_and_refs_are_left_off() -> None:
    item = "**Do today**\n1. Sign the Pine View lease — Dana needs it by noon. [Approve](https://x/cards/4) [M2]"
    assert top_line(item) == "Sign the Pine View lease — Dana needs it by noon."
    assert top_line("1. Reply to Lee — [Answer](https://x/cards/5) [A1]") == "Reply to Lee"


@pytest.mark.parametrize("brief", [
    "## Getting started\n- Connect your mail\n\n## Do today\n1. Call Sam back",
    "**Getting started** — connect your mail\n**Do today** — Call Sam back",
])
def test_setup_steps_are_skipped(brief: str) -> None:
    assert top_line(brief) == "Call Sam back"


def test_what_already_happened_is_not_a_move() -> None:
    assert top_line("**Done for you** — Sent Dana the invoice\n**Needs you** — Approve the refund") == (
        "Approve the refund"
    )
    assert top_line("**Today** — Approved the Acme renewal") is None
    # Messages held for the brief are someone else's words, never its move.
    held = (
        "**Done for you** — Sent Dana the invoice\n**New since yesterday** — Lee replied\n\n"
        "**While you were away**\n\n- Mon 9:15 pm: Sam: can we move Friday?"
    )
    assert top_line(held) is None
    # Old waits already told are not a move either.
    still = "**New since yesterday**\n- Lee replied.\n\n**Still open:** Pine View II buyout (8 days)."
    assert top_line(still) is None


def test_a_quiet_brief_has_no_first_move() -> None:
    from openexecutive.briefing.narrative import (
        NOTHING_NEW,
        NOTHING_NEW_BRIEF,
        QUIET_PRINCIPAL,
        QUIET_VIEWER,
    )

    for quiet in (NOTHING_NEW_BRIEF, NOTHING_NEW, QUIET_PRINCIPAL, QUIET_VIEWER):
        assert top_line(quiet) is None
    assert top_line("") is None
