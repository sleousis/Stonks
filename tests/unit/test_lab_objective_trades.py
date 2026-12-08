"""A backtest objective counts the trades behind each trial's score, so the
console can say why every trial scored 0 (docs/design/live-progress.md,
section 5)."""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta
from types import SimpleNamespace

import stonks.lab.objectives as objectives
from stonks.backtest.report import compute_report


def _report(n_trades: int):
    start = date(2024, 1, 1)
    curve = [100.0, 101.0, 100.5, 102.0]
    report = compute_report("s", [start + timedelta(days=i) for i in range(4)], curve)
    return dataclasses.replace(report, trades=tuple(object() for _ in range(n_trades)))


def _evaluate(monkeypatch, n_trades: int):
    monkeypatch.setattr(objectives, "_backtest", lambda *a, **k: _report(n_trades))
    strategy = SimpleNamespace(params={"a": 1})
    dataset = SimpleNamespace(train_window=(date(2024, 1, 1), date(2024, 1, 4)))
    return objectives.SharpeObjective().evaluate(strategy, dataset)  # type: ignore[arg-type]


def test_evaluate_counts_the_round_trips(monkeypatch):
    assert _evaluate(monkeypatch, 5).n_trades == 5


def test_a_trial_without_trades_counts_zero(monkeypatch):
    assert _evaluate(monkeypatch, 0).n_trades == 0
