"""The capacity tools (roadmap 14.10): the light API load and the benchmark."""

from __future__ import annotations

import json
import os
import urllib.error
from dataclasses import replace
from pathlib import Path

import pytest

from tools import api_load, benchmark, load_target


def test_percentile_interpolates():
    assert api_load.percentile([], 0.5) == 0.0
    assert api_load.percentile([10.0], 0.99) == 10.0
    assert api_load.percentile([1.0, 2.0, 3.0, 4.0], 0.5) == pytest.approx(2.5)
    assert api_load.percentile([4.0, 1.0, 3.0, 2.0], 1.0) == 4.0


def test_summarize_counts_errors_as_requests():
    result = api_load.summarize([10.0, 20.0, 30.0], errors=1, seconds=2.0)
    assert result.requests == 4
    assert result.errors == 1
    assert result.requests_per_second == 2.0
    assert result.p50_ms == 20.0
    assert result.max_ms == 30.0


def test_run_load_cycles_paths_across_clients():
    seen: list[str] = []

    def fetch(path: str) -> None:
        seen.append(path)
        if path == "/boom":
            raise urllib.error.URLError("down")

    result = api_load.run_load(
        "http://unused",
        clients=2,
        seconds=0.05,
        think_seconds=0.0,
        paths=["/a", "/boom"],
        fetch=fetch,
    )
    assert {"/a", "/boom"} <= set(seen)
    assert result.errors == seen.count("/boom")
    assert result.requests == len(seen)


def test_api_load_main_prints_a_summary(monkeypatch, capsys):
    def fake_run_load(*args, **kwargs):
        return api_load.summarize([5.0], errors=0, seconds=1.0)

    monkeypatch.setattr(api_load, "run_load", fake_run_load)
    assert api_load.main(["--seconds", "0.1"]) == 0
    assert "p95" in capsys.readouterr().out
    assert api_load.main(["--json"]) == 0
    assert '"p50_ms": 5.0' in capsys.readouterr().out


def test_seed_lake_and_sizes(tmp_path):
    path = tmp_path / "lake.duckdb"
    benchmark.seed_lake(path, benchmark.tickers(3), 20)
    assert benchmark.lake_bytes(path) > 0
    assert benchmark.dir_bytes(tmp_path) >= benchmark.lake_bytes(path)
    assert benchmark.dir_bytes(tmp_path / "missing") == 0


def test_storage_section_reports_bytes_per_ticker_year(tmp_path):
    out = benchmark.bench_storage(n_tickers=4, years=1, keep=tmp_path)
    assert out["rows"] == 4 * benchmark.TRADING_DAYS
    assert out["duckdb_bytes_per_ticker_year"] > 0
    assert out["parquet_bytes_per_ticker_year"] > 0


def test_tick_section_times_a_small_book():
    out = benchmark.bench_tick_once(2, 2, n_tickers=5, ticks=1)
    assert out["strategies"] == 2
    assert out["portfolios"] == 2
    assert out["tick_seconds"] > 0


def test_rss_of_this_process_is_known():
    rss = benchmark.rss_bytes(os.getpid())
    assert rss is None or rss > 1024 * 1024


def test_the_parser_names_every_section():
    args = benchmark.build_parser().parse_args(["tick", "--strategies", "1,2"])
    assert args.section == "tick"
    assert benchmark._ints(args.strategies) == [1, 2]
    assert benchmark._mb(None) is None
    assert benchmark._mb(3 * benchmark.MB) == 3.0


# ---- throughput sections (REQ-DATA-STORE-16, REQ-PORT-RULE-23, REQ-EXEC-TKT-17,
# REQ-STRAT-LIM-10) -------------------------------------------------------------------


def test_the_risk_benchmark_switches_every_registered_rule_on():
    """REQ-PORT-RULE-23: "every optional rule on". A new rule must be added
    to ALL_RULES_POLICY, or this fails."""
    assert benchmark.rules_left_off(benchmark.all_rules_policy()) == []


def test_the_risk_section_runs_every_rule_without_a_failure():
    out = benchmark.bench_risk(10, repeats=1)
    assert out["positions"] == 10
    assert out["rules_failed"] == []
    assert out["rules_run"] >= 30
    assert out["slowest_rule"] is not None
    assert out["seconds"] > 0


