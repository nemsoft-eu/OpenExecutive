"""An Executive's In training card in a chat app (api/routes/decisions.
resolve_in_chat) asks once: when the card says its Approve allows the kind,
that Approve carries ALLOW (channel_cards.card_options), and the tap makes the
web card's checks before anything is done (a training card with a grant, the
owner's own tap). It teaches only with room on the allowed list, and never
refuses the step for want of room. A plain Approve, from a card that didn't
say so, only does the step."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from openexecutive.api.routes import decisions

OWNER = SimpleNamespace(id=1, email="olivia@co.example")
TEAMMATE = SimpleNamespace(id=2, email="sam@co.example")


def _card(payload: dict[str, Any], approver: int = 1) -> SimpleNamespace:
    return SimpleNamespace(
        id=7, decision_class="take_the_lead_action", approver_person_id=approver, status=decisions.STATUS_PROPOSED,
        proposed_payload_json=json.dumps(payload), channel="telegram",
    )


@pytest.fixture
def lead(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    state: dict[str, Any] = {"card": None, "room": True, "ran": []}
    monkeypatch.setattr(decisions, "get_decision_instance", lambda i, **k: state["card"])
    monkeypatch.setattr(decisions, "shown_in_chat", lambda inst: True)
    monkeypatch.setattr("openexecutive.integrations.channel_cards.card_text", lambda i: "card")
    monkeypatch.setattr("openexecutive.people.store.find_principal_person", lambda: OWNER)
    monkeypatch.setattr(decisions, "_spec_for", lambda inst: SimpleNamespace(name="take_the_lead_action"))
    monkeypatch.setattr(decisions, "_approver_only", lambda inst: False)
    monkeypatch.setattr(decisions, "_is_private", lambda inst: False)
    monkeypatch.setattr("openexecutive.orchestrator.take_the_lead.room_for", lambda key, **k: state["room"])

    async def run(instance: Any, payload: Any, resolver: Any, *, by_principal: bool, grant: Any = None, **k: Any) -> Any:
        state["ran"].append(grant)
        return instance

    monkeypatch.setattr(decisions, "_run_lead", run)
    return state


def _tap(person: Any, *, allow: bool) -> Any:
    return asyncio.run(decisions.resolve_in_chat(7, person, approve=True, allow=allow))


def test_the_chat_button_allows_only_a_training_card_with_room(lead: dict[str, Any]) -> None:
    grant = {"key": "message|sam", "label": "Message Sam"}
    lead["card"] = _card({"kind": "training", "allow": grant})
    _tap(OWNER, allow=True)
    assert lead["ran"] == [grant]
    # A plain Approve, from a card that never said it teaches (posted while
    # the list was full, room freed since), only does the step.
    _tap(OWNER, allow=False)
    assert lead["ran"] == [grant, None]
    # A card that isn't a training one can't be allowed, grant or not.
    lead["card"] = _card({"kind": "level", "allow": grant})
    with pytest.raises(HTTPException) as refused:
        _tap(OWNER, allow=True)
    assert refused.value.status_code == 422
    # The list filled after the card said it teaches: the step is done once.
    lead["card"] = _card({"kind": "training", "allow": grant})
    lead["room"] = False
    _tap(OWNER, allow=True)
    assert lead["ran"] == [grant, None, None]


def test_only_the_owners_own_tap_allows(lead: dict[str, Any]) -> None:
    lead["card"] = _card({"kind": "training", "allow": {"key": "k", "label": "Message Sam"}}, approver=2)
    with pytest.raises(HTTPException) as refused:
        _tap(TEAMMATE, allow=True)
    assert refused.value.status_code == 403
    assert lead["ran"] == []
    # The teammate's plain Approve does the step without allowing the kind.
    _tap(TEAMMATE, allow=False)
    assert lead["ran"] == [None]
    # Nor does the owner's plain tap on a card that is someone else's: that
    # card never said its yes would teach it.
    _tap(OWNER, allow=False)
    assert lead["ran"] == [None, None]


def _said_go(person: Any, monkeypatch: pytest.MonkeyPatch, *, learns: bool | None = None) -> list[bool]:
    """A go typed in reply to the chat card, as ``say_in_chat`` carries it
    out: which ``allow`` it passes to ``resolve_in_chat``."""
    allowed: list[bool] = []
    monkeypatch.setattr(decisions, "chat_card_is_theirs", lambda inst, who: True)
    monkeypatch.setattr("openexecutive.integrations.channel_cards.shows", lambda inst, shown: True)
    if learns is not None:
        monkeypatch.setattr(decisions, "_card_learns", lambda inst: learns)

    async def resolve(instance_id: int, who: Any, *, approve: bool, allow: bool = False, **_: Any) -> Any:
        allowed.append(allow)
        return SimpleNamespace(status="executed")

    async def go(instance: Any, text: str, *, approve: Any, **_: Any) -> Any:
        return await approve(instance, {})

    monkeypatch.setattr(decisions, "resolve_in_chat", resolve)
    monkeypatch.setattr(decisions, "say_on_held", go)
    asyncio.run(decisions.say_in_chat(7, person, "go", shown="v"))
    return allowed


def test_a_go_said_on_the_owners_card_keeps_its_promise(lead: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    lead["card"] = _card({"kind": "training", "allow": {"key": "k", "label": "Message Sam"}})
    assert _said_go(OWNER, monkeypatch, learns=True) == [True]


def test_a_go_said_with_a_full_list_does_it_once(lead: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    lead["card"] = _card({"kind": "training", "allow": {"key": "k", "label": "Message Sam"}})
    assert _said_go(OWNER, monkeypatch, learns=False) == [False]


def test_a_teammates_go_never_teaches(lead: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    # Their card, not the owner's: it never says it teaches, and allow would
    # turn the whole step away.
    lead["card"] = _card({"kind": "training", "allow": {"key": "k", "label": "Message Sam"}}, approver=2)
    assert _said_go(TEAMMATE, monkeypatch) == [False]
    # The owner's own card, read for real, with room: it teaches.
    lead["card"] = _card({"kind": "training", "allow": {"key": "k", "label": "Message Sam"}})
    assert _said_go(OWNER, monkeypatch) == [True]
