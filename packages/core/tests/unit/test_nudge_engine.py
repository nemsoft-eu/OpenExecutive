"""Tests for the proactive nudge engine."""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from openexecutive.audit import logger as audit_logger_module
from openexecutive.config import Settings
from openexecutive.departments import registry as dept_registry
from openexecutive.departments import store as dept_store
from openexecutive.memory import episodic
from openexecutive.people import registry as people_registry
from openexecutive.people import store as people_store
from openexecutive.scheduler import nudge_engine
from openexecutive.workflows import persistence as wf_persistence


@pytest.fixture(autouse=True)
def _isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "test.db"
    monkeypatch.setattr(dept_store, "DB_PATH", db)
    monkeypatch.setattr(people_store, "DB_PATH", db)
    monkeypatch.setattr(episodic, "DB_PATH", db)
    monkeypatch.setattr(wf_persistence, "DB_PATH", db)
    # Initiative writes mirror to Honcho, which audits: keep those rows out
    # of the default ./episodic_memory.db.
    audit_log = audit_logger_module.AuditLogger(tmp_path / "audit.db")
    monkeypatch.setattr(audit_logger_module, "get_audit_logger", lambda: audit_log)

    dept_registry.invalidate()
    people_registry.invalidate()

    episodic.initialize_db(db)
    dept_store.initialize_db(db)
    people_store.initialize_db(db)
    wf_persistence.initialize_runs_db(db)

    yield

    dept_registry.invalidate()
    people_registry.invalidate()


def _now() -> datetime:
    return datetime.now(UTC)


def _make_person(
    *,
    full_name: str = "Alice CFO",
    slack_user_id: str | None = "U_ALICE",
    preferred: str = "slack",
) -> int:
    return people_store.upsert_person(
        full_name=full_name,
        role="CFO",
        slack_user_id=slack_user_id,
        preferred_channel=preferred,  # type: ignore[arg-type]
    )


def _insert_workflow_run(
    *,
    run_id: str,
    awaiting_person_id: int | None,
    awaiting_until: datetime | None,
    updated_at: datetime,
    title: str = "Vendor renegotiation approval",
) -> None:
    """Insert directly via SQL so we can pin updated_at to whatever we like."""
    until_str = awaiting_until.isoformat() if awaiting_until else None
    with sqlite3.connect(str(episodic.DB_PATH)) as conn:
        conn.execute(
            "INSERT INTO workflow_runs "
            "(run_id, workflow_name, title, status, inputs, created_at, "
            "updated_at, state_json, awaiting_person_id, awaiting_until) "
            "VALUES (?, ?, ?, 'awaiting_human', ?, ?, ?, ?, ?, ?)",
            (
                run_id, "vendor_neg", title, "{}", _now().isoformat(),
                updated_at.isoformat(), "{}", awaiting_person_id, until_str,
            ),
        )
        conn.commit()


def _settings(**overrides: object) -> Settings:
    base = dict(
        nudge_scan_enabled=True,
        nudge_scan_interval_minutes=15,
        nudge_stalled_lead_hours=24,
        nudge_stalled_min_quiet_hours=24,
        nudge_stalled_cooldown_hours=24,
        nudge_commitment_stale_days=3,
        nudge_commitment_cooldown_hours=48,
        nudge_max_defer_days=3,
        nudge_max_per_scan=10,
        nudge_max_per_person_per_scan=2,
        nudge_max_per_scope=3,
    )
    base.update(overrides)
    return base  # type: ignore[return-value]


def _patch_settings(monkeypatch: pytest.MonkeyPatch, **overrides: object) -> None:
    """Make get_settings() return a dataclass-ish stub with our overrides."""
    s = _settings(**overrides)

    class _Stub:
        pass

    stub = _Stub()
    for k, v in s.items():
        setattr(stub, k, v)
    monkeypatch.setattr(nudge_engine, "get_settings", lambda: stub, raising=False)
    # The runner branch and bootstrap call get_settings inside the
    # nudge_engine module, so patching there is sufficient.
    import openexecutive.config as cfg
    monkeypatch.setattr(cfg, "get_settings", lambda: stub)