def test_the_ingest_section_stores_one_bar_per_ticker_and_day(tmp_path):
    out = benchmark.bench_ingest(4, history_days=30, runs=2, keep=tmp_path)
    assert out["bars_stored"] == 8
    assert out["tickers_failed"] == 0
    assert out["seconds"] > 0
    assert out["seconds_per_1000_tickers"] == pytest.approx(out["seconds"] / 4 * 1000, rel=0.01)


def test_the_tickets_section_approves_every_batch(tmp_path):
    out = benchmark.bench_tickets(5, batches=3, backlog=10, keep=tmp_path)
    assert out["batch"] == 5
    assert 0 < out["seconds"] <= out["p95_seconds"] <= out["max_seconds"]


def test_the_registry_section_reads_the_right_rows(tmp_path):
    out = benchmark.bench_registry(30, 4, samples=5, keep=tmp_path)
    assert set(out["reads"]) == {
        "list_all",
        "list_active",
        "status_history",
        "versions",
        "version",
        "version_history",
        "candidates",
    }
    assert out["seconds"] == max(out["reads"].values())


def test_the_parser_knows_the_throughput_sections():
    for section in ("ingest", "risk", "tickets", "registry"):
        assert benchmark.build_parser().parse_args([section]).section == section


# ---- the load target (REQ-OPS-PERF-11) and memory (REQ-QUAL-PERF-9) -----------------------


def test_a_paced_load_keeps_its_rate_and_each_client_its_session():
    seen: dict[int, int] = {}

    def fetch_for(k: int):
        def fetch(path: str) -> None:
            seen[k] = seen.get(k, 0) + 1

        return fetch

    result = api_load.run_load(
        "", clients=4, seconds=0.5, paths=["/a"], fetch_for=fetch_for, pace_seconds=0.1
    )
    assert set(seen) == {0, 1, 2, 3}
    assert 12 <= result.requests <= 24  # 4 clients, every 0.1 s, for 0.5 s


def _load(**patch) -> api_load.LoadResult:
    base = api_load.LoadResult(600, 0, 15.0, 40.0, 10.0, 60.0, 90.0, 120.0)
    return replace(base, **patch)


def _load_report(**patch) -> load_target.LoadReport:
    base = load_target.LoadReport(
        target=load_target.TARGET,
        sign_in_p50_ms=400.0,
        sign_in_p95_ms=900.0,
        today=_load(),
        today_during_tick=_load(),
        tick_seconds=1.2,
        tick_status="succeeded",
    )
    return replace(base, **patch)


def test_the_written_load_target():
    t = load_target.TARGET
    assert (t.people, t.requests_per_second) == (20, 40.0)
    assert (t.today_p95_ms, t.today_p99_ms) == (150.0, 500.0)  # REQ-QUAL-PERF-1
    assert t.tick_seconds == 5.0  # REQ-OPS-PERF-2
    assert load_target.missed(_load_report()) == []


@pytest.mark.parametrize(
    ("patch", "words"),
    [
        ({"sign_in_p95_ms": 2500.0}, "sign-in"),
        ({"today": _load(p95_ms=200.0)}, "Today (p95)"),
        ({"today_during_tick": _load(p99_ms=900.0)}, "Today during a tick (p99)"),
        ({"today": _load(errors=3)}, "3 of 600 requests failed"),
        ({"today": _load(requests_per_second=20.0)}, "under the 40 target"),
        ({"tick_seconds": 6.0}, "the tick took 6 s"),
        ({"tick_status": "failed"}, "the tick ended failed"),
    ],
)
def test_each_budget_is_named_when_missed(patch, words):
    [miss] = load_target.missed(_load_report(**patch))
    assert words in miss


def test_a_missed_budget_warns_and_fails_only_when_strict(monkeypatch, capsys):
    slow = _load_report(tick_seconds=9.0)
    monkeypatch.setattr(load_target, "bench_load", lambda target, seconds: slow)
    assert load_target.main([]) == 0
    assert "WARN  the tick took 9 s" in capsys.readouterr().out
    assert load_target.main(["--strict"]) == 1


def test_today_paths_are_real_routes():
    spec = json.loads(Path("web/openapi.json").read_text(encoding="utf-8"))
    for path in load_target.TODAY_PATHS:
        assert "get" in spec["paths"].get(path.split("?")[0], {}), path
