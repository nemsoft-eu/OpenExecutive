"""Topic pages: the caller's own pages (``memory.topics``), one per topic
they work on with the Executive.

Each person sees, edits and removes their own pages, and nobody else's (the
principal included). Everyone also sees the company's own page ("Our
company", ``topics.COMPANY``); whoever does administration edits it
(``topics.administers``), as company-wide memory is on that list. The caller is resolved as for the History notes
(``api.routes.history._caller``).

Routes:
  GET    /memories/topics                       — the caller's pages, newest first
  GET    /memories/topics/{id}                  — one page
  PATCH  /memories/topics/{id}                  — rename it or say where it stands
  PATCH  /memories/topics/{id}/lines/{line_id}  — one line in their own words
  DELETE /memories/topics/{id}/lines/{line_id}  — take one line off
  DELETE /memories/topics/{id}                  — remove the page
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel

from openexecutive.api.routes.history import _audit, _caller, _refuse
from openexecutive.memory import topics

router = APIRouter()

_GONE = "That page isn't there any more."


class TopicLineOut(BaseModel):
    id: int
    section: str
    text: str
    source: str
    at: str
    private: bool
    from_outside: bool
    by: str
    new: bool


class TopicPageOut(BaseModel):
    id: int
    title: str
    kind: str
    stands: str
    private: bool
    # Where it stands, or the title, came from something it read.
    stands_outside: bool
    title_outside: bool
    # A project page marked finished, dropped or shelved: out of the brief.
    finished: bool
    # The company's own page, which everyone on the team reads.
    company: bool
    # Whether the caller can change it: their own page, or the company's for
    # someone who does administration.
    can_edit: bool
    created_at: str
    updated_at: str
    known: list[TopicLineOut]
    done: list[TopicLineOut]
    new_lines: int


class TopicPagesOut(BaseModel):
    pages: list[TopicPageOut]


class TopicPageEdit(BaseModel):
    title: str | None = None
    stands: str | None = None
    # A project page only: True marks it finished, False puts it back in play.
    finished: bool | None = None


class TopicLineEdit(BaseModel):
    text: str


def _page(row: dict[str, Any], person: Any) -> TopicPageOut:
    return TopicPageOut(
        **{k: row[k] for k in TopicPageOut.model_fields if k not in ("known", "done", "can_edit")},
        can_edit=not row["company"] or topics.administers(person),
        known=[TopicLineOut(**{k: x[k] for k in TopicLineOut.model_fields}) for x in row["known"]],
        done=[TopicLineOut(**{k: x[k] for k in TopicLineOut.model_fields}) for x in row["done"]],
    )


def _own_page(page_id: int, person_id: int, *, company: bool = False) -> dict[str, Any]:
    row = topics.get_page(page_id, person_id=person_id, company=company)
    if row is None:
        raise _refuse(404, "not_found", _GONE)
    return row


def _owner(page_id: int, person: Any) -> int:
    """Whose page it is to change: the caller's own, or the company's for
    someone who does administration (``topics.administers``). Anyone else's
    is not there for them (404)."""
    assert person.id is not None
    row = topics.get_page(page_id, person_id=person.id, company=topics.administers(person))
    if row is None:
        raise _refuse(404, "not_found", _GONE)
    return topics.COMPANY if row["company"] else int(person.id)


def _own_line(page: dict[str, Any], line_id: int) -> None:
    if not any(x["id"] == line_id for x in page["known"] + page["done"]):
        raise _refuse(404, "not_found", "That line isn't there any more.")


@router.get("/memories/topics", response_model=TopicPagesOut)
async def list_topic_pages(request: Request) -> TopicPagesOut:
    person = _caller(request)
    assert person.id is not None
    return TopicPagesOut(pages=[_page(r, person) for r in topics.with_company(person.id)])


@router.get("/memories/topics/{page_id}", response_model=TopicPageOut)
async def get_topic_page(request: Request, page_id: int) -> TopicPageOut:
    person = _caller(request)
    assert person.id is not None
    return _page(_own_page(page_id, person.id, company=True), person)


@router.patch("/memories/topics/{page_id}", response_model=TopicPageOut)
async def edit_topic_page(request: Request, page_id: int, body: TopicPageEdit) -> TopicPageOut:
    person = _caller(request)
    assert person.id is not None
    owner = _owner(page_id, person)
    if body.title is not None and not topics.title_key(body.title):
        raise _refuse(422, "not_allowed", "Give the page a name.")
    # The company's own page is found by its name, so it keeps it, and no
    # other page takes it.
    renamed = body.title is not None and topics.title_key(body.title) != topics.title_key(
        str(_own_page(page_id, owner)["title"]))
    if renamed and owner == topics.COMPANY:
        raise _refuse(422, "not_allowed", f"The company's page keeps its name, {topics.COMPANY_TITLE}.")
    if renamed and topics.is_company_title(str(body.title)) and owner != topics.COMPANY:
        raise _refuse(422, "not_allowed", f"{topics.COMPANY_TITLE} is the name of the company's own page.")
    if not topics.edit_page(page_id, person_id=owner, title=body.title, stands=body.stands,
                            finished=body.finished):
        raise _refuse(409, "name_taken", "You already have a page with that name.")
    _audit("topic_page_edited", f"Person {person.id} edited one of their topic pages",
           {"person_id": person.id, "page_id": page_id})
    return _page(_own_page(page_id, owner), person)


@router.patch("/memories/topics/{page_id}/lines/{line_id}", response_model=TopicPageOut)
async def edit_topic_line(request: Request, page_id: int, line_id: int, body: TopicLineEdit) -> TopicPageOut:
    person = _caller(request)
    assert person.id is not None
    owner = _owner(page_id, person)
    _own_line(_own_page(page_id, owner), line_id)
    if not topics.edit_line(line_id, person_id=owner, text=body.text):
        raise _refuse(422, "not_allowed", "Write something, or remove the line.")
    _audit("topic_line_edited", f"Person {person.id} edited a line on one of their topic pages",
           {"person_id": person.id, "page_id": page_id, "line_id": line_id})
    return _page(_own_page(page_id, owner), person)


@router.delete("/memories/topics/{page_id}/lines/{line_id}", response_model=TopicPageOut)
async def remove_topic_line(request: Request, page_id: int, line_id: int) -> TopicPageOut:
    person = _caller(request)
    assert person.id is not None
    owner = _owner(page_id, person)
    _own_line(_own_page(page_id, owner), line_id)
    topics.remove_line(line_id, person_id=owner)
    _audit("topic_line_removed", f"Person {person.id} removed a line from one of their topic pages",
           {"person_id": person.id, "page_id": page_id, "line_id": line_id})
    return _page(_own_page(page_id, owner), person)


@router.delete("/memories/topics/{page_id}")
async def forget_topic_page(request: Request, page_id: int) -> dict[str, Any]:
    person = _caller(request)
    assert person.id is not None
    if not topics.forget_page(page_id, person_id=_owner(page_id, person)):
        raise _refuse(404, "not_found", _GONE)
    _audit("topic_page_forgotten", f"Person {person.id} removed one of their topic pages",
           {"person_id": person.id, "page_id": page_id})
    return {"forgotten": 1}
