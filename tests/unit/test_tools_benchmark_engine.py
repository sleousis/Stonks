"""The engine section of ``tools/benchmark.py`` (REQ-ADV-ENGINE-13): every
book's decision step for one bar close, timed over many closes. The full
500 tickers are timed on the home PC, here the section runs small."""

from __future__ import annotations

from tools import benchmark


def test_the_engine_section_times_every_books_step_per_bar_close(tmp_path):
    out = benchmark.bench_engine(12, books=2, closes=5, keep=tmp_path)
    assert out["tickers"] == 12 and out["books"] == 2 and out["closes"] == 5
    assert out["decisions"] == 10  # one per book per close
    assert out["orders"] > 0  # the books trade, so the pipeline runs
    assert out["p95_seconds"] >= out["p50_seconds"] > 0
    assert out["max_seconds"] >= out["p95_seconds"]
    assert out["budget_seconds"] == 5.0
    assert out["over_budget"] == []


def test_the_engine_section_warns_over_budget_and_never_fails(monkeypatch, capsys):
    monkeypatch.setattr("stonks.logging.configure_logging", lambda **_: None)
    monkeypatch.setattr(benchmark, "ENGINE_DECISION_BUDGET", 0.0)
    assert benchmark.main(["engine", "--count", "6", "--closes", "3"]) == 0
    assert "warning: the decision step p95" in capsys.readouterr().err


def test_the_budget_is_the_engine_setting():
    from stonks.engine.settings import EngineSettings

    assert EngineSettings().decision_budget_seconds == benchmark.ENGINE_DECISION_BUDGET
