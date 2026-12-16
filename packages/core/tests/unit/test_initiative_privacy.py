"""An initiative that came up in one person's own chat is theirs alone until
they share it: it is read back to them only, and the team's stay the team's."""
from __future__ import annotations

from pathlib import Path

import pytest

from openexecutive.memory import episodic


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "episodic.db"
    episodic.initialize_db(path)
    return path


def _titles(rows: list[episodic.Initiative]) -> set[str]:
    return {r.title for r in rows}


def test_private_initiative_is_read_only_by_its_person(db: Path) -> None:
    episodic.store_initiative("Team launch", "active", "the launch", db_path=db)
    episodic.store_initiative("Project Falcon", "active", "quiet talks", db_path=db, private_to_person_id=7)

    assert _titles(episodic.get_active_initiatives(db_path=db)) == {"Team launch"}
    assert _titles(episodic.get_active_initiatives(db_path=db, reader=8)) == {"Team launch"}
    assert _titles(episodic.get_active_initiatives(db_path=db, reader=7)) == {"Team launch", "Project Falcon"}
    assert _titles(episodic.list_initiatives(db_path=db)) == {"Team launch"}
    assert _titles(episodic.get_recent_initiatives(db_path=db, reader=8)) == {"Team launch"}
    assert len(episodic.list_initiatives(db_path=db, everyone=True)) == 2

    falcon = next(i for i in episodic.list_initiatives(db_path=db, reader=7) if i.title == "Project Falcon")
    assert falcon.id is not None
    assert episodic.get_initiative(falcon.id, db_path=db) is None
    assert episodic.get_initiative(falcon.id, db_path=db, reader=8) is None
    assert episodic.get_initiative(falcon.id, db_path=db, reader=7) is not None


def test_same_title_in_two_private_chats_stays_apart(db: Path) -> None:
    episodic.store_initiative("Reorg", "active", "mine", db_path=db, private_to_person_id=7)
    episodic.store_initiative("Reorg", "paused", "theirs", db_path=db, private_to_person_id=8)

    seven = episodic.get_active_initiatives(db_path=db, reader=7)
    eight = episodic.get_active_initiatives(db_path=db, reader=8)
    assert [(i.status, i.summary) for i in seven] == [("active", "mine")]
    assert [(i.status, i.summary) for i in eight] == [("paused", "theirs")]


def test_team_initiative_stays_the_teams_when_updated_from_a_private_chat(db: Path) -> None:
    episodic.store_initiative("Team launch", "active", "the launch", db_path=db)
    episodic.store_initiative("Team launch", "paused", "don't tell sales yet", db_path=db, private_to_person_id=7)

    rows = episodic.list_initiatives(db_path=db, everyone=True)
    assert len(rows) == 1
    assert rows[0].private_to_person_id is None
    # The status moves; what was said in the private chat is not written in.
    assert (rows[0].status, rows[0].summary) == ("paused", "the launch")


def test_own_row_wins_over_a_team_row_of_the_same_title(db: Path) -> None:
    episodic.store_initiative("Acme renewal", "active", "mine", db_path=db, private_to_person_id=7)
    episodic.store_initiative("Acme renewal", "active", "the team's", db_path=db)
    episodic.store_initiative("Acme renewal", "paused", "letting it lapse", db_path=db, private_to_person_id=7)

    [team] = episodic.list_initiatives(db_path=db)
    assert (team.status, team.summary) == ("active", "the team's")
    [mine] = [i for i in episodic.list_initiatives(db_path=db, reader=7) if i.private_to_person_id == 7]
    assert (mine.status, mine.summary) == ("paused", "letting it lapse")


def test_share_and_take_back(db: Path) -> None:
    episodic.store_initiative("Project Falcon", "active", "quiet talks", db_path=db, private_to_person_id=7)
    falcon = episodic.list_initiatives(db_path=db, reader=7)[0]
    assert falcon.id is not None

    # Not theirs to share.
    assert episodic.share_initiative(falcon.id, shared=True, person_id=8, db_path=db) is None
    shared = episodic.share_initiative(falcon.id, shared=True, person_id=7, db_path=db)
    assert shared is not None and shared.private_to_person_id is None
    assert _titles(episodic.get_active_initiatives(db_path=db, reader=8)) == {"Project Falcon"}

    # Only the person who shared it takes it back.
    assert episodic.share_initiative(falcon.id, shared=False, person_id=8, db_path=db) is None
    back = episodic.share_initiative(falcon.id, shared=False, person_id=7, db_path=db)
    assert back is not None and back.private_to_person_id == 7
    assert episodic.get_active_initiatives(db_path=db, reader=8) == []


def test_sharing_folds_into_the_teams_running_row_of_the_same_title(db: Path) -> None:
    episodic.store_initiative("Reorg", "active", "mine", db_path=db, private_to_person_id=7)
    mine = episodic.list_initiatives(db_path=db, reader=7)[0]
    episodic.store_initiative("Reorg", "paused", "the team's", db_path=db)
    assert mine.id is not None

    shared = episodic.share_initiative(mine.id, shared=True, person_id=7, db_path=db)
    rows = episodic.list_initiatives(db_path=db, everyone=True)
    assert shared is not None and len(rows) == 1
    # The team's row stands as the team has it.
    assert (rows[0].status, rows[0].summary, rows[0].private_to_person_id) == ("paused", "the team's", None)


def test_sharing_leaves_a_completed_team_row_alone(db: Path) -> None:
    episodic.store_initiative("Q3 hiring plan", "active", "mine", db_path=db, private_to_person_id=7)
    mine = episodic.list_initiatives(db_path=db, reader=7)[0]
    episodic.store_initiative("Q3 hiring plan", "completed", "done last week", db_path=db)
    assert mine.id is not None

    shared = episodic.share_initiative(mine.id, shared=True, person_id=7, db_path=db)
    assert shared is not None and shared.id == mine.id and shared.shared_by_person_id == 7
    by_status = {i.status: i.summary for i in episodic.list_initiatives(db_path=db)}
    assert by_status == {"completed": "done last week", "active": "mine"}
    assert episodic.share_initiative(mine.id, shared=False, person_id=7, db_path=db) is not None


def test_a_team_initiative_from_before_cannot_be_taken_private(db: Path) -> None:
    episodic.store_initiative("Team launch", "active", "the launch", db_path=db)
    row = episodic.list_initiatives(db_path=db)[0]
    assert row.id is not None
    assert episodic.share_initiative(row.id, shared=False, person_id=7, db_path=db) is None

