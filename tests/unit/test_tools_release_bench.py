"""The release benchmark on the owner's home PC (REQ-QUAL-PERF-8): it runs
``tools.benchmark all``, compares the budget figures with the stored
baseline, warns past 20 % and never blocks the release."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools import release_bench
from tools.release_bench import compare, figures, main

REPORT = {
    "machine": {"system": "Windows", "cpus": 32},
    "storage": {
        "tickers": 50,
        "seed_seconds": 3.0,
        "duckdb_bytes_per_ticker_year": 9000,
        "parquet_bytes_per_ticker_year": 4000,
    },
    "tick": [
        {"strategies": 1, "portfolios": 1, "tick_seconds": 0.6, "tick_seconds_min": 0.5},
        {"strategies": 5, "portfolios": 20, "tick_seconds": 1.4, "tick_seconds_min": 1.3},
    ],
    "lab": [{"preset": "quick", "workers": 1, "seconds": 20.0}],
    "api": {
        "clients": 4,
        "seconds": 15.0,
        "api_rss_mb_start": 250.0,
        "api_rss_mb_with_lab": 300.0,
        "idle": {"p95_ms": 35.0, "p99_ms": 60.0, "p95_ms_by_path": {"/api/x": 9.0}},
        "lab_in_api": {"p95_ms": 50.0, "p99_ms": 90.0},
    },
}


def test_only_the_budget_figures_are_judged():
    assert figures(REPORT) == {
        "storage.duckdb_bytes_per_ticker_year": 9000.0,
        "storage.parquet_bytes_per_ticker_year": 4000.0,
        "tick.s1_p1.tick_seconds_min": 0.5,
        "tick.s5_p20.tick_seconds_min": 1.3,
        "lab.quick.seconds": 20.0,
        "api.api_rss_mb_start": 250.0,
        "api.api_rss_mb_with_lab": 300.0,
        "api.idle.p95_ms": 35.0,
        "api.idle.p99_ms": 60.0,
        "api.lab_in_api.p95_ms": 50.0,
        "api.lab_in_api.p99_ms": 90.0,
    }


def _baseline(**over: float) -> dict:
    return {"calibration": 0.1, "figures": figures(REPORT) | over}


def test_more_than_20_percent_slower_warns():
    now = figures(REPORT) | {"lab.quick.seconds": 24.6, "api.idle.p95_ms": 41.0}
    found = {f.name: f for f in compare(now, 0.1, _baseline())}
    assert found["lab.quick.seconds"].level == "warn"
    assert "1.23x" in found["lab.quick.seconds"].message
    # 17 % is inside the allowance.
    assert found["api.idle.p95_ms"].level == "ok"
    assert found["tick.s1_p1.tick_seconds_min"].level == "ok"


def test_a_slower_machine_moment_is_divided_out():
    """Times are compared in units of the calibration work, memory as it is."""
    now = figures(REPORT) | {"lab.quick.seconds": 30.0, "api.api_rss_mb_with_lab": 330.0}
    found = {f.name: f for f in compare(now, 0.15, _baseline())}
    assert found["lab.quick.seconds"].level == "ok"
    assert found["api.api_rss_mb_with_lab"].level == "ok"
    found = {
        f.name: f for f in compare(now | {"api.api_rss_mb_with_lab": 400.0}, 0.15, _baseline())
    }
    assert found["api.api_rss_mb_with_lab"].level == "warn"


def test_a_tiny_slowdown_is_noise():
    now = figures(REPORT) | {"tick.s1_p1.tick_seconds_min": 0.002}
    base = _baseline(**{"tick.s1_p1.tick_seconds_min": 0.001})
    found = {f.name: f for f in compare(now, 0.1, base)}
    assert found["tick.s1_p1.tick_seconds_min"].level == "ok"


def test_a_figure_with_no_baseline_is_new():
    found = compare({"lab.promotion.seconds": 80.0}, 0.1, {"calibration": 0.1, "figures": {}})
    assert [f.level for f in found] == ["new"]


@pytest.fixture
def report_file(tmp_path: Path) -> Path:
    path = tmp_path / "benchmark.json"
    path.write_text(json.dumps(REPORT), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def _steady(monkeypatch):
    monkeypatch.setattr(release_bench, "calibrate", lambda: 0.1)


def test_a_regression_warns_and_never_blocks(tmp_path, report_file, capsys):
    baseline = tmp_path / "baseline.json"
    args = ["--input", str(report_file), "--baseline", str(baseline), "--machine", "local-x"]
    assert main([*args, "--update"]) == 0
    stored = json.loads(baseline.read_text(encoding="utf-8"))["machines"]["local-x"]
    assert stored["figures"]["lab.quick.seconds"] == 20.0
    slower = json.loads(report_file.read_text(encoding="utf-8"))
    slower["lab"][0]["seconds"] = 40.0
    report_file.write_text(json.dumps(slower), encoding="utf-8")
    out_md = tmp_path / "release-bench.md"
    capsys.readouterr()
    assert main([*args, "--report", str(out_md)]) == 0
    printed = capsys.readouterr().out
    assert "WARN  lab.quick.seconds" in printed
    assert "1 figure slower by more than 20 %" in printed
    text = out_md.read_text(encoding="utf-8")
    assert "lab.quick.seconds" in text and "warn" in text


def test_no_baseline_passes_with_a_notice(tmp_path, report_file, capsys):
    baseline = tmp_path / "none.json"
    args = ["--input", str(report_file), "--baseline", str(baseline), "--machine", "local-x"]
    assert main(args) == 0
    assert "no release baseline for local-x" in capsys.readouterr().out


def test_without_input_it_runs_the_whole_benchmark(tmp_path, monkeypatch):
    calls = []

    def fake_run(out: Path) -> None:
        calls.append(out)
        out.write_text(json.dumps(REPORT), encoding="utf-8")

    monkeypatch.setattr(release_bench, "run_benchmark", fake_run)
    baseline = tmp_path / "baseline.json"
    assert main(["--baseline", str(baseline), "--machine", "local-x", "--update"]) == 0
    assert len(calls) == 1


def test_the_command_is_tools_benchmark_all():
    assert release_bench.COMMAND[-3:] == ["tools.benchmark", "all", "--out"]
