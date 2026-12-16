"""Test that PR-C's executive_reflection extension renders external
signals correctly in its context block."""
from __future__ import annotations

from openexecutive.workflows.executive_reflection import (
    _render_reflection_context,
)


def _empty_today() -> dict:
    return {"departments": [], "people": [], "proposals": []}


def test_render_includes_external_signals_section() -> None:
    """What the watch list showed (a card or a brief line) appears, fenced as
    the watched source's words, with the day and the initiative it touched."""
    signals = [
        {
            "severity_hint": "urgent",
            "source_kind": "stock",
            "normalized_summary": "Apple (AAPL) down 7.0% vs prev close",
            "processed_outcome": "alerted",
            "captured_at": "2026-05-27T09:00:00+00:00",
        },
        {
            "severity_hint": "high",
            "source_kind": "query",
            "normalized_summary": "Rival cuts prices",
            "processed_outcome": "brief_line",
            "enrichment": {"matched_initiative": "Pricing refresh"},
        },
    ]
    rendered = _render_reflection_context(
        period_label="2026-05-28",
        today_data=_empty_today(),
        activity=[],
        recent_alerts=[],
        external_signals=signals,
    )
    assert "FOUND ON THE WATCH LIST" in rendered
    assert "- 2026-05-27 [stock, card] Apple (AAPL) down 7.0% vs prev close" in rendered
    assert "- [query, brief line] Rival cuts prices" in rendered
    assert "Pricing refresh" not in rendered  # an older row's project isn't shown
    assert "<untrusted_content" in rendered


def test_render_skips_external_section_when_empty() -> None:
    """No EXTERNAL SIGNALS block when the list is empty — keeps the
    reflection prompt terse on quiet days."""
    rendered = _render_reflection_context(
        period_label="2026-05-28",
        today_data=_empty_today(),
        activity=[],
        recent_alerts=[],
        external_signals=[],
    )
    assert "FOUND ON THE WATCH LIST" not in rendered
    # When everything is empty the function still emits the "nothing
    # worth acting on" fallback — verify that still triggers.
    assert "No signals worth acting on" in rendered


def test_render_truncates_long_signals_list() -> None:
    """The render cap (10) keeps a runaway scan from blowing the prompt budget."""
    signals = [
        {
            "severity_hint": "low",
            "source_kind": "rss",
            "normalized_summary": f"Entry {i}",
            "processed_outcome": "alerted",
        }
        for i in range(50)
    ]
    rendered = _render_reflection_context(
        period_label="2026-05-28",
        today_data=_empty_today(),
        activity=[],
        recent_alerts=[],
        external_signals=signals,
    )
    # The 10th is in, the 11th is out.
    assert "Entry 9" in rendered
    assert "Entry 10" not in rendered


# --------------------------------------------------------------------------- #
# Yesterday's standup + review verdicts (alert lifecycle)
# --------------------------------------------------------------------------- #


def test_render_includes_previous_reflection_block_and_caps_it() -> None:
    rendered = _render_reflection_context(
        period_label="2026-09-11",
        today_data=_empty_today(),
        activity=[],
        recent_alerts=[],
        external_signals=[],
        previous_reflection="**Acted on:** DM'd Dana about the renewal\n" + ("x" * 5000),
    )
    assert "YESTERDAY'S STANDUP (already handled — do not repeat):" in rendered
    assert "DM'd Dana about the renewal" in rendered
    assert len(rendered) < 2500


def test_render_skips_previous_block_when_none() -> None:
    rendered = _render_reflection_context(
        period_label="2026-09-11",
        today_data=_empty_today(),
        activity=[],
        recent_alerts=[],
        external_signals=[],
    )
    assert "YESTERDAY'S STANDUP" not in rendered


def test_render_open_alerts_carry_alert_id_and_review_verdict() -> None:
    rendered = _render_reflection_context(
        period_label="2026-09-11",
        today_data=_empty_today(),
        activity=[],
        recent_alerts=[
            {
                "alert_id": 42, "severity": "high", "headline": "Acme renewal at risk",
                "topic_tags": ["customer"], "review_verdict": "relevant",
                "review_note": "Dana has not replied in 3 days", "recommended_move": "nudge",
            },
            {"alert_id": 43, "severity": "low", "headline": "plain", "topic_tags": []},
        ],
        external_signals=[],
    )
    assert "alert_id=42 [high] Acme renewal at risk tags=customer review=relevant (Dana has not replied in 3 days) next=nudge" in rendered
    assert "alert_id=43 [low] plain tags=" in rendered
    assert "review=" not in rendered.split("alert_id=43")[1]


def test_reflection_prompt_has_memory_rule_and_never_instructs_ack_alert() -> None:
    from openexecutive.workflows.executive_reflection import _build_reflection_system

    prompt = _build_reflection_system({"discord"}, True)
    assert "YESTERDAY'S STANDUP" in prompt
    assert "Do NOT re-act" in prompt
    assert "ack_alert" not in prompt