# ---------------------------------------------------------------------------
# Stalled workflow candidates
# ---------------------------------------------------------------------------

class TestStalledWorkflowCandidates:
    def test_within_lead_and_quiet_is_candidate(self) -> None:
        pid = _make_person()
        now = _now()
        _insert_workflow_run(
            run_id="run_a",
            awaiting_person_id=pid,
            awaiting_until=now + timedelta(hours=12),
            updated_at=now - timedelta(days=2),
        )
        out = nudge_engine._select_stalled_workflow_candidates(
            now, lead_hours=24, min_quiet_hours=24, cooldown_hours=24,
        )
        assert len(out) == 1
        assert out[0].scope_key == "nudge:stalled:run_a"
        assert out[0].source == "stalled"
        assert out[0].person_id == pid
        assert out[0].title == 'Ask for a decision on "Vendor renegotiation approval"'

    def test_recent_update_excluded(self) -> None:
        """A run touched in the last quiet-hours window is still moving."""
        pid = _make_person()
        now = _now()
        _insert_workflow_run(
            run_id="run_b",
            awaiting_person_id=pid,
            awaiting_until=now + timedelta(hours=12),
            updated_at=now - timedelta(hours=1),
        )
        out = nudge_engine._select_stalled_workflow_candidates(
            now, lead_hours=24, min_quiet_hours=24, cooldown_hours=24,
        )
        assert out == []

    def test_no_person_excluded(self) -> None:
        now = _now()
        _insert_workflow_run(
            run_id="run_c",
            awaiting_person_id=None,
            awaiting_until=now + timedelta(hours=12),
            updated_at=now - timedelta(days=2),
        )
        out = nudge_engine._select_stalled_workflow_candidates(
            now, lead_hours=24, min_quiet_hours=24, cooldown_hours=24,
        )
        assert out == []

    def test_already_timed_out_excluded(self) -> None:
        """Resumer handles timed-out runs; we never pile on."""
        pid = _make_person()
        now = _now()
        _insert_workflow_run(
            run_id="run_d",
            awaiting_person_id=pid,
            awaiting_until=now - timedelta(minutes=1),
            updated_at=now - timedelta(days=2),
        )
        out = nudge_engine._select_stalled_workflow_candidates(
            now, lead_hours=24, min_quiet_hours=24, cooldown_hours=24,
        )
        assert out == []

    def test_too_far_in_future_excluded(self) -> None:
        pid = _make_person()
        now = _now()
        _insert_workflow_run(
            run_id="run_e",
            awaiting_person_id=pid,
            awaiting_until=now + timedelta(days=5),
            updated_at=now - timedelta(days=2),
        )
        out = nudge_engine._select_stalled_workflow_candidates(
            now, lead_hours=24, min_quiet_hours=24, cooldown_hours=24,
        )
        assert out == []


# ---------------------------------------------------------------------------
# Stale commitments
# ---------------------------------------------------------------------------

