"""MorningBriefWorkflow contract: it must use the STANDALONE brief prompt.

The morning brief is delivered as a DM with no cards beside it, so it must
enumerate actionables (standalone=True) rather than the /today header synthesis
that assumes a card list renders below it.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from openexecutive.api.routes import today as today_route
from openexecutive.api.routes.today import ActivityResponse, TodayResponse
from openexecutive.briefing import brief_state, narrative_cache
from openexecutive.briefing import narrative as briefing_narrative
from openexecutive.workflows.morning_brief import (
    MorningBriefInput,
    MorningBriefWorkflow,
)


@pytest.fixture(autouse=True)
def _isolated_brief_state(tmp_path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(narrative_cache, "DB_PATH", tmp_path / "cache.db")
    # The "handled overnight" block reads the audit log; keep it empty and
    # deterministic here regardless of what other modules audited.
    monkeypatch.setattr(brief_state, "handled_since", lambda since, limit=20: [])
    # The live blocks read the audit log, the principal's chats and the
    # calendar; point them at empty, isolated stores.
    from openexecutive.audit import logger as audit_logger
    from openexecutive.briefing import live_signals
    from openexecutive.memory import episodic

    monkeypatch.setattr(
        audit_logger, "_default_logger", audit_logger.AuditLogger(db_path=tmp_path / "audit.db")
    )
    monkeypatch.setattr(episodic, "DB_PATH", tmp_path / "episodic.db")
    episodic.initialize_db()

    # The solo sections are gated on the size of the roster, so the tests
    # below seed principals. Without this the writes land in the default
    # ./episodic_memory.db and change what OTHER modules' tests see — a
    # failure that only shows in a full run. (test_weekly_review.py and
    # test_top_three.py isolate the same store for the same reason.)
    from openexecutive.people import registry as people_registry
    from openexecutive.people import store as people_store

    monkeypatch.setattr(people_store, "DB_PATH", tmp_path / "people.db")
    people_store.initialize_db(tmp_path / "people.db")
    people_registry.invalidate()

    async def _no_calendar(*_a: object, **_k: object) -> None:
        return None

    monkeypatch.setattr(live_signals, "refresh_calendar", _no_calendar)
    yield
    people_registry.invalidate()


@pytest.mark.asyncio
async def test_morning_brief_uses_standalone_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    async def _synth(**kw: object) -> str:
        captured.update(kw)
        return "MORNING BRIEF BODY"

    monkeypatch.setattr(briefing_narrative, "synthesize_briefing_narrative", _synth)
    # Avoid touching the DB — stub the aggregators.
    monkeypatch.setattr(
        today_route, "_build_today",
        lambda **_kw: TodayResponse(departments=[], people=[], proposals=[]),
    )
    monkeypatch.setattr(
        today_route, "_build_activity", lambda limit, since=None, **_kw: ActivityResponse(items=[])
    )

    wf = MorningBriefWorkflow()
    events = [
        e async for e in wf.run(MorningBriefInput(period_label="2026-05-29"), MagicMock())
    ]

    # The morning brief must request the standalone (enumerated) prompt.
    assert captured.get("standalone") is True
    assert captured.get("viewer") is None
    # And the synthesized body becomes the artifact.
    artifacts = [e for e in events if getattr(e, "type", "") == "artifact"]
    assert artifacts and "MORNING BRIEF BODY" in artifacts[0].content


def _stub_aggregators(monkeypatch: pytest.MonkeyPatch) -> None:
    from openexecutive.api.routes.today import ProposalItem

    monkeypatch.setattr(
        today_route, "_build_today",
        lambda **_kw: TodayResponse(departments=[], people=[], proposals=[
            ProposalItem(
                alert_id=1, headline="Renew Acme", body="b", routed_to_person_id=None,
                suggested_action="", created_at="2026-01-01T00:00:00+00:00", topic_tags=[],
            ),
        ]),
    )
    monkeypatch.setattr(
        today_route, "_build_activity", lambda limit, since=None, **_kw: ActivityResponse(items=[])
    )


@pytest.mark.asyncio
async def test_morning_brief_passes_window_and_emits_fingerprint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    async def _synth(**kw: object) -> str:
        captured.update(kw)
        return "FULL BRIEF"

    monkeypatch.setattr(briefing_narrative, "synthesize_briefing_narrative", _synth)
    _stub_aggregators(monkeypatch)

    events = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    result = next(e for e in events if e.type == "result")
    assert result.data["suppressed"] is False
    assert len(result.data["brief_fingerprint"]) == 64
    assert captured["since"] is not None
    assert captured["handled"] == []
    assert any(e.type == "artifact" and e.content == "FULL BRIEF" for e in events)


@pytest.mark.asyncio
async def test_a_card_told_yesterday_unchanged_is_a_closing_line_not_news(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from openexecutive.briefing import brief_items

    captured: dict[str, object] = {}

    async def _synth(**kw: object) -> str:
        captured.update(kw)
        return "**Do today**\n1. Renew Acme.\n\n**New since yesterday**\n- Nothing new in your inbox."

    monkeypatch.setattr(briefing_narrative, "synthesize_briefing_narrative", _synth)
    _stub_aggregators(monkeypatch)

    first = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    # The last result carries what the rendered context showed.
    items = [e for e in first if e.type == "result"][-1].data["brief_items"]
    assert set(items) == {"card:1"}
    assert "STILL OPEN, CHANGED OR NOT TOLD BEFORE" in str(captured["rendered_context"])
    # The filler line is gone, and its heading with it.
    artifact = next(e for e in first if e.type == "artifact").content
    assert "New since yesterday" not in artifact and "Renew Acme" in artifact

    brief_items.record("principal_brief_morning", items)
    [e async for e in MorningBriefWorkflow().run(MorningBriefInput(force_full=True), MagicMock())]
    context = str(captured["rendered_context"])
    assert "STILL OPEN, ALREADY TOLD" in context and "CHANGED OR NOT TOLD" not in context


@pytest.mark.asyncio
async def test_morning_brief_suppressed_when_fingerprint_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"n": 0}

    async def _synth(**kw: object) -> str:
        calls["n"] += 1
        return "FULL BRIEF"

    monkeypatch.setattr(briefing_narrative, "synthesize_briefing_narrative", _synth)
    _stub_aggregators(monkeypatch)

    first = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    fp = next(e for e in first if e.type == "result").data["brief_fingerprint"]
    assert calls["n"] == 1
    # The scheduler records a delivery; the next run sees an identical fingerprint.
    brief_state.record_delivered("principal_brief_morning", fp, "FULL BRIEF")

    second = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    result = next(e for e in second if e.type == "result")
    artifact = next(e for e in second if e.type == "artifact")
    assert result.data["suppressed"] is True
    assert calls["n"] == 1  # no model call
    assert artifact.content == "Nothing new since yesterday's brief — 1 item still waiting on you."

    # force_full bypasses the suppression.
    third = [
        e async for e in MorningBriefWorkflow().run(MorningBriefInput(force_full=True), MagicMock())
    ]
    assert next(e for e in third if e.type == "result").data["suppressed"] is False
    assert calls["n"] == 2


# --------------------------------------------------------------------------- #
# The principal's live world (briefing.live_signals) and what stays private
# --------------------------------------------------------------------------- #

def _log_inbound(subject: str, *, private: bool = False) -> None:
    from openexecutive.audit import logger as audit_logger

    audit_logger.get_audit_logger().log(
        "integration_inbound", f"Inbound email from sam@x.com: {subject}", actor="email",
        details={"channel": "email", "from": "sam@x.com", "subject": subject},
        private=private,
    )


def _capture(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    calls: list[dict[str, object]] = []

    async def _synth(**kw: object) -> str:
        calls.append(kw)
        return "FULL BRIEF"

    monkeypatch.setattr(briefing_narrative, "synthesize_briefing_narrative", _synth)
    return calls


@pytest.mark.asyncio
async def test_inbound_since_the_last_brief_reaches_the_brief_and_unsuppresses_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _capture(monkeypatch)
    _stub_aggregators(monkeypatch)

    first = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    fp = next(e for e in first if e.type == "result").data["brief_fingerprint"]
    brief_state.record_delivered("principal_brief_morning", fp, "FULL BRIEF")
    _log_inbound("vendor renewal terms")

    second = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    assert next(e for e in second if e.type == "result").data["suppressed"] is False
    live = calls[-1]["live"]
    assert "vendor renewal terms" in "\n".join(live.inbound)  # type: ignore[attr-defined]
    assert calls[-1]["live_window"] == "since the last brief"


@pytest.mark.asyncio
async def test_a_teammates_correction_reaches_the_brief_and_unsuppresses_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from openexecutive.memory import facts

    calls = _capture(monkeypatch)
    _stub_aggregators(monkeypatch)
    first = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    fp = next(e for e in first if e.type == "result").data["brief_fingerprint"]
    brief_state.record_delivered("principal_brief_morning", fp, "FULL BRIEF")
    facts.record_fact(subject="Cedar Court unit count", statement="Cedar Court has 38 units.",
                      source_quote="q", recorded_by_role="teammate", recorded_by_name="Sam Lee",
                      recorded_by_person_id=7)

    second = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    assert next(e for e in second if e.type == "result").data["suppressed"] is False
    rendered = str(calls[-1]["rendered_context"])
    assert "TEAMMATE CORRECTIONS SINCE LAST BRIEF" in rendered
    assert "Sam Lee recorded Cedar Court unit count: Cedar Court has 38 units." in rendered
    # Once delivered, the same correction is not news the next time.
    fp2 = next(e for e in second if e.type == "result").data["brief_fingerprint"]
    brief_state.record_delivered("principal_brief_morning", fp2, "FULL BRIEF")
    n_calls = len(calls)
    _ = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    assert all("TEAMMATE CORRECTIONS" not in str(c["rendered_context"]) for c in calls[n_calls:])


def test_teammate_changes_count_against_a_quiet_day() -> None:
    block = "TEAMMATE CORRECTIONS SINCE LAST BRIEF (…):\n- Sam Lee recorded X: Y."
    quiet = briefing_narrative.render_briefing_context(
        period_label="Today", today_data={}, activity=[], standing_facts="",
    )
    news = briefing_narrative.render_briefing_context(
        period_label="Today", today_data={}, activity=[], standing_facts="", teammate_changes=block,
    )
    assert "No org activity" in quiet and "No org activity" not in news and block in news
    base = {"today_data": {}, "activity": [], "handled": [], "since": None}
    assert brief_state.build_brief_fingerprint(**base) != brief_state.build_brief_fingerprint(
        **base, teammate_changes=block,
    )
    assert brief_state.build_brief_fingerprint(**base) == brief_state.build_brief_fingerprint(
        **base, teammate_changes="",
    )


@pytest.mark.asyncio
async def test_private_rows_only_on_a_run_for_the_principal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from openexecutive.workflows.morning_brief import PRINCIPAL_DELIVERY

    calls = _capture(monkeypatch)
    seen: list[bool] = []

    def _build_today(*, include_private: bool = False, **_kw: object) -> TodayResponse:
        seen.append(include_private)
        return TodayResponse(departments=[], people=[], proposals=[])

    monkeypatch.setattr(today_route, "_build_today", _build_today)
    monkeypatch.setattr(
        today_route, "_build_activity",
        lambda limit, since=None, **_kw: ActivityResponse(items=[]),
    )
    _log_inbound("a private matter", private=True)

    anyone = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    token = PRINCIPAL_DELIVERY.set(True)
    try:
        own = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    finally:
        PRINCIPAL_DELIVERY.reset(token)

    assert seen == [False, True]
    assert calls[0]["live"].inbound == ()  # type: ignore[attr-defined]
    assert "a private matter" in "\n".join(calls[1]["live"].inbound)  # type: ignore[attr-defined]
    # The run that used a private row says so, so its text stays out of the
    # shared run history; the one that did not keeps it.
    assert next(e for e in anyone if e.type == "result").data["private_to_principal"] is False
    assert next(e for e in own if e.type == "result").data["private_to_principal"] is True


@pytest.mark.asyncio
async def test_reflection_flags_reach_the_brief(
    tmp_path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from openexecutive.workflows import persistence

    monkeypatch.setattr(persistence, "DB_PATH", tmp_path / "runs.db")
    persistence.initialize_runs_db()
    persistence.create_run("r1", "executive_reflection", "Executive Reflection", {})
    persistence.complete_run(
        "r1",
        "**Acted on:**\n- DM'd Sam\n\n**Flagged for the brief:**\n- Audit deadline "
        "is Friday\n\n**Quiet:** nothing else.",
    )
    calls = _capture(monkeypatch)
    _stub_aggregators(monkeypatch)

    _ = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    assert calls[0]["reflection_flags"] == "- Audit deadline is Friday"


def test_stored_artifact_withholds_a_private_brief() -> None:
    from openexecutive.workflows.persistence import PRIVATE_RUN_ARTIFACT, stored_artifact

    assert stored_artifact("text", private_to_principal=False) == "text"
    assert stored_artifact("text", private_to_principal=True) == PRIVATE_RUN_ARTIFACT
    assert stored_artifact("", private_to_principal=True) == ""


@pytest.mark.parametrize(
    ("session_id", "expected"),
    [("slack:dm:U1", True), ("slack:channel:C1:U1", False), ("discord:guild:1:2", False)],
)
def test_a_chat_run_reads_private_rows_only_in_a_private_conversation(
    monkeypatch: pytest.MonkeyPatch, session_id: str, expected: bool,
) -> None:
    """The principal asking in a shared channel gets the reply posted there,
    so their private rows stay out of it."""
    from types import SimpleNamespace

    from openexecutive.orchestrator import people_tools
    from openexecutive.orchestrator.schedule_tools import current_session
    from openexecutive.workflows import morning_brief

    monkeypatch.setattr(people_tools, "is_principal_on_verified_surface", lambda s: True)
    session = SimpleNamespace(
        session_id=session_id, origin_channel=session_id.split(":", 1)[0], from_web_chat=False,
    )
    token = current_session.set(session)  # type: ignore[arg-type]
    try:
        assert morning_brief._private_ok() is expected
    finally:
        current_session.reset(token)


def test_a_private_row_past_the_top_groups_still_counts() -> None:
    from openexecutive.briefing.live_signals import LiveSignals
    from openexecutive.workflows.morning_brief import _differs

    keys = {"inbound": ["a|b|1"], "stuck": [], "drafts": 0, "conversations": [], "calendar": ""}
    own = LiveSignals(inbound_total=12, keys=keys)
    shared = LiveSignals(inbound_total=11, keys=dict(keys))
    assert _differs(own, shared) is True
    assert _differs(shared, LiveSignals(inbound_total=11, keys=dict(keys))) is False
    # Untied mail in the owner's own inbox is theirs too.
    untied = LiveSignals(
        inbound_total=11, keys=dict(keys),
        inbox_others=("Chase: your statement is ready",), inbox_others_total=1,
    )
    assert _differs(untied, shared) is True


# --------------------------------------------------------------------------- #
# Grounding (briefing/grounding.py): what ships names only what the context holds
# --------------------------------------------------------------------------- #


def _ground_in_isolation(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    from openexecutive.briefing import grounding

    monkeypatch.setattr(grounding, "profile_sources", lambda: [])
    monkeypatch.setattr(grounding, "org_sources", lambda: [])
    monkeypatch.setattr(grounding, "roster", lambda: [])
    monkeypatch.setattr(grounding, "grounding_mode", lambda: "enforce")
    rows: list[dict[str, object]] = []

    def _log(event_type: str, summary: str, **kw: object) -> None:
        if event_type == "grounding":
            rows.append({"summary": summary, **kw})

    monkeypatch.setattr("openexecutive.audit.log_event", _log)
    return rows


def _stub_lease_board(monkeypatch: pytest.MonkeyPatch) -> None:
    from openexecutive.api.routes.today import ProposalItem

    monkeypatch.setattr(
        today_route, "_build_today",
        lambda **_kw: TodayResponse(departments=[], people=[], proposals=[
            ProposalItem(
                alert_id=1, headline="Renew Acme lease for 48 units", body="b",
                routed_to_person_id=None, suggested_action="",
                created_at="2099-01-01T00:00:00+00:00", topic_tags=[],
            ),
        ]),
    )
    monkeypatch.setattr(
        today_route, "_build_activity", lambda limit, since=None, **_kw: ActivityResponse(items=[])
    )


class _SeqProvider:
    def __init__(self, texts: list[str]) -> None:
        self.texts = list(texts)
        self.calls: list[dict[str, object]] = []

    async def messages_create(self, **kw: object) -> object:
        from types import SimpleNamespace

        self.calls.append(kw)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=self.texts.pop(0))])


@pytest.mark.asyncio
async def test_morning_brief_holds_back_a_fabricated_colleague_and_cites_figures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from openexecutive import providers

    rows = _ground_in_isolation(monkeypatch)
    _stub_lease_board(monkeypatch)
    captured: dict[str, object] = {}
    draft = (
        "**Needs you**\n- Renew Acme lease for 48 units\n"
        "- Marcus Lee wants a call about 52 units"
    )

    async def _synth(**kw: object) -> str:
        captured.update(kw)
        return draft

    monkeypatch.setattr(briefing_narrative, "synthesize_briefing_narrative", _synth)
    # The one repair attempt changes nothing, so the line is dropped.
    repair = _SeqProvider([draft])
    monkeypatch.setattr(providers, "get_provider", lambda _m: repair)
    monkeypatch.setattr("openexecutive.agents.utility_fast.get_fast_model", lambda: "claude-test")

    events = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    artifact = next(e for e in events if e.type == "artifact").content

    # The synthesizer got the context the grounding pass checked against.
    assert "Renew Acme lease for 48 units" in str(captured["rendered_context"])
    assert "'Marcus Lee', '52'" in repair.calls[0]["messages"][0]["content"]  # type: ignore[index]
    assert "Marcus" not in artifact
    assert "- Renew Acme lease for 48 units" in artifact
    # The held-back line is listed in Memory, never told in the brief itself.
    assert "I left out" not in artifact
    assert "[1]" not in artifact and "**Sources**" not in artifact
    step = next(e for e in events if e.type == "step_done" and e.step_id == "synthesize")
    assert "1 line(s) held back" in step.summary
    [row] = rows
    assert row["private"] is False
    assert row["details"]["names_bad"] == ["Marcus Lee"]  # type: ignore[index]


@pytest.mark.asyncio
async def test_eod_digest_keeps_a_repair_that_grounds_it(monkeypatch: pytest.MonkeyPatch) -> None:
    from openexecutive import providers
    from openexecutive.workflows.end_of_day_digest import (
        EndOfDayDigestInput,
        EndOfDayDigestWorkflow,
    )

    rows = _ground_in_isolation(monkeypatch)
    _stub_lease_board(monkeypatch)
    provider = _SeqProvider([
        "**Still pending**\n- Acme lease, 48 units — Marcus Lee is blocking",
        "**Still pending**\n- Acme lease, 48 units",
    ])
    monkeypatch.setattr(providers, "get_provider", lambda _m: provider)
    monkeypatch.setattr("openexecutive.agents.utility_fast.get_fast_model", lambda: "claude-test")

    events = [e async for e in EndOfDayDigestWorkflow().run(EndOfDayDigestInput(), MagicMock())]
    artifact = next(e for e in events if e.type == "artifact").content

    assert len(provider.calls) == 2
    assert provider.calls[1]["system"] == provider.calls[0]["system"]
    assert artifact.startswith("**Still pending**\n- Acme lease, 48 units")
    assert "Marcus" not in artifact and "I left out" not in artifact
    [row] = rows
    assert row["details"]["repaired"] is True  # type: ignore[index]
    assert row["details"]["held_back"] == []  # type: ignore[index]


@pytest.mark.asyncio
async def test_solo_sections_are_left_out_of_a_shared_brief(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`principal_due_soon` and `build_top_three` both resolve the lowest-id
    principal and take no recipient, so on a solo workspace with
    co-principals — where the brief is generated SHARED and fanned out to all
    of them — they would put one founder's own commitments and their calendar
    event titles in the other's DM. Gated on `_private_ok`, like the
    calendar read directly below them."""
    from openexecutive.workflows import morning_brief

    _capture(monkeypatch)
    _stub_aggregators(monkeypatch)
    monkeypatch.setattr(
        "openexecutive.memory.workspace_settings.effective_workspace_mode",
        lambda _session=None: "solo",
    )

    due_calls: list[object] = []
    top_calls: list[object] = []
    monkeypatch.setattr(
        "openexecutive.attunement.open_loops.principal_due_soon",
        lambda **kw: due_calls.append(kw) or [],
    )

    async def _top_three(_due: object, **_kw: object) -> tuple[list[object], object]:
        top_calls.append(_due)
        return [], None

    monkeypatch.setattr("openexecutive.briefing.top_three.build_top_three", _top_three)

    # Shared run (no PRINCIPAL_DELIVERY): neither principal-keyed read fires.
    [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    assert (due_calls, top_calls) == ([], [])

    # The sole-principal run still gets them — that is the whole solo brief.
    token = morning_brief.PRINCIPAL_DELIVERY.set(True)
    try:
        [
            e
            async for e in MorningBriefWorkflow().run(
                MorningBriefInput(force_full=True), MagicMock()
            )
        ]
    finally:
        morning_brief.PRINCIPAL_DELIVERY.reset(token)
    assert len(due_calls) == 1 and len(top_calls) == 1


@pytest.mark.asyncio
async def test_a_co_principal_running_the_brief_sees_no_private_solo_sections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`_private_ok` answers "may this READER see principal-private data" —
    true for any principal on a verified private surface — not "is this data
    theirs". `principal_due_soon` and `build_top_three` resolve the lowest-id
    row, so a co-principal running the brief from their own DM would be handed
    the other founder's commitments and calendar titles. Both conditions are
    needed and neither implies the other."""
    from openexecutive.people import store as people_store
    from openexecutive.workflows import morning_brief

    _capture(monkeypatch)
    _stub_aggregators(monkeypatch)
    monkeypatch.setattr(
        "openexecutive.memory.workspace_settings.effective_workspace_mode",
        lambda _session=None: "solo",
    )
    due_calls: list[object] = []
    monkeypatch.setattr(
        "openexecutive.attunement.open_loops.principal_due_soon",
        lambda **kw: due_calls.append(kw) or [],
    )

    async def _top_three(_due: object, **_kw: object) -> tuple[list[object], object]:
        raise AssertionError("top three built for a co-principal reader")

    monkeypatch.setattr("openexecutive.briefing.top_three.build_top_three", _top_three)

    people_store.upsert_person(full_name="Ada", is_principal=True)
    people_store.upsert_person(full_name="Grace", is_principal=True)

    # A reader who passes `_private_ok` — as the scheduler's own run does, and
    # as a principal on their own verified surface does.
    token = morning_brief.PRINCIPAL_DELIVERY.set(True)
    try:
        [
            e
            async for e in MorningBriefWorkflow().run(
                MorningBriefInput(force_full=True), MagicMock()
            )
        ]
    finally:
        morning_brief.PRINCIPAL_DELIVERY.reset(token)

    assert due_calls == []  # not read at all, so it cannot be mis-attributed


@pytest.mark.asyncio
async def test_a_co_principal_reader_gets_no_owner_keyed_live_signals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The same gate, three lines further down, for the reads the test above
    does not cover.

    `refresh_calendar` resolves `find_principal_person()` and asks for THAT
    person's `calendar_id` (`top_three.read_todays_calendar`), and
    `gather_live_signals(include_private=True)` hands back the same person's
    chat titles (`live_signals._conversations`) plus an install-wide draft
    count keyed to nobody (`live_signals._drafts`). Neither takes a recipient,
    so both were gated on `_private_ok()` alone while the solo block above
    them also asked the roster — and a co-principal running the brief from
    their own DM therefore received the lowest-id founder's day.

    The sibling test above stubs `build_top_three` and `principal_due_soon`;
    the autouse fixture stubs `refresh_calendar` to None. So nothing asserted
    on these reads, and the leak sat one gate away from the one that was
    fixed.
    """
    from openexecutive.briefing import live_signals
    from openexecutive.people import store as people_store
    from openexecutive.workflows import morning_brief

    _capture(monkeypatch)
    _stub_aggregators(monkeypatch)

    conversation_reads: list[object] = []
    monkeypatch.setattr(
        live_signals,
        "_conversations",
        lambda since, tz, now=None: conversation_reads.append(since) or ([], []),
    )
    calendar_reads: list[object] = []

    async def _calendar(now: object = None, **kw: object) -> None:
        calendar_reads.append(now)
        return None

    monkeypatch.setattr(live_signals, "refresh_calendar", _calendar)

    people_store.upsert_person(full_name="Ada", is_principal=True)
    people_store.upsert_person(full_name="Grace", is_principal=True)

    token = morning_brief.PRINCIPAL_DELIVERY.set(True)
    try:
        [
            e
            async for e in MorningBriefWorkflow().run(
                MorningBriefInput(force_full=True), MagicMock()
            )
        ]
    finally:
        morning_brief.PRINCIPAL_DELIVERY.reset(token)

    assert conversation_reads == []
    assert calendar_reads == []

    # Control: a sole principal is the one reader these reads are about, and
    # still gets them — otherwise this test would pass on a brief that simply
    # never reads a calendar.
    people_store.archive_person(
        next(p.id for p in people_store.active_principals() if p.full_name == "Grace")
    )
    token = morning_brief.PRINCIPAL_DELIVERY.set(True)
    try:
        [
            e
            async for e in MorningBriefWorkflow().run(
                MorningBriefInput(force_full=True), MagicMock()
            )
        ]
    finally:
        morning_brief.PRINCIPAL_DELIVERY.reset(token)

    assert len(conversation_reads) == 1
    assert len(calendar_reads) == 1


@pytest.mark.asyncio
async def test_the_first_week_block_reaches_the_brief_its_fingerprint_and_privacy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from openexecutive.briefing import first_week
    from openexecutive.workflows import morning_brief

    calls = _capture(monkeypatch)
    _stub_aggregators(monkeypatch)
    asked: list[bool] = []

    async def _getting_started(*, include_inbox: bool, now: object = None, solo: bool = False) -> object:
        asked.append(include_inbox)
        if include_inbox:
            return first_week.GettingStarted(
                text=f"{first_week.HEADER}\nWAITING ON YOU IN YOUR OWN INBOX (…):\n- Dana Reyes: Renewal",
                keys=["inbox:m1"], private=True,
            )
        return first_week.GettingStarted()

    plain = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    monkeypatch.setattr(first_week, "getting_started", _getting_started)
    shared = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    assert first_week.HEADER not in str(calls[-1]["rendered_context"])
    token = morning_brief.PRINCIPAL_DELIVERY.set(True)
    try:
        delivered = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(force_full=True), MagicMock())]
    finally:
        morning_brief.PRINCIPAL_DELIVERY.reset(token)
    assert asked == [False, True]
    assert "- Dana Reyes: Renewal" in str(calls[-1]["rendered_context"])

    def result(events: list[object]) -> dict[str, object]:
        return next(e for e in events if e.type == "result").data  # type: ignore[attr-defined]

    assert result(shared)["private_to_principal"] is False
    assert result(delivered)["private_to_principal"] is True
    assert result(shared)["brief_fingerprint"] == result(plain)["brief_fingerprint"]
    assert result(delivered)["brief_fingerprint"] != result(shared)["brief_fingerprint"]


