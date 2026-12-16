"""A card's words are cleaned when it is saved: its title has no web
address and doesn't open on its reader's name, and its text doesn't say
the title again."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from openexecutive.alerts import store


@pytest.fixture
def rufus(monkeypatch: pytest.MonkeyPatch) -> None:
    people = {1: SimpleNamespace(full_name="Rufus Day")}
    monkeypatch.setattr(
        "openexecutive.people.registry.get_person", lambda pid, include_contacts=False: people.get(pid),
    )


def test_a_title_has_no_link_and_doesnt_open_on_its_readers_name(rufus: None) -> None:
    title = "Rufus, Alex wants me to read a Google Sheet (https://docs.google.com/spreadsheets/d/1eCg/edit)."
    assert store.card_title(title, reader_id=1) == "Alex wants me to read a Google Sheet (docs.google.com/…/1eCg)."
    # Someone else's name is part of what it says.
    assert store.card_title("Dana, from Northpeak, wrote back", reader_id=1) == "Dana, from Northpeak, wrote back"
    assert store.card_title("Lease signed", reader_id=None) == "Lease signed"
    # The reader first in a list of names stays: they are part of it.
    assert store.card_title("Rufus, Alex and Sam: standup moved to 10", reader_id=1) == (
        "Rufus, Alex and Sam: standup moved to 10"
    )
    assert store.card_title("Rufus, Alex, Sam: lunch at noon", reader_id=1) == "Rufus, Alex, Sam: lunch at noon"


def test_the_text_doesnt_repeat_the_title() -> None:
    head = "Stripe had a payment outage on Apple Pay"
    assert store.body_after_title(
        "Stripe had a payment outage on Apple Pay. It lasted about 3 hours on Nov 17.", head,
    ) == "It lasted about 3 hours on Nov 17."
    # Nothing more to say, or a text that starts otherwise: kept whole.
    assert store.body_after_title("Stripe had a payment outage on Apple Pay.", head) == (
        "Stripe had a payment outage on Apple Pay."
    )
    assert store.body_after_title("On Nov 17 Apple Pay failed for 3 hours.", head) == (
        "On Nov 17 Apple Pay failed for 3 hours."
    )
    # A title cut short mid-word keeps the whole text, never a word's tail.
    whole = "Dana asked about the Q3 budget and wants numbers by Friday for the board."
    assert store.body_after_title(whole, "Dana asked about the Q3 bud…") == whole
    # A short title is too little to go by.
    assert store.body_after_title("Lease signed. Dana sent it back.", "Lease signed") == "Lease signed. Dana sent it back."


def test_a_saved_card_is_cleaned(tmp_path, monkeypatch: pytest.MonkeyPatch, rufus: None) -> None:
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "alerts.db")
    store.initialize_db()
    card = store.insert_alert(
        source="message", external_id="m1", severity="medium",
        headline="Rufus, Alex wants me to read a Google Sheet (https://docs.google.com/x/edit).",
        body="Rufus, Alex wants me to read a Google Sheet (https://docs.google.com/x/edit). Which address?",
        routed_to_person_id=1,
    )
    saved = store.get_alert(card)  # type: ignore[arg-type]
    assert saved is not None
    assert saved.headline == "Alex wants me to read a Google Sheet."
    # The link stays in the text, where the card can open it.
    assert "https://docs.google.com/x/edit" in saved.body


def test_a_link_taken_out_of_the_title_stays_on_the_card(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "a.db")
    store.initialize_db()
    url = "https://docs.google.com/d/abc"
    alert_id = store.insert_alert(
        source="test", external_id="x1", severity="low",
        headline=f"New contract to review {url}", body="Dana shared it this morning",
    )
    card = store.get_alert(alert_id)  # type: ignore[arg-type]
    assert card is not None and card.headline == "New contract to review"
    assert url in card.body and card.body.startswith("Dana shared it this morning")


def test_a_link_inside_words_in_brackets_leaves_the_brackets_paired() -> None:
    assert store.card_title("Check the budget (see https://x.co/s) today") == "Check the budget (see) today"
    assert store.card_title("Read the plan (https://x.co/p) today") == "Read the plan today"


def test_a_link_that_is_the_whole_subject_stays_in_the_title() -> None:
    assert store.card_title("New issue opened: https://github.com/acme/app/issues/41") == (
        "New issue opened: github.com/…/41"
    )
    # Two titles told apart only by their links stay two.
    one = store.card_title("Build failed on https://github.com/acme/api/pull/41")
    two = store.card_title("Build failed on https://github.com/acme/api/pull/52")
    assert one != two and one == "Build failed on github.com/…/41"
    # A document's id is kept too, whatever is done with it after.
    monday = store.card_title("New doc shared: https://docs.google.com/document/d/1AbC/edit")
    tuesday = store.card_title("New doc shared: https://docs.google.com/document/d/9XyZ/edit")
    assert monday == "New doc shared: docs.google.com/…/1AbC" and monday != tuesday
    long_id = store.card_title("Sheet ready: https://docs.google.com/spreadsheets/d/1eCgQ4mZ8pLx92KdA7/view")
    assert long_id == "Sheet ready: docs.google.com/…/…Lx92KdA7"
