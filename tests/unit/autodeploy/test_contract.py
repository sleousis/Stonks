"""The deployer and app contract round-trips (REQ-OPS-CD-25, CD-42, CD-58)."""

from __future__ import annotations

from datetime import UTC, datetime

from stonks.autodeploy import contract as c

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


def test_readiness_carries_a_drain_status() -> None:
    """REQ-OPS-CD-9: readiness names blockers, migrations and the drain."""
    drain = c.DrainStatus(
        id="d1",
        state="draining",
        origin="deploy",
        reason="deploy abc",
        started_at=NOW,
        deadline_at=NOW,
        expires_at=NOW,
        items=[c.DrainItem(participant="jobs", kind="lab_run", label="lab", state="busy")],
    )
    ready = c.Readiness(
        sha="abc",
        blockers=[c.Blocker(kind="tick", label="tick running", hard=True)],
        migrations=c.Migrations(state=["001_init"], lake=["001_init"]),
        drain=drain,
    )
    back = c.Readiness.model_validate_json(ready.model_dump_json())
    assert back == ready
    assert back.drain is not None and [i.kind for i in back.drain.busy()] == ["lab_run"]
    assert back.migrations.all() == {"state:1", "lake:1"}
    assert c.Migrations.model_validate({"state": [1, 68]}).all() == {"state:1", "state:68"}


def test_history_record_round_trips_and_ignores_unknown_fields() -> None:
    """REQ-OPS-CD-25: one record per attempt; newer fields do not break older readers."""
    record = c.HistoryRecord(id="dep-1", sha="abc", started_at=NOW, ended_at=NOW, result="deployed")
    raw = record.model_dump(mode="json") | {"added_later": 1}
    assert c.HistoryRecord.model_validate(raw) == record


def test_resume_report_lists_what_did_not_resume() -> None:
    """REQ-OPS-CD-58."""
    report = c.ResumeReport(
        drain_id="d1",
        complete=True,
        items=[
            c.ResumeItem(kind="ingest", label="ingest", paused_as="parked", outcome="resumed"),
            c.ResumeItem(
                kind="x", label="old kind", paused_as="held", outcome="not_resumed", reason="gone"
            ),
        ],
    )
    assert [i.label for i in report.not_resumed()] == ["old kind"]


def test_restart_exit_code_is_75() -> None:
    """REQ-OPS-CD-54: the launcher and the app agree on the restart code."""
    assert c.RESTART_EXIT_CODE == 75