class TestStaleCommitmentCandidates:
    def test_old_awaiting_response_is_candidate(self) -> None:
        now = _now()
        pid = _make_person()
        episodic.insert_scheduled_action(
            run_at=now.isoformat(),
            channel="slack_dm",
            channel_ref="U_BOB",
            intent_text="Please confirm Q3 close",
            assigned_to_person_id=pid,
            awaiting_response_since=now - timedelta(days=4),
        )
        out = nudge_engine._select_stale_commitment_candidates(
            now, stale_days=3, cooldown_hours=48,
        )
        assert len(out) == 1
        assert out[0].source == "commitment"
        assert out[0].person_id == pid
        # Home reads a plain line for the chase, not its instruction.
        assert out[0].title == 'Chase a reply on "Please confirm Q3 close"'

    def test_a_chase_names_the_follow_up_by_its_title(self) -> None:
        now = _now()
        pid = _make_person()
        episodic.insert_scheduled_action(
            run_at=now.isoformat(),
            channel="slack_dm",
            channel_ref="U_BOB",
            intent_text="Ask Bob (1) whether the Q3 close is done and (2) the numbers",
            title="Ask Bob about the Q3 close",
            assigned_to_person_id=pid,
            awaiting_response_since=now - timedelta(days=4),
        )
        [cand] = nudge_engine._select_stale_commitment_candidates(now, stale_days=3, cooldown_hours=48)
        assert cand.title == 'Chase a reply on "Ask Bob about the Q3 close"'

    def test_a_chase_of_a_long_untitled_row_keeps_its_quotes(self) -> None:
        now = _now()
        pid = _make_person()
        episodic.insert_scheduled_action(
            run_at=now.isoformat(), channel="slack_dm", channel_ref="U_BOB",
            intent_text="Check whether Alex Cohen replied to the Nov 25 message on the launch email: (1) can m " * 2,
            assigned_to_person_id=pid, awaiting_response_since=now - timedelta(days=4),
        )
        [cand] = nudge_engine._select_stale_commitment_candidates(now, stale_days=3, cooldown_hours=48)
        assert cand.title.startswith('Chase a reply on "Check whether') and cand.title.endswith('…"')
        assert len(cand.title) <= episodic.SCHEDULED_TITLE_MAX

    def test_recent_awaiting_excluded(self) -> None:
        now = _now()
        pid = _make_person()
        episodic.insert_scheduled_action(
            run_at=now.isoformat(),
            channel="slack_dm",
            channel_ref="U_BOB",
            intent_text="ping",
            assigned_to_person_id=pid,
            awaiting_response_since=now - timedelta(hours=12),
        )
        out = nudge_engine._select_stale_commitment_candidates(
            now, stale_days=3, cooldown_hours=48,
        )
        assert out == []

    def test_nudge_rows_themselves_are_skipped(self) -> None:
        """We never nudge a nudge — would cause an infinite chase loop."""
        now = _now()
        pid = _make_person()
        episodic.insert_scheduled_action(
            run_at=now.isoformat(),
            channel="slack_dm",
            channel_ref="U_X",
            intent_text="nudge body",
            kind="proactive_nudge",
            assigned_to_person_id=pid,
            awaiting_response_since=now - timedelta(days=4),
        )
        out = nudge_engine._select_stale_commitment_candidates(
            now, stale_days=3, cooldown_hours=48,
        )
        assert out == []

    def test_null_person_keeps_fallback_channel(self) -> None:
        now = _now()
        episodic.insert_scheduled_action(
            run_at=now.isoformat(),
            channel="telegram",
            channel_ref="123",
            intent_text="ping vendor",
            awaiting_response_since=now - timedelta(days=5),
        )
        out = nudge_engine._select_stale_commitment_candidates(
            now, stale_days=3, cooldown_hours=48,
        )
        assert len(out) == 1
        assert out[0].person_id is None
        assert out[0].fallback_channel == "telegram"
        assert out[0].fallback_channel_ref == "123"


# ---------------------------------------------------------------------------
# Dedup via scope_key cooldown
# ---------------------------------------------------------------------------

