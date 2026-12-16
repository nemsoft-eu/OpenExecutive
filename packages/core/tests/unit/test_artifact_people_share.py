"""Share a document with someone on the team (``artifact_shares.share_with``):
it lists for them under "Shared with you", opens for them read only, and
its owner can stop it. Route handlers are called directly, as in
test_artifact_search_share.py.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from openexecutive.alerts import store as alerts_store
from openexecutive.api.routes import artifacts as artifacts_route
from openexecutive.orchestrator import artifact_shares
from openexecutive.orchestrator.artifact_records import ArtifactNotFound, Viewer
from openexecutive.workflows import persistence as wf_persistence

OWNER = Viewer(person_id=1, is_principal=True)
ALEX = Viewer(person_id=2)
DAN = Viewer(person_id=3)
QUINN = 4  # a contact
_REQ: Any = object()


@pytest.fixture()
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_path = tmp_path / "episodic.db"
    alerts_store.initialize_db(db_path)
    wf_persistence.initialize_runs_db(db_path)
    monkeypatch.setattr(alerts_store, "DB_PATH", db_path)
    monkeypatch.setattr(wf_persistence, "DB_PATH", db_path)
    who: dict[str, Any] = {"viewer": ALEX, "left": set(), "path": db_path}
    monkeypatch.setattr(artifacts_route, "_viewer", lambda request: who["viewer"])
    people = {
        1: ("Rufus Owner", "team", True),
        2: ("Alex Teammate", "team", False),
        3: ("Dan Teammate", "team", False),
        4: ("Quinn Contact", "contact", False),
    }
    monkeypatch.setattr(
        "openexecutive.people.store.get_person",
        lambda pid: SimpleNamespace(
            id=pid, full_name=people[pid][0], kind=people[pid][1], is_principal=people[pid][2],
            archived=pid in who["left"],
        ) if pid in people else None,
    )

    async def _noop(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr("openexecutive.orchestrator.artifact_tools.unindex_artifact", _noop)
    audited: list[tuple[str, dict[str, Any]]] = []
    monkeypatch.setattr(
        "openexecutive.audit.log_event",
        lambda event_type, summary, **kw: audited.append((event_type, kw)),
    )
    who["audited"] = audited
    return who


def _deck(db: dict[str, Any], owner: int | None = 2, key: str = "d1") -> str:
    aid = alerts_store.insert_alert(
        source="artifact", external_id=key, severity="medium", headline="Q4 deck",
        body="# Q4 deck\nSlides.", topic_tags=["artifact"], owner_person_id=owner, db_path=db["path"],
        suggested_action="You said Dan's numbers worry you.",
    )
    assert aid is not None
    return f"alert:{aid}"


async def _listed(db: dict[str, Any], viewer: Viewer, q: str | None = None) -> dict[str, Any]:
    db["viewer"] = viewer
    res = await artifacts_route.list_artifacts(_REQ, q=q)
    return {a.id: a for a in res["artifacts"]}


async def test_a_shared_deck_lists_and_opens_for_the_teammate_read_only(db: dict[str, Any]) -> None:
    deck = _deck(db)
    assert deck not in await _listed(db, OWNER)  # Alex's alone until she shares it

    db["viewer"] = ALEX
    await artifacts_route.share_with_person(deck, artifacts_route.ShareWith(person_id=1), _REQ)

    mine = (await _listed(db, ALEX))[deck]
    assert [p.name for p in mine.shared_with] == ["Rufus Owner"] and mine.shared_by is None
    theirs = (await _listed(db, OWNER))[deck]
    assert theirs.shared_by == "Alex Teammate" and theirs.group_label == "Shared with you"
    assert not theirs.can_share and theirs.shared_with == []
    detail = await artifacts_route.get_artifact(deck, _REQ)
    assert "Slides" in detail.body and detail.shared_by == "Alex Teammate"
    # Why it was worth her time was written for her alone.
    assert detail.rationale is None and "worry" not in detail.model_dump_json()
    # Read only: archive and delete stay hers.
    with pytest.raises(HTTPException) as no:
        await artifacts_route.archive_artifact(deck, _REQ)
    assert no.value.status_code == 404
    with pytest.raises(HTTPException):
        await artifacts_route.delete_artifact(deck, _REQ)
    # Dan was never shared it.
    assert deck not in await _listed(db, DAN)
    events = [e for e, _ in db["audited"]]
    assert events == ["document_shared"]


async def test_stopping_or_archiving_takes_it_away(db: dict[str, Any]) -> None:
    deck = _deck(db)
    artifact_shares.share_with(deck, 1, viewer=ALEX)
    db["viewer"] = ALEX
    await artifacts_route.archive_artifact(deck, _REQ)
    assert deck not in await _listed(db, OWNER)  # paused while archived
    db["viewer"] = ALEX
    await artifacts_route.restore_artifact(deck, _REQ)
    assert deck in await _listed(db, OWNER)
    db["viewer"] = ALEX
    await artifacts_route.stop_sharing_with_person(deck, 1, _REQ)
    assert deck not in await _listed(db, OWNER)
    with pytest.raises(ArtifactNotFound):
        artifact_shares.open_for(deck, viewer=OWNER)


async def test_stopping_the_link_keeps_the_teammates_it_was_shared_with(db: dict[str, Any]) -> None:
    deck = _deck(db)
    artifact_shares.share(deck, viewer=ALEX)
    artifact_shares.share_with(deck, 1, viewer=ALEX)
    assert artifact_shares.stop_share(deck, viewer=ALEX) is True
    assert deck in await _listed(db, OWNER)
    artifact_shares.open_for(deck, viewer=OWNER)


async def test_a_stale_sharer_ends_only_their_own_shares(db: dict[str, Any]) -> None:
    team = _deck(db, owner=None)
    artifact_shares.share_with(team, 2, viewer=OWNER)
    with artifact_shares._get_conn() as conn:
        conn.execute(
            "INSERT INTO artifact_people (artifact_id, person_id, shared_by, created_at) VALUES (?, 3, 2, 'x')",
            (team,),
        )
    assert team not in await _listed(db, DAN)  # Alex can't share the team's
    assert artifact_shares.people_shared_with([team]) == {team: [2]}
    assert team in await _listed(db, ALEX)


async def test_it_ends_when_the_sharer_leaves(db: dict[str, Any]) -> None:
    deck = _deck(db)
    artifact_shares.share_with(deck, 1, viewer=ALEX)
    db["left"].add(2)
    assert deck not in await _listed(db, OWNER)
    db["left"].clear()
    assert deck not in await _listed(db, OWNER)  # never comes back


async def test_only_the_owner_shares_and_only_with_the_team(db: dict[str, Any]) -> None:
    deck = _deck(db)
    with pytest.raises(ArtifactNotFound):
        artifact_shares.share_with(deck, 3, viewer=DAN)  # not his
    db["viewer"] = ALEX
    with pytest.raises(HTTPException) as contact:
        await artifacts_route.share_with_person(deck, artifacts_route.ShareWith(person_id=QUINN), _REQ)
    assert contact.value.status_code == 409 and "Email it" in contact.value.detail
    with pytest.raises(artifact_shares.ShareRefused):
        artifact_shares.share_with(deck, 2, viewer=ALEX)  # already hers


async def test_sharing_twice_changes_nothing_and_delete_forgets(db: dict[str, Any]) -> None:
    deck = _deck(db)
    artifact_shares.share_with(deck, 1, viewer=ALEX)
    artifact_shares.share_with(deck, 1, viewer=ALEX)
    assert artifact_shares.people_shared_with([deck]) == {deck: [1]}
    assert [e for e, _ in db["audited"]] == ["document_shared"]
    db["viewer"] = ALEX
    await artifacts_route.delete_artifact(deck, _REQ)
    assert artifact_shares.people_shared_with([deck]) == {}


async def test_the_executive_reads_and_lists_what_was_shared(
    db: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
) -> None:
    from openexecutive.orchestrator import artifact_tools

    deck = _deck(db)
    artifact_shares.share_with(deck, 1, viewer=ALEX)
    monkeypatch.setattr(artifact_tools, "current_viewer", lambda: OWNER)
    monkeypatch.setattr("openexecutive.orchestrator.artifact_records.current_viewer", lambda: OWNER)
    got = json.loads(await artifact_tools.handle_get_artifact({"id": deck}))
    assert "Slides" in got["content"] and "rationale" not in got
    listed = json.loads(await artifact_tools.handle_list_artifacts({}))
    assert [a.get("shared_with_you_by") for a in listed["artifacts"] if a["id"] == deck] == ["Alex Teammate"]


async def test_a_new_share_takes_over_a_stale_sharers_row(db: dict[str, Any]) -> None:
    team = _deck(db, owner=None)
    artifact_shares.share_with(team, 2, viewer=OWNER)
    with artifact_shares._get_conn() as conn:
        conn.execute(
            "INSERT INTO artifact_people (artifact_id, person_id, shared_by, created_at) VALUES (?, 3, 2, 'x')",
            (team,),
        )
    artifact_shares.share_with(team, 3, viewer=OWNER)  # the principal shares it now
    assert team in await _listed(db, DAN)


async def test_the_routes_answer_with_the_right_status(db: dict[str, Any]) -> None:
    deck = _deck(db)
    db["viewer"] = DAN  # not his
    with pytest.raises(HTTPException) as theirs:
        await artifacts_route.share_with_person(deck, artifacts_route.ShareWith(person_id=1), _REQ)
    assert theirs.value.status_code == 404
    with pytest.raises(HTTPException) as bad:
        await artifacts_route.share_with_person("nonsense", artifacts_route.ShareWith(person_id=1), _REQ)
    assert bad.value.status_code == 400
    db["viewer"] = ALEX
    await artifacts_route.share_with_person(deck, artifacts_route.ShareWith(person_id=1), _REQ)
    db["viewer"] = DAN
    with pytest.raises(HTTPException) as stop:
        await artifacts_route.stop_sharing_with_person(deck, 1, _REQ)
    assert stop.value.status_code == 404
    assert deck in await _listed(db, OWNER)  # Dan couldn't stop it


async def test_the_list_filters_and_cuts_shared_rows_like_its_own(db: dict[str, Any]) -> None:
    deck = _deck(db)
    artifact_shares.share_with(deck, 1, viewer=ALEX)
    mine = _deck(db, owner=1, key="d2")
    assert deck in await _listed(db, OWNER, q="slides")  # a word inside it
    assert deck not in await _listed(db, OWNER, q="budget")
    db["viewer"] = OWNER
    archived = await artifacts_route.list_artifacts(_REQ, archived=True)
    assert deck not in {a.id for a in archived["artifacts"]}
    cut = await artifacts_route.list_artifacts(_REQ, limit=1)
    assert len(cut["artifacts"]) == 1
    rows = await _listed(db, OWNER)
    assert rows[mine].shared_by is None and rows[deck].shared_with == []
