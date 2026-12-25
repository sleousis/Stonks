"""An alarm when the unexplained part of the gap between a real result and
its replay grows past a limit over 20 sessions (REQ-LEAD-GAP-11, P22, P38).
An alarm only: trading goes on."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest

from stonks.insights.return_gap import PARTS, SessionSplit
from stonks.production.live.return_gap_alert import alert_return_gap, unexplained_alarm
from stonks.production.live.settings import LiveSettings, ReturnGapAlertSettings

START = date(2026, 3, 2)


def _splits(unexplained: list[float], value: float = 100_000.0) -> list[SessionSplit]:
    out = []
    for i, rest in enumerate(unexplained):
        parts = dict.fromkeys(PARTS, 0.0)
        parts["unexplained"] = rest
        out.append(SessionSplit(day=START + timedelta(days=i), value=value, gap=rest, parts=parts))
    return out


def test_settings_default_to_half_a_percent_over_20_sessions() -> None:
    got = LiveSettings().return_gap_alert
    assert got.enabled
    assert got.sessions == 20
    assert got.limit_pct == pytest.approx(0.5)


def test_no_alarm_under_the_limit_or_before_20_sessions() -> None:
    settings = ReturnGapAlertSettings()
    assert unexplained_alarm(_splits([-20.0] * 25), settings) is None  # 0.5% is 500
    assert unexplained_alarm(_splits([-100.0] * 19), settings) is None


def test_an_alarm_names_the_window_and_the_dates_that_carry_most_of_it() -> None:
    rests = [-5.0] * 30
    rests[22], rests[25], rests[27] = -300.0, -200.0, -150.0
    alarm = unexplained_alarm(_splits(rests), ReturnGapAlertSettings())
    assert alarm is not None
    assert alarm.share_pct < -0.5
    assert alarm.top_days[:3] == (
        START + timedelta(days=22),
        START + timedelta(days=25),
        START + timedelta(days=27),
    )
    # The first window of the run that broke the limit keys the alert, and
    # the newest window is the one reported.
    assert alarm.run_start == START + timedelta(days=6)
    assert alarm.window_start == START + timedelta(days=10)
    assert alarm.window_end == START + timedelta(days=29)


def test_a_positive_rest_counts_too() -> None:
    alarm = unexplained_alarm(_splits([30.0] * 20), ReturnGapAlertSettings())
    assert alarm is not None
    assert alarm.share_pct == pytest.approx(0.6)


def test_the_owner_alone_gets_one_alert_without_amounts() -> None:
    sent: list[Any] = []

    class _State:
        def sql(self, *_a: Any, **_k: Any) -> list[dict[str, Any]]:
            return [{"name": "Family book"}]

    splits = _splits([-30.0] * 20)
    got = alert_return_gap(_State(), "pf_1", splits, ReturnGapAlertSettings(), sent.append)  # type: ignore[arg-type]
    assert got is not None
    assert len(sent) == 1
    event = sent[0]
    assert event.audience.kind == "owner"
    assert event.portfolio_id == "pf_1"
    assert "Trading goes on" in event.body
    assert "0.6%" in event.body
    assert "600" not in event.body
    # The same run of windows always has the same key, so it is sent once.
    again: list[Any] = []
    alert_return_gap(_State(), "pf_1", splits, ReturnGapAlertSettings(), again.append)  # type: ignore[arg-type]
    assert again[0].dedupe_key == event.dedupe_key


def test_switched_off_sends_nothing() -> None:
    sent: list[Any] = []
    off = ReturnGapAlertSettings(enabled=False)
    assert alert_return_gap(None, "pf_1", _splits([-30.0] * 20), off, sent.append) is None  # type: ignore[arg-type]
    assert sent == []


def test_an_old_breach_is_not_told_again_once_its_message_is_pruned() -> None:
    sent: list[Any] = []

    class _State:
        def sql(self, *_a: Any, **_k: Any) -> list[dict[str, Any]]:
            return [{"name": "Family book"}]

    breach = [-30.0] * 20
    for quiet, told in ((80, True), (200, False)):
        sent.clear()
        splits = _splits(breach + [0.0] * quiet)
        got = alert_return_gap(_State(), "pf_1", splits, ReturnGapAlertSettings(), sent.append)  # type: ignore[arg-type]
        assert (got is not None) is told
        assert bool(sent) is told