@pytest.mark.asyncio
async def test_the_brief_knows_now_and_who_reads_it(
    tmp_path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a NOW line a subject's "call tomorrow" from yesterday read as
    today's, and without THE READER the brief named its own reader."""
    from openexecutive.people import store as people_store

    db = tmp_path / "people.db"
    monkeypatch.setattr(people_store, "DB_PATH", db)
    people_store.initialize_db(db)
    people_store.upsert_person(full_name="Pat Owner", email="pat@x.com", is_principal=True)
    calls = _capture(monkeypatch)
    _stub_aggregators(monkeypatch)

    [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]

    rendered = str(calls[-1]["rendered_context"])
    assert "\nNOW: " in rendered and " local time" in rendered
    assert "THE READER (the person this is written for" in rendered
    assert "Pat Owner (pat@x.com)" in rendered
    assert getattr(calls[-1]["reader"], "name", None) == "Pat Owner"


@pytest.mark.asyncio
async def test_the_eod_digest_knows_who_reads_it(
    tmp_path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from openexecutive import providers
    from openexecutive.people import store as people_store
    from openexecutive.workflows.end_of_day_digest import (
        EndOfDayDigestInput,
        EndOfDayDigestWorkflow,
    )

    db = tmp_path / "people.db"
    monkeypatch.setattr(people_store, "DB_PATH", db)
    people_store.initialize_db(db)
    people_store.upsert_person(full_name="Pat Owner", email="pat@x.com", is_principal=True)
    _stub_lease_board(monkeypatch)
    provider = _SeqProvider(["Quiet day — nothing carrying forward."])
    monkeypatch.setattr(providers, "get_provider", lambda _m: provider)
    monkeypatch.setattr("openexecutive.agents.utility_fast.get_fast_model", lambda: "claude-test")

    [e async for e in EndOfDayDigestWorkflow().run(EndOfDayDigestInput(), MagicMock())]

    content = provider.calls[0]["messages"][0]["content"]  # type: ignore[index]
    assert content.startswith("THE READER (the person this is written for")
    assert "Pat Owner (pat@x.com)" in content.splitlines()[0]
    assert "pat@x.com" not in "\n".join(content.splitlines()[1:])
    assert "Never write their name" in str(provider.calls[0]["system"])


@pytest.mark.asyncio
@pytest.mark.parametrize("has_principal", [True, False])
async def test_eod_digest_is_written_to_its_reader(
    monkeypatch: pytest.MonkeyPatch, has_principal: bool,
) -> None:
    from openexecutive import providers
    from openexecutive.api.routes.today import ProposalItem
    from openexecutive.briefing.reader import Reader
    from openexecutive.workflows import end_of_day_digest
    from openexecutive.workflows.end_of_day_digest import (
        EndOfDayDigestInput,
        EndOfDayDigestWorkflow,
    )

    _ground_in_isolation(monkeypatch)
    monkeypatch.setattr(
        today_route, "_build_today",
        lambda **_kw: TodayResponse(departments=[], people=[], proposals=[
            ProposalItem(
                alert_id=1, headline="Pat Owner (pat@x.com) asked to renew the Acme lease",
                body="b", routed_to_person_id=None, suggested_action="",
                created_at="2099-01-01T00:00:00+00:00", topic_tags=[],
            ),
        ]),
    )
    monkeypatch.setattr(
        today_route, "_build_activity", lambda limit, since=None, **_kw: ActivityResponse(items=[])
    )
    pat = Reader("Pat Owner", ("pat@x.com",)) if has_principal else None
    monkeypatch.setattr(end_of_day_digest, "principal_reader", lambda: pat)
    draft = "**Still pending**\n- Pat Owner emailed the Executive about the Acme lease."
    provider = _SeqProvider([draft, draft])
    monkeypatch.setattr(providers, "get_provider", lambda _m: provider)
    monkeypatch.setattr("openexecutive.agents.utility_fast.get_fast_model", lambda: "claude-test")

    events = [e async for e in EndOfDayDigestWorkflow().run(EndOfDayDigestInput(), MagicMock())]
    artifact = next(e for e in events if e.type == "artifact").content
    sent = str(provider.calls[0]["messages"][0]["content"])  # type: ignore[index]

    if has_principal:
        assert sent.startswith("THE READER")
        body = sent.split("\n", 1)[1]
        assert "Pat Owner" not in body and "pat@x.com" not in body
        assert "the reader (the reader) asked to renew the Acme lease" in body
        assert "- You emailed me about the Acme lease." in artifact
    else:
        assert not sent.startswith("THE READER")
        assert "Pat Owner (pat@x.com) asked to renew" in sent
        assert "- Pat Owner emailed the Executive about the Acme lease." in artifact


@pytest.mark.asyncio
async def test_brief_lines_only_on_the_delivery_to_the_principal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The principal's raise, fixed and leave-out lines come
    from their own chats, so a brief someone else starts never carries them."""
    from openexecutive.workflows.morning_brief import PRINCIPAL_DELIVERY

    _capture(monkeypatch)
    _stub_aggregators(monkeypatch)
    real = briefing_narrative.render_briefing_context
    asked: list[object] = []

    def _render(**kw: object) -> str:
        asked.append(kw.get("requests_of"))
        return real(**kw)  # type: ignore[arg-type]

    monkeypatch.setattr(briefing_narrative, "render_briefing_context", _render)
    monkeypatch.setattr(today_route, "principal_id", lambda: 7)
    _ = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    token = PRINCIPAL_DELIVERY.set(True)
    try:
        _ = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    finally:
        PRINCIPAL_DELIVERY.reset(token)
    assert asked == [None, 7]


@pytest.mark.asyncio
async def test_a_raised_line_filed_on_a_quiet_day_unsuppresses_the_brief(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from openexecutive.api.routes import today as today_route
    from openexecutive.briefing import brief_requests

    _capture(monkeypatch)
    _stub_aggregators(monkeypatch)
    monkeypatch.setattr("openexecutive.workflows.morning_brief._private_ok", lambda: True)
    monkeypatch.setattr(today_route, "principal_id", lambda: 1)
    first = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    fp = next(e for e in first if e.type == "result").data["brief_fingerprint"]
    brief_state.record_delivered("principal_brief_morning", fp, "FULL BRIEF")
    row, _ = brief_requests.place(
        brief_requests.KIND_RAISE, "You said the Cedar Court lease was signed. Want me to file it?",
        source_quote="q", person_id=1,
    )
    assert row is not None
    second = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
    assert next(e for e in second if e.type == "result").data["suppressed"] is False


@pytest.mark.asyncio
async def test_a_project_in_the_top_three_keeps_the_brief_out_of_the_shared_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A project in the top three is a title from the principal's own topic
    pages, so the brief that lists it is private to them."""
    from openexecutive.briefing import top_three
    from openexecutive.memory import workspace_settings
    from openexecutive.workflows import morning_brief

    _capture(monkeypatch)
    _stub_aggregators(monkeypatch)
    monkeypatch.setattr(workspace_settings, "effective_workspace_mode", lambda _s=None: "solo")
    monkeypatch.setattr("openexecutive.attunement.open_loops.principal_due_soon", lambda **_k: [])
    picked: list[dict[str, object]] = []

    async def _build(_due: object, **_k: object) -> tuple[list[dict[str, object]], None]:
        return list(picked), None

    monkeypatch.setattr(top_three, "build_top_three", _build)

    async def run() -> dict[str, object]:
        token = morning_brief.PRINCIPAL_DELIVERY.set(True)
        try:
            events = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(force_full=True), MagicMock())]
        finally:
            morning_brief.PRINCIPAL_DELIVERY.reset(token)
        return next(e for e in events if e.type == "result").data  # type: ignore[no-any-return]

    picked[:] = [{"key": "goal:1:at_risk", "kind": "goal", "text": "Sales: Clients", "why": "at risk"}]
    assert (await run())["private_to_principal"] is False
    picked[:] = [{"key": "project:4", "kind": "project", "text": "Acquire Northwind", "why": "quiet"}]
    assert (await run())["private_to_principal"] is True


