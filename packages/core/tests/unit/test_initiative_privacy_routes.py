"""The Memory page's initiative routes: each person reads the team's
initiatives and their own private ones, changes their own, and shares them."""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openexecutive.api.routes import episodic as episodic_route
from openexecutive.memory import episodic


@pytest.fixture(autouse=True)
def roster(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    path = tmp_path / "episodic.db"
    monkeypatch.setattr(episodic, "DB_PATH", path)
    episodic.initialize_db(path)
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "openexecutive.audit.log_event",
        lambda event_type, summary, **kw: events.append({"event_type": event_type, **kw}),
    )
    episodic.store_initiative("Team launch", "active", "the launch", db_path=path)
    episodic.store_initiative("Project Falcon", "active", "quiet talks", db_path=path, private_to_person_id=2)
    rows = {i.title: i.id for i in episodic.list_initiatives(db_path=path, everyone=True)}
    yield SimpleNamespace(owner=1, sam=2, dana=3, nobody=None, team=rows["Team launch"],
                          falcon=rows["Project Falcon"], events=events, db=path)


def _client(monkeypatch: pytest.MonkeyPatch, roster: SimpleNamespace, who: str) -> TestClient:
    monkeypatch.setattr(episodic_route, "_caller_is_principal", lambda request: who == "owner")
    monkeypatch.setattr(episodic_route, "_caller_id", lambda request: getattr(roster, who))
    app = FastAPI()
    app.include_router(episodic_route.router)
    return TestClient(app)


def test_list_is_the_teams_plus_the_callers_own(roster: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    sam = {i["title"]: i for i in _client(monkeypatch, roster, "sam").get("/memories/initiatives").json()}
    assert set(sam) == {"Team launch", "Project Falcon"}
    assert (sam["Project Falcon"]["private"], sam["Project Falcon"]["can_share"]) == (True, True)
    assert (sam["Team launch"]["private"], sam["Team launch"]["can_make_private"]) == (False, False)
    for who in ("dana", "owner", "nobody"):
        rows = _client(monkeypatch, roster, who).get("/memories/initiatives").json()
        assert [i["title"] for i in rows] == ["Team launch"], who


def test_its_person_changes_and_removes_their_own(roster: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    sam = _client(monkeypatch, roster, "sam")
    out = sam.patch(f"/memories/initiatives/{roster.falcon}", json={"summary": "closer now"})
    assert out.status_code == 200 and out.json()["summary"] == "closer now"
    assert sam.patch(f"/memories/initiatives/{roster.falcon}", json={}).status_code == 200
    # The team's stay the principal's to change.
    assert sam.patch(f"/memories/initiatives/{roster.team}", json={"summary": "x"}).status_code == 403
    assert sam.delete(f"/memories/initiatives/{roster.falcon}").status_code == 204
    assert episodic.list_initiatives(db_path=roster.db, reader=roster.sam)[0].title == "Team launch"


def test_someone_elses_private_one_is_not_found(roster: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    for who in ("dana", "nobody"):
        client = _client(monkeypatch, roster, who)
        assert client.patch(f"/memories/initiatives/{roster.falcon}", json={"summary": "x"}).status_code == 403
        assert client.delete(f"/memories/initiatives/{roster.falcon}").status_code == 403
        assert client.post(f"/memories/initiatives/{roster.falcon}/share", json={"shared": True}).status_code == 404
    owner = _client(monkeypatch, roster, "owner")
    assert owner.patch(f"/memories/initiatives/{roster.falcon}", json={"summary": "x"}).status_code == 404
    assert owner.delete(f"/memories/initiatives/{roster.falcon}").status_code == 404
    assert owner.post(f"/memories/initiatives/{roster.falcon}/share", json={"shared": True}).status_code == 404
    [falcon] = [i for i in episodic.list_initiatives(db_path=roster.db, reader=roster.sam) if i.private_to_person_id]
    assert falcon.summary == "quiet talks"


def test_share_and_take_back(roster: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    out = _client(monkeypatch, roster, "sam").post(f"/memories/initiatives/{roster.falcon}/share", json={"shared": True})
    assert out.status_code == 200
    assert (out.json()["private"], out.json()["can_make_private"]) == (False, True)
    assert any(e["event_type"] == "initiative_shared" for e in roster.events)
    dana = _client(monkeypatch, roster, "dana")
    assert {i["title"] for i in dana.get("/memories/initiatives").json()} == {"Team launch", "Project Falcon"}
    assert dana.post(f"/memories/initiatives/{roster.falcon}/share", json={"shared": False}).status_code == 404
    back = _client(monkeypatch, roster, "sam").post(f"/memories/initiatives/{roster.falcon}/share", json={"shared": False})
    assert back.status_code == 200 and back.json()["private"] is True