class TestRecentNudgeForScope:
    def test_no_prior_row_returns_false(self) -> None:
        assert not episodic.recent_nudge_for_scope(
            "nudge:stalled:run_xyz", _now() - timedelta(hours=24),
        )

    def test_recent_done_row_returns_true(self) -> None:
        now = _now()
        episodic.insert_scheduled_action(
            run_at=now.isoformat(),
            channel="slack_dm",
            channel_ref="U_X",
            intent_text="nudge",
            kind="proactive_nudge",
            scope_key="nudge:stalled:run_xyz",
        )
        # Mark done so we exercise the "done is still inside the cooldown" branch.
        with sqlite3.connect(str(episodic.DB_PATH)) as conn:
            conn.execute("UPDATE scheduled_actions SET status = 'done'")
            conn.commit()
        assert episodic.recent_nudge_for_scope(
            "nudge:stalled:run_xyz", now - timedelta(hours=24),
        )

    def test_old_row_outside_cooldown_returns_false(self) -> None:
        now = _now()
        # Insert and then back-date created_at to simulate an old row.
        episodic.insert_scheduled_action(
            run_at=now.isoformat(),
            channel="slack_dm",
            channel_ref="U_X",
            intent_text="nudge",
            kind="proactive_nudge",
            scope_key="nudge:stalled:run_xyz",
        )
        old = (now - timedelta(hours=48)).isoformat()
        with sqlite3.connect(str(episodic.DB_PATH)) as conn:
            conn.execute(
                "UPDATE scheduled_actions SET created_at = ?, status = 'done'",
                (old,),
            )
            conn.commit()
        # cooldown = 24h; the row was created 48h ago → outside cooldown.
        assert not episodic.recent_nudge_for_scope(
            "nudge:stalled:run_xyz", now - timedelta(hours=24),
        )

    def test_pending_row_blocks_even_outside_cooldown(self) -> None:
        """An undelivered nudge whose run_at is days away must still block
        re-emission of the same scope_key. This is the deferred-nudge
        case — without it, a scan 25h after a 3-day-deferred nudge would
        emit a duplicate (cooldown=24h, created_at < since)."""
        now = _now()
        episodic.insert_scheduled_action(
            run_at=(now + timedelta(days=3)).isoformat(),
            channel="slack_dm",
            channel_ref="U_X",
            intent_text="deferred nudge",
            kind="proactive_nudge",
            scope_key="nudge:stalled:run_xyz",
        )
        # Back-date created_at to be older than the cooldown window.
        old = (now - timedelta(hours=48)).isoformat()
        with sqlite3.connect(str(episodic.DB_PATH)) as conn:
            conn.execute("UPDATE scheduled_actions SET created_at = ?", (old,))
            conn.commit()
        # cooldown 24h → created_at is 48h ago → outside cooldown, BUT row
        # is still pending → must block.
        assert episodic.recent_nudge_for_scope(
            "nudge:stalled:run_xyz", now - timedelta(hours=24),
        )

    def test_cancelled_row_does_not_block_reemit(self) -> None:
        now = _now()
        episodic.insert_scheduled_action(
            run_at=now.isoformat(),
            channel="slack_dm",
            channel_ref="U_X",
            intent_text="nudge",
            kind="proactive_nudge",
            scope_key="nudge:stalled:run_xyz",
        )
        with sqlite3.connect(str(episodic.DB_PATH)) as conn:
            conn.execute("UPDATE scheduled_actions SET status = 'cancelled'")
            conn.commit()
        assert not episodic.recent_nudge_for_scope(
            "nudge:stalled:run_xyz", now - timedelta(hours=24),
        )


# ---------------------------------------------------------------------------
# Channel routing
# ---------------------------------------------------------------------------