@pytest.mark.asyncio
async def test_the_top_three_reads_the_principals_pages_only_when_the_brief_is_theirs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A brief the principal asks for in their own private chat reads their
    project pages like the delivery to them; any other brief reads none."""
    from types import SimpleNamespace

    from openexecutive.briefing import top_three
    from openexecutive.memory import workspace_settings
    from openexecutive.people import registry as people_registry
    from openexecutive.workflows import morning_brief

    _capture(monkeypatch)
    _stub_aggregators(monkeypatch)
    monkeypatch.setattr(workspace_settings, "effective_workspace_mode", lambda _s=None: "solo")
    monkeypatch.setattr("openexecutive.attunement.open_loops.principal_due_soon", lambda **_k: [])
    monkeypatch.setattr(people_registry, "get_principal", lambda: SimpleNamespace(id=7))
    readers: list[object] = []

    async def _build(_due: object, **kw: object) -> tuple[list[dict[str, object]], None]:
        readers.append(kw.get("reader"))
        return [], None

    monkeypatch.setattr(top_three, "build_top_three", _build)
    for theirs in (True, False):
        monkeypatch.setattr(morning_brief, "_private_ok", lambda theirs=theirs: theirs)
        _ = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(force_full=True), MagicMock())]
    # The fork builds the solo top three only for a brief that is the
    # principal's alone (`own_private_ok`), so any other brief reads no pages
    # because it builds none.
    assert readers == [7]


@pytest.mark.asyncio
async def test_the_week_ahead_is_never_the_quiet_line_and_reads_the_week(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime, timedelta

    from openexecutive.briefing import week_ahead
    from openexecutive.briefing.top_three import CalendarEvent
    from openexecutive.workflows.morning_brief import PRINCIPAL_DELIVERY

    captured: list[dict[str, object]] = []

    async def _synth(**kw: object) -> str:
        captured.append(kw)
        return "WEEK BRIEF"

    start = datetime.now(UTC) + timedelta(days=2)
    week = [CalendarEvent(title="Board prep", start=start, end=start + timedelta(hours=1))]

    async def _read_week(now: object, tz: object) -> week_ahead.WeekCalendar:
        return week_ahead.WeekCalendar(events=list(week))

    monkeypatch.setattr(briefing_narrative, "synthesize_briefing_narrative", _synth)
    monkeypatch.setattr(week_ahead, "read_week_calendar", _read_week)
    _stub_aggregators(monkeypatch)

    token = PRINCIPAL_DELIVERY.set(True)
    try:
        first = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(), MagicMock())]
        fp = next(e for e in first if e.type == "result").data["brief_fingerprint"]
        brief_state.record_delivered("principal_brief_morning", fp, "FULL BRIEF")
        # The same world: a daily brief would be the one line, the week ahead is not.
        events = [
            e async for e in MorningBriefWorkflow().run(MorningBriefInput(week_ahead=True), MagicMock())
        ]
    finally:
        PRINCIPAL_DELIVERY.reset(token)

    results = [e for e in events if e.type == "result"]
    assert results[0].data["suppressed"] is False
    assert len(captured) == 2
    context = str(captured[1]["rendered_context"])
    assert context.startswith(week_ahead.INSTRUCTION)
    assert "THE WEEK AHEAD" in context and "Board prep" in context
    # The week's calendar is the owner's: the brief stays out of shared run history.
    assert all(r.data["private_to_principal"] is True for r in results)
    assert next(e for e in events if e.type == "artifact").content == "WEEK BRIEF"


@pytest.mark.asyncio
async def test_a_week_ahead_someone_else_runs_reads_no_calendar(monkeypatch: pytest.MonkeyPatch) -> None:
    from openexecutive.briefing import week_ahead

    captured: list[dict[str, object]] = []
    read: list[bool] = []

    async def _synth(**kw: object) -> str:
        captured.append(kw)
        return "WEEK BRIEF"

    async def _read_week(now: object, tz: object) -> week_ahead.WeekCalendar:
        read.append(True)
        return week_ahead.WeekCalendar(events=[])

    monkeypatch.setattr(briefing_narrative, "synthesize_briefing_narrative", _synth)
    monkeypatch.setattr(week_ahead, "read_week_calendar", _read_week)
    _stub_aggregators(monkeypatch)
    events = [e async for e in MorningBriefWorkflow().run(MorningBriefInput(week_ahead=True), MagicMock())]
    assert read == []
    assert "Calendar: not connected" in str(captured[0]["rendered_context"])
    assert next(e for e in events if e.type == "result").data["private_to_principal"] is False