# --------------------------------------------------------------------------- #
# New vs still open: a card the last look already flagged is never "new"
# --------------------------------------------------------------------------- #


def test_open_alerts_say_whether_they_came_in_since_the_last_look(monkeypatch) -> None:
    from zoneinfo import ZoneInfo

    from openexecutive.memory import workspace_settings

    monkeypatch.setattr(workspace_settings, "get_user_timezone", lambda: ZoneInfo("America/New_York"))
    rendered = _render_reflection_context(
        period_label="2026-12-05",
        today_data=_empty_today(),
        activity=[],
        recent_alerts=[
            {"alert_id": 33, "severity": "urgent", "headline": "Payroll details asked for",
             "topic_tags": [], "created_at": "2026-12-05T08:10:00+00:00"},
            {"alert_id": 34, "severity": "high", "headline": "Bank change asked for",
             "topic_tags": [], "created_at": "2026-12-05T10:05:00+00:00"},
            # Made by the last look itself, while it ran.
            {"alert_id": 35, "severity": "high", "headline": "Door code asked for",
             "topic_tags": [], "created_at": "2026-12-05T09:31:20+00:00"},
        ],
        external_signals=[],
        previous_reflection="**Flagged for the brief:** - Payroll details asked for",
        last_look=("2026-12-05T09:30:00+00:00", "2026-12-05T09:32:00+00:00"),
    )
    old = rendered.split("alert_id=33")[1].split("\n")[0]
    new = rendered.split("alert_id=34")[1].split("\n")[0]
    assert "raised=Sat Dec 5, 3:10 AM" in old
    assert "(open at your last look)" in old
    during = rendered.split("alert_id=35")[1].split("\n")[0]
    assert "(new since your last look)" in new
    assert "came in while your last look ran" in during and "(new since" not in during
    assert "your last look, at Sat Dec 5, 4:32 AM, which may be from today" in rendered


def test_open_alerts_carry_no_mark_without_a_last_look() -> None:
    rendered = _render_reflection_context(
        period_label="2026-12-05",
        today_data=_empty_today(),
        activity=[],
        recent_alerts=[
            {"alert_id": 33, "severity": "urgent", "headline": "Payroll details asked for",
             "topic_tags": [], "created_at": "2026-12-05T08:10:00+00:00"},
        ],
        external_signals=[],
    )
    assert "last look" not in rendered


def test_flag_rule_never_calls_a_still_open_item_new() -> None:
    from openexecutive.workflows.executive_reflection import (
        _build_reflection_system,
        _build_reflection_system_solo,
    )

    for prompt in (_build_reflection_system({"discord"}, True), _build_reflection_system_solo()):
        assert "still open, never new" in prompt
        assert "since your last look" in prompt


def test_last_look_is_when_the_last_run_finished(monkeypatch) -> None:
    """A card the last look made while it ran is not new to the next one:
    the cut-off for "new since" is when that run finished."""
    from openexecutive.workflows import executive_reflection, persistence

    monkeypatch.setattr(persistence, "list_runs", lambda **_: [
        {"created_at": "2026-12-05T09:30:00+00:00", "updated_at": "2026-12-05T09:32:00+00:00"},
    ])
    assert executive_reflection._last_look() == ("2026-12-05T09:30:00+00:00", "2026-12-05T09:32:00+00:00")
    assert executive_reflection._last_look_at() == "2026-12-05T09:32:00+00:00"
    monkeypatch.setattr(persistence, "list_runs", lambda **_: [])
    assert executive_reflection._last_look() is None


def test_wake_lists_cards_from_the_last_looks_run_and_marks_them(monkeypatch) -> None:
    """A card another source raised while the last look ran stays on the
    wake's list (that look never read it), marked so the look's own isn't
    called new."""
    from types import SimpleNamespace

    from openexecutive.alerts import lifecycle, models
    from openexecutive.workflows import executive_reflection

    cards = [
        SimpleNamespace(id=39, headline="Before", created_at="2026-12-05T09:00:00+00:00"),
        SimpleNamespace(id=40, headline="Mail landed mid-run", created_at="2026-12-05T09:31:00+00:00"),
        SimpleNamespace(id=41, headline="After", created_at="2026-12-05T09:40:00+00:00"),
    ]
    monkeypatch.setattr(lifecycle, "list_live_alerts", lambda limit=50: cards)
    monkeypatch.setattr(models, "is_private_alert", lambda a: False)
    look = ("2026-12-05T09:30:00+00:00", "2026-12-05T09:32:00+00:00")
    lines, _ = executive_reflection._new_cards_since(look[0], look)
    assert [line.split("]")[0] for line in lines] == ["- [40", "- [41"]
    assert "came in while your last look ran" in lines[0]
    assert "came in while" not in lines[1]