class TestRouteCandidate:
    def test_immediate_when_reachable(self) -> None:
        pid = _make_person(slack_user_id="U_OK", preferred="slack")
        now = _now()
        cand = nudge_engine.NudgeCandidate(
            scope_key="x", intent_text="hi", source="stalled",
            urgency_seconds=0, cooldown=timedelta(hours=1), person_id=pid,
        )
        routed = nudge_engine._route_candidate(cand, now, max_defer_days=3)
        assert routed is not None
        assert routed.channel == "slack_dm"
        assert routed.channel_ref == "U_OK"
        assert routed.deliver_at == now

    def test_quiet_hours_defer_a_nudge_but_not_an_approval_nudge(self) -> None:
        from openexecutive.people.notifications import (
            NotificationSettings,
            QuietHours,
            save_notification_settings,
        )

        pid = _make_person(slack_user_id="U_Q", preferred="slack")
        now = datetime(2026, 10, 14, 23, 0, tzinfo=UTC)
        save_notification_settings(pid, NotificationSettings(
            quiet_hours=QuietHours(enabled=True, start="22:00", end="07:00"), timezone="UTC",
        ))
        cand = nudge_engine.NudgeCandidate(
            scope_key="x", intent_text="hi", source="commitment",
            urgency_seconds=0, cooldown=timedelta(hours=1), person_id=pid,
        )
        routed = nudge_engine._route_candidate(cand, now, max_defer_days=3)
        assert routed is not None
        assert routed.deliver_at == datetime(2026, 10, 15, 7, 0, tzinfo=UTC)
        assert routed.channel_ref == "U_Q"
        urgent = nudge_engine.NudgeCandidate(
            scope_key="y", intent_text="approve?", source="stalled",
            urgency_seconds=0, cooldown=timedelta(hours=1), person_id=pid,
        )
        routed = nudge_engine._route_candidate(urgent, now, max_defer_days=3)
        assert routed is not None and routed.deliver_at == now

    def test_archived_person_returns_none(self) -> None:
        pid = _make_person(preferred="slack")
        with sqlite3.connect(str(people_store.DB_PATH)) as conn:
            conn.execute("UPDATE people SET archived = 1 WHERE id = ?", (pid,))
            conn.commit()
        people_registry.invalidate()
        now = _now()
        cand = nudge_engine.NudgeCandidate(
            scope_key="x", intent_text="hi", source="stalled",
            urgency_seconds=0, cooldown=timedelta(hours=1), person_id=pid,
        )
        assert nudge_engine._route_candidate(cand, now, max_defer_days=3) is None

    def test_no_person_falls_back_to_action_channel(self) -> None:
        now = _now()
        cand = nudge_engine.NudgeCandidate(
            scope_key="x", intent_text="hi", source="commitment",
            urgency_seconds=0, cooldown=timedelta(hours=1),
            fallback_channel="telegram", fallback_channel_ref="123",
        )
        routed = nudge_engine._route_candidate(cand, now, max_defer_days=3)
        assert routed is not None
        assert routed.channel == "telegram"
        assert routed.channel_ref == "123"

    def test_on_leave_with_windows_defers_past_leave_end(self) -> None:
        """On-leave person with availability windows must NOT be deferred
        into the middle of their leave — that creates an infinite
        reschedule loop. The deferred slot must fall after on_leave_until.
        """
        from datetime import date

        from openexecutive.people.models import AvailabilityWindow

        now = datetime(2026, 5, 20, 12, 0, tzinfo=UTC)  # Wed noon UTC
        leave_until = date(2026, 5, 22)  # Friday — leave covers Wed/Thu/Fri
        pid = people_store.upsert_person(
            full_name="On Leave",
            slack_user_id="U_LEAVE",
            preferred_channel="slack",
            on_leave_until=leave_until,
        )
        people_store.set_availability(
            pid,
            [AvailabilityWindow(
                weekdays=[0, 1, 2, 3, 4],  # Mon-Fri
                start_local="09:00",
                end_local="17:00",
                timezone="UTC",
            )],
        )
        people_registry.invalidate()

        cand = nudge_engine.NudgeCandidate(
            scope_key="x", intent_text="hi", source="stalled",
            urgency_seconds=0, cooldown=timedelta(hours=1), person_id=pid,
        )
        # max_defer_days large enough to encompass leave + next window
        routed = nudge_engine._route_candidate(cand, now, max_defer_days=14)
        assert routed is not None
        # Must defer to STRICTLY AFTER leave_until midnight (so first
        # nudge lands on/after Saturday 00:00 UTC).
        assert routed.deliver_at.date() > leave_until

    def test_on_leave_with_long_leave_returns_none(self) -> None:
        """If leave extends past max_defer_days, drop the nudge entirely."""
        from datetime import date

        from openexecutive.people.models import AvailabilityWindow

        now = datetime(2026, 5, 20, 12, 0, tzinfo=UTC)
        leave_until = date(2026, 7, 1)  # 6+ weeks out
        pid = people_store.upsert_person(
            full_name="Sabbatical",
            slack_user_id="U_SAB",
            preferred_channel="slack",
            on_leave_until=leave_until,
        )
        people_store.set_availability(
            pid,
            [AvailabilityWindow(
                weekdays=[0, 1, 2, 3, 4], start_local="09:00",
                end_local="17:00", timezone="UTC",
            )],
        )
        people_registry.invalidate()
        cand = nudge_engine.NudgeCandidate(
            scope_key="x", intent_text="hi", source="stalled",
            urgency_seconds=0, cooldown=timedelta(hours=1), person_id=pid,
        )
        # max_defer_days=3 → leave end is 40+ days out → drop.
        routed = nudge_engine._route_candidate(cand, now, max_defer_days=3)
        assert routed is None


