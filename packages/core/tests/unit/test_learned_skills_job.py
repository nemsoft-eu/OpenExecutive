"""The workbench job that did a job is kept with its skill
(``learned_skills.note_job``, ``keep_turn_skills``), given back on open,
shown and dropped on the screen, and never kept from outside text."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from openexecutive.audit.context import set_turn
from openexecutive.memory import episodic
from openexecutive.memory import learned_skills as ls
from openexecutive.memory import worked_out as wo
from openexecutive.orchestrator import learned_skill_tools as tools
from openexecutive.orchestrator.schedule_tools import current_session
from openexecutive.people import registry as people_registry
from openexecutive.people import store as people_store
from openexecutive.workflows import python_job, saved_tools

CODE = "import csv\nrows = list(csv.reader(open('fuel.csv')))\nresult = sum(float(r[2]) for r in rows[1:])\n"


@pytest.fixture(autouse=True)
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    path = tmp_path / "episodic.db"
    monkeypatch.setattr(episodic, "DB_PATH", path)
    monkeypatch.setattr(people_store, "DB_PATH", path)
    episodic.initialize_db(path)
    people_store.initialize_db(path)
    monkeypatch.setattr("openexecutive.audit.log_event", lambda *a, **kw: None)
    monkeypatch.setattr(wo, "_their_own_turn", lambda session, person_id: True)
    monkeypatch.setattr(saved_tools, "DB_PATH", tmp_path / "tools.db")
    ls._JOBS.clear()
    people_registry.invalidate()
    yield path
    people_registry.invalidate()
    ls._JOBS.clear()


def _session() -> SimpleNamespace:
    return SimpleNamespace(shared_chat=False, unattended=False, from_mcp_client=False, from_host=False,
                           replay=False, caller_person_id=1, session_id="s1")


def _noted(name: str = "Total the weekly fuel",
           steps: tuple[str, ...] = ("Take the fuel sheet from the work folder", "Add up the litres column"),
           ) -> tuple[str, str]:
    draft = ls.check_skill({"name": name, "when_to_use": "When asked for the weekly fuel total",
                            "steps": list(steps)})
    assert draft is not None
    return (ls.KEEP_TOOL, json.dumps({"status": "noted", "skill": {
        "name": draft.name, "when_to_use": draft.when, "steps": list(draft.steps),
        "watch_out": [], "check": "", "change": ""}}))


def _keep(calls: list[tuple[str, str]], **kw: Any) -> list[int]:
    return ls.keep_turn_skills(calls, session=_session(), person_id=1, private=kw.pop("private", False), **kw)


def test_the_job_that_worked_is_kept_with_the_skill_and_given_back_on_open() -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        ls.note_job(CODE)  # the one job that worked (a failed try is never noted)
        [sid] = _keep([("read_file", "x"), (ls.JOB_TOOL, "{}"), _noted()])
    skill = ls.get_skill(sid, person_id=1)
    assert skill is not None and skill["job"] == CODE
    assert "## The job that worked" in ls.to_skill_md(skill) and CODE.strip() in ls.to_skill_md(skill)

    token = current_session.set(_session())
    try:
        out = json.loads(asyncio.run(tools.handle_open_skill({"id": sid})))
    finally:
        current_session.reset(token)
    assert out["job"] == CODE and "workbench job" in out["skill"]


def test_no_job_without_one_this_turn_and_an_update_keeps_the_old_one() -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        [sid] = _keep([("read_file", "x"), ("search", "y"), _noted()])
    assert ls.get_skill(sid, person_id=1)["job"] == ""  # type: ignore[index]
    with set_turn(session_id="s1", turn_id="t2"):
        ls.note_job(CODE)
        _keep([("read_file", "x"), (ls.JOB_TOOL, "{}"), _noted()])
    with set_turn(session_id="s1", turn_id="t3"):
        _keep([("read_file", "x"), ("search", "y"), _noted()])
    assert ls.get_skill(sid, person_id=1)["job"] == CODE  # type: ignore[index]


def test_new_steps_without_a_job_drop_the_old_job() -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        ls.note_job(CODE)
        [sid] = _keep([("read_file", "x"), (ls.JOB_TOOL, "{}"), _noted()])
    with set_turn(session_id="s1", turn_id="t2"):
        _keep([("read_file", "x"), ("search", "y"), _noted(steps=("Take the fuel sheet", "Add up the cost column instead"))])
    assert ls.get_skill(sid, person_id=1)["job"] == ""  # type: ignore[index]


def test_a_person_changing_the_steps_drops_the_job_and_undo_puts_it_back() -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        ls.note_job(CODE)
        [sid] = _keep([("read_file", "x"), (ls.JOB_TOOL, "{}"), _noted()])
    edited = ls.edit_skill(sid, person_id=1, changes={"steps": ["Take the fuel sheet", "Add up the cost column"]})
    assert edited is not None and edited["job"] == ""
    ls.undo_last_change(sid, person_id=1)
    assert ls.get_skill(sid, person_id=1)["job"] == CODE  # type: ignore[index]


def test_another_turns_job_or_two_skills_keep_none() -> None:
    with set_turn(session_id="s1", turn_id="other"):
        ls.note_job(CODE)
    with set_turn(session_id="s1", turn_id="t1"):
        [sid] = _keep([("read_file", "x"), (ls.JOB_TOOL, "{}"), _noted()])
    assert ls.get_skill(sid, person_id=1)["job"] == ""  # type: ignore[index]
    with set_turn(session_id="s1", turn_id="t2"):
        ls.note_job(CODE)
        ids = _keep([("read_file", "x"), (ls.JOB_TOOL, "{}"), _noted("Total the fuel"), _noted("Book the tanker")])
    assert all(ls.get_skill(i, person_id=1)["job"] == "" for i in ids)  # type: ignore[index]


def test_outside_text_or_a_secret_keeps_no_job() -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        ls.note_job(CODE)
        [sid] = _keep([("read_file", "x"), (ls.JOB_TOOL, "{}"), _noted()], outside=True)
    skill = ls.get_skill(sid, person_id=1)
    assert skill is not None and skill["from_outside"] and skill["job"] == ""
    with set_turn(session_id="s1", turn_id="t2"):
        ls.note_job("password = 'Hunter42!'\nresult = 1")
        assert ls._job_this_turn() == ""
        ls.note_job("x" * (ls.MAX_JOB_CHARS + 1))
        assert ls._job_this_turn() == ""


def test_a_person_can_take_the_job_off_and_undo_puts_it_back() -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        ls.note_job(CODE)
        [sid] = _keep([("read_file", "x"), (ls.JOB_TOOL, "{}"), _noted()])
    edited = ls.edit_skill(sid, person_id=1, changes={"drop_job": True})
    assert edited is not None and edited["job"] == ""
    assert ls.changes_for(sid, person_id=1)[0]["note"] == "You took the job that worked off it."
    ls.undo_last_change(sid, person_id=1)
    assert ls.get_skill(sid, person_id=1)["job"] == CODE  # type: ignore[index]


def test_a_job_that_worked_is_noted_for_its_turn(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(python_job, "available", lambda: True)
    monkeypatch.setenv("COMPANY_PROFILE_PATH", str(tmp_path / "profile.yaml"))
    results = iter([{"error": "ZeroDivisionError"}, {"result": "42"}])

    async def fake(code: str, files: dict[str, bytes], **_: Any) -> dict[str, Any]:
        return next(results)

    monkeypatch.setattr(python_job, "run_job", fake)
    with set_turn(session_id="s1", turn_id="t1"):
        asyncio.run(python_job.handle_run_python_job({"code": "1/0"}))
        assert ls._JOBS.get("t1") is None  # a failed job is not kept
        asyncio.run(python_job.handle_run_python_job({"code": CODE}))
        assert ls._job_this_turn() == CODE


@pytest.mark.parametrize("line", [
    'API_KEY = "sk-ant-api03-abcDEF123"',
    'client_secret = "s3cr3tValue"',
    'headers={"x-api-key": "sk-live-abc"}',
    'headers = {"Authorization": "Bearer ghp_abcdef1234"}',
    'requests.get(u, auth=("ops", "Tr0ub4dor3x"))',
    'engine = create_engine("postgresql://admin:S3cretPw@db.internal/prod")',
    'tok = os.environ.get("API_TOKEN", "a1b2c3d4e5f6")',
    'password: str = "Hunter42xyz"',
    'requests.get(u, headers={"X-Key": "sk-abcdefgh12345"})',
])
def test_a_secret_written_as_code_keeps_no_job(line: str) -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        ls.note_job(f"import requests\n{line}\nresult = 1\n")
        assert ls._job_this_turn() == ""


def test_a_skill_once_from_outside_never_holds_a_job() -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        [sid] = _keep([("read_file", "x"), ("search", "y"), _noted()], outside=True)
    with set_turn(session_id="s1", turn_id="t2"):
        ls.note_job(CODE)
        _keep([("read_file", "x"), (ls.JOB_TOOL, "{}"), _noted()])
    skill = ls.get_skill(sid, person_id=1)
    assert skill is not None and skill["from_outside"] and skill["job"] == ""
    assert "workbench job" not in ls.render_skill(skill)


def test_two_jobs_that_each_did_part_keep_none() -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        ls.note_job("rows = 1\nopen('totals.json', 'w').write(str(rows))")
        ls.note_job(CODE)
        [sid] = _keep([("read_file", "x"), (ls.JOB_TOOL, "{}"), (ls.JOB_TOOL, "{}"), _noted()])
    assert ls.get_skill(sid, person_id=1)["job"] == ""  # type: ignore[index]


def test_the_same_job_twice_is_kept_once_and_a_turn_holds_one_job() -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        ls.note_job(CODE)
        ls.note_job(CODE)  # the same job run again still counts as one
        assert ls._JOBS["t1"] == CODE
        ls.note_job("rows = 2\n")
        ls.note_job("rows = 3\n")
        assert ls._JOBS["t1"] is None  # several: nothing more is held for the turn


def test_the_export_fence_is_longer_than_any_backticks_in_the_job() -> None:
    job = 'doc = "````text\\nhi\\n````"\nresult = doc\n'
    md = ls.to_skill_md({"name": "Write the note", "when_to_use": "Asked for a note", "steps": ["Write it"],
                         "watch_out": [], "check": "", "job": job, "from_outside": False})
    assert "`````python" in md and md.rstrip().endswith("`````")


def test_taking_the_job_off_a_set_aside_skill_leaves_it_set_aside(db: Path) -> None:
    with set_turn(session_id="s1", turn_id="t1"):
        ls.note_job(CODE)
        [sid] = _keep([("read_file", "x"), (ls.JOB_TOOL, "{}"), _noted()])
    conn = ls._connect(None)
    conn.execute(f"UPDATE {ls.TABLE} SET retired_at = '2026-12-05T09:00:00+00:00', miss_after = 4 WHERE id = ?", (sid,))
    conn.commit()
    conn.close()
    edited = ls.edit_skill(sid, person_id=1, changes={"drop_job": True})
    assert edited is not None and edited["job"] == "" and edited["retired_at"] is not None
    ls.undo_last_change(sid, person_id=1)
    back = ls.get_skill(sid, person_id=1)
    assert back is not None and back["job"] == CODE and back["retired_at"] is not None


def test_a_job_saved_as_a_custom_tool_is_not_noted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(python_job, "available", lambda: True)
    monkeypatch.setenv("COMPANY_PROFILE_PATH", str(tmp_path / "profile.yaml"))

    async def fake(code: str, files: dict[str, bytes], **_: Any) -> dict[str, Any]:
        return {"result": "42"}

    monkeypatch.setattr(python_job, "run_job", fake)
    with set_turn(session_id="s1", turn_id="t1"):
        asyncio.run(python_job.handle_run_python_job({"code": CODE, "save_as": "fuel_total",
                                                      "description": "Totals the fuel sheet."}))
        assert ls._job_this_turn() == ""
