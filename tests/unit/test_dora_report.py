"""The monthly DORA report from the deploy history (REQ-OPS-CI-13)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from stonks.app.deploys import dora_by_month
from stonks.autodeploy.contract import HISTORY_FILE, HistoryRecord
from tools import dora_report

T0 = datetime(2026, 10, 1, 9, 0, tzinfo=UTC)


def _rec(i: int, result: str, at: datetime, **extra) -> HistoryRecord:
    return HistoryRecord.model_validate(
        {
            "id": f"d{i}",
            "sha": f"sha{i}",
            "title": f"Change {i}",
            "started_at": (at - timedelta(minutes=3)).isoformat(),
            "ended_at": at.isoformat(),
            "result": result,
            **extra,
        }
    )


def _history() -> list[HistoryRecord]:
    oct_ = T0
    nov = T0 + timedelta(days=31)
    return [
        # October: two good releases, lead times 30 min and 90 min.
        _rec(1, "deployed", oct_, merged_at=(oct_ - timedelta(minutes=30)).isoformat()),
        _rec(
            2,
            "deployed",
            oct_ + timedelta(days=2),
            merged_at=(oct_ + timedelta(days=2, minutes=-90)).isoformat(),
        ),
        # A release the gate rolled back, restored by the next deploy 2 h later.
        _rec(3, "rolled_back", oct_ + timedelta(days=5)),
        _rec(4, "deployed", oct_ + timedelta(days=5, hours=2)),
        # Never reached the app: not a release.
        _rec(5, "superseded", oct_ + timedelta(days=6)),
        _rec(6, "no_runtime_change", oct_ + timedelta(days=6)),
        _rec(7, "deployed", oct_ + timedelta(days=7), kind="restart"),
        # November: one release rolled back by hand 1 h later.
        _rec(8, "deployed", nov),
        _rec(9, "rolled_back", nov + timedelta(hours=1), kind="rollback", from_sha="sha8"),
        # One release hot-fixed 4 h later by a "Fix ..." deploy.
        _rec(10, "deployed", nov + timedelta(days=3)),
        _rec(11, "deployed", nov + timedelta(days=3, hours=4), title="Fix the broken page"),
        # A fix a week later is an ordinary release, not a hot fix.
        _rec(12, "deployed", nov + timedelta(days=10), title="Fix an old typo"),
    ]


def test_each_month_has_the_four_figures():
    months = dora_by_month(_history())
    assert [m.month for m in months] == ["2026-10", "2026-11"]
    october, november = months
    assert october.releases == 4
    assert october.lead_time_median_s == pytest.approx(60 * 60)
    assert october.failed_releases == 1
    assert october.change_failure_rate == pytest.approx(1 / 4)
    assert october.time_to_restore_median_s == pytest.approx(2 * 3600)
    assert november.releases == 4
    assert november.lead_time_median_s is None
    assert november.failed_releases == 2
    assert november.change_failure_rate == pytest.approx(2 / 4)
    # medians of 1 h (rollback) and 4 h (hot fix)
    assert november.time_to_restore_median_s == pytest.approx(2.5 * 3600)


def test_a_quiet_month_in_between_shows_as_zero():
    records = [_rec(1, "deployed", T0), _rec(2, "deployed", T0 + timedelta(days=62))]
    months = dora_by_month(records)
    assert [m.month for m in months] == ["2026-10", "2026-11", "2026-12"]
    assert months[1].releases == 0 and months[1].change_failure_rate is None


def test_months_keeps_the_newest():
    assert [m.month for m in dora_by_month(_history(), months=1)] == ["2026-11"]


def test_no_history_is_an_empty_report():
    assert dora_by_month([]) == []


def _home(tmp_path):
    lines = [r.model_dump_json() for r in _history()]
    (tmp_path / HISTORY_FILE).write_text("\n".join(lines) + "\n{torn", encoding="utf-8")
    return tmp_path


def test_the_tool_prints_a_table(tmp_path, capsys):
    assert dora_report.main(["--home", str(_home(tmp_path))]) == 0
    out = capsys.readouterr().out
    assert (
        "| Month | Releases | Lead time (median) | Failed | Change failure rate | Time to restore (median) |"
        in out
    )
    assert "| 2026-10 | 4 | 1.0 h | 1 | 25% | 2.0 h |" in out
    assert "| 2026-11 | 4 | - | 2 | 50% | 2.5 h |" in out


def test_the_tool_prints_json(tmp_path, capsys):
    assert dora_report.main(["--home", str(_home(tmp_path)), "--json", "--months", "1"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [m["month"] for m in data] == ["2026-11"]
    assert data[0]["failed_releases"] == 2


def test_the_tool_says_when_there_is_no_history(tmp_path, capsys):
    assert dora_report.main(["--home", str(tmp_path)]) == 0
    assert "No deploys" in capsys.readouterr().out