# ---------------------------------------------------------------------------
# Per-scan caps
# ---------------------------------------------------------------------------

class TestApplyCaps:
    def test_global_cap_truncates_least_urgent(self) -> None:
        cands = [
            nudge_engine.NudgeCandidate(
                scope_key=f"x{i}", intent_text="", source="stalled",
                urgency_seconds=float(i), cooldown=timedelta(hours=1),
                person_id=100 + i,
            )
            for i in range(20)
        ]
        kept = nudge_engine._apply_caps(cands, max_total=5, max_per_person=2)
        assert len(kept) == 5
        # Most urgent first (urgency_seconds=0..4)
        assert [c.urgency_seconds for c in kept] == [0.0, 1.0, 2.0, 3.0, 4.0]

    def test_per_person_cap_honored(self) -> None:
        cands = [
            nudge_engine.NudgeCandidate(
                scope_key=f"x{i}", intent_text="", source="stalled",
                urgency_seconds=float(i), cooldown=timedelta(hours=1),
                person_id=42,  # all candidates target same person
            )
            for i in range(5)
        ]
        kept = nudge_engine._apply_caps(cands, max_total=10, max_per_person=2)
        # 5 candidates for one person, per-person cap 2 → only 2 emitted.
        assert len(kept) == 2

    def test_candidates_without_person_id_unaffected_by_per_person_cap(self) -> None:
        cands = [
            nudge_engine.NudgeCandidate(
                scope_key=f"x{i}", intent_text="", source="commitment",
                urgency_seconds=float(i), cooldown=timedelta(hours=1),
                person_id=None,
                fallback_channel="email", fallback_channel_ref=f"a{i}@x",
            )
            for i in range(5)
        ]
        kept = nudge_engine._apply_caps(cands, max_total=10, max_per_person=2)
        assert len(kept) == 5  # global cap allows all, per-person doesn't apply


# ---------------------------------------------------------------------------
# Full scan integration
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_run_nudge_scan_emits_one_proactive_nudge_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_settings(monkeypatch)
    pid = _make_person(slack_user_id="U_ALICE", preferred="slack")
    now = _now()
    _insert_workflow_run(
        run_id="run_main",
        awaiting_person_id=pid,
        awaiting_until=now + timedelta(hours=12),
        updated_at=now - timedelta(days=2),
    )
    emitted = await nudge_engine.run_nudge_scan(now=now)
    assert emitted == 1
    rows = episodic.list_scheduled_actions(status="pending")
    nudge_rows = [r for r in rows if r.kind == "proactive_nudge"]
    assert len(nudge_rows) == 1
    assert nudge_rows[0].channel == "slack_dm"
    assert nudge_rows[0].channel_ref == "U_ALICE"
    assert nudge_rows[0].scope_key == "nudge:stalled:run_main"
    assert nudge_rows[0].department == ""  # bypasses authority gate


@pytest.mark.asyncio
async def test_run_nudge_scan_dedupes_on_second_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_settings(monkeypatch)
    pid = _make_person(slack_user_id="U_ALICE", preferred="slack")
    now = _now()
    _insert_workflow_run(
        run_id="run_dup",
        awaiting_person_id=pid,
        awaiting_until=now + timedelta(hours=12),
        updated_at=now - timedelta(days=2),
    )
    first = await nudge_engine.run_nudge_scan(now=now)
    second = await nudge_engine.run_nudge_scan(now=now + timedelta(minutes=15))
    assert first == 1
    assert second == 0


# ---------------------------------------------------------------------------
# Heartbeat bootstrap / chain
# ---------------------------------------------------------------------------

class TestHeartbeat:
    def test_bootstrap_inserts_one_pending_row(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_settings(monkeypatch)
        action_id = nudge_engine.bootstrap_nudge_scan()
        assert action_id is not None
        rows = episodic.list_scheduled_actions(status="pending")
        assert len([r for r in rows if r.kind == "nudge_scan"]) == 1

    def test_bootstrap_is_idempotent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_settings(monkeypatch)
        first = nudge_engine.bootstrap_nudge_scan()
        second = nudge_engine.bootstrap_nudge_scan()
        assert first is not None
        assert second is None
        rows = episodic.list_scheduled_actions(status="pending")
        assert len([r for r in rows if r.kind == "nudge_scan"]) == 1

    def test_enqueue_next_chains_forward(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_settings(monkeypatch, nudge_scan_interval_minutes=5)
        now = _now()
        action_id = nudge_engine.enqueue_next_scan(after=now)
        assert action_id is not None
        row = episodic.get_scheduled_action(action_id)
        assert row is not None
        run_at = datetime.fromisoformat(row.run_at)
        if run_at.tzinfo is None:
            run_at = run_at.replace(tzinfo=UTC)
        # Should be ~5 minutes in the future
        delta = run_at - now
        assert timedelta(minutes=4, seconds=30) <= delta <= timedelta(minutes=5, seconds=30)


# ---------------------------------------------------------------------------
# Per-scope cap (alert lifecycle): stop re-chasing the same item forever
# ---------------------------------------------------------------------------

class TestPerScopeCap:
    def test_count_nudges_for_scope_counts_done_only(self) -> None:
        now = _now()
        ids = [
            episodic.insert_scheduled_action(
                run_at=now.isoformat(), channel="slack_dm", channel_ref="U_X",
                intent_text="nudge", kind="proactive_nudge",
                scope_key="nudge:stalled:run_cap", status="pending",
            )
            for _ in range(4)
        ]
        with sqlite3.connect(str(episodic.DB_PATH)) as conn:
            for aid, status in zip(ids, ("done", "done", "cancelled", "pending"), strict=True):
                conn.execute("UPDATE scheduled_actions SET status = ? WHERE id = ?", (status, aid))
            # A non-nudge row sharing the scope_key (calendar / onboarding
            # namespaces also use scope_key) must not count.
            conn.execute(
                "UPDATE scheduled_actions SET kind = 'ad_hoc' WHERE id = ?", (ids[0],)
            )
            conn.commit()
        assert episodic.count_nudges_for_scope("nudge:stalled:run_cap") == 1
        assert episodic.count_nudges_for_scope("nudge:stalled:other") == 0

    @pytest.mark.asyncio
    async def test_scan_skips_scope_at_cap(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _patch_settings(monkeypatch, nudge_max_per_scope=2)
        pid = _make_person(slack_user_id="U_ALICE", preferred="slack")
        now = _now()
        _insert_workflow_run(
            run_id="run_capped",
            awaiting_person_id=pid,
            awaiting_until=now + timedelta(hours=12),
            updated_at=now - timedelta(days=2),
        )
        # Two nudges already delivered for this scope, both outside the cooldown.
        for days_ago in (5, 3):
            episodic.insert_scheduled_action(
                run_at=(now - timedelta(days=days_ago)).isoformat(), channel="slack_dm",
                channel_ref="U_ALICE", intent_text="nudge", kind="proactive_nudge",
                scope_key="nudge:stalled:run_capped", status="done",
            )
        with sqlite3.connect(str(episodic.DB_PATH)) as conn:
            conn.execute(
                "UPDATE scheduled_actions SET created_at = ? WHERE status = 'done'",
                ((now - timedelta(days=3)).isoformat(),),
            )
            conn.commit()
        assert await nudge_engine.run_nudge_scan(now=now) == 0

        # Cap disabled → the chase resumes.
        _patch_settings(monkeypatch, nudge_max_per_scope=0)
        assert await nudge_engine.run_nudge_scan(now=now) == 1
