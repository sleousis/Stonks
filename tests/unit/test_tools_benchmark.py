"""The capacity tools (roadmap 14.10): the light API load and the benchmark."""

from __future__ import annotations

import contextlib
import os
import time
import urllib.error

import pytest

from tools import api_load, bench_api, benchmark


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


def test_clients_do_not_click_in_step():
    """20 clients that start together and pause alike would queue behind
    each other, which measures the burst and not the server."""
    starts: list[float] = []

    def fetch(_path: str) -> None:
        starts.append(time.perf_counter())

    result = api_load.run_load(
        "http://unused", clients=8, seconds=0.3, think_seconds=0.2, paths=["/a"], fetch=fetch
    )
    assert max(starts[:8]) - min(starts[:8]) > 0.05
    assert set(result.p95_ms_by_path) == {"/a"}


def test_each_client_reads_as_its_own_person():
    """REQ-QUAL-PERF-1: 20 clients are 20 signed-in people, not one."""
    used: set[str] = set()

    def make_fetch(_base, headers, _timeout):
        return lambda _path: used.add(headers["Cookie"])

    people = [{"Cookie": f"stonks_session=s{i}"} for i in range(3)]
    result = api_load.run_load(
        "http://unused",
        clients=3,
        seconds=0.2,
        think_seconds=0.01,
        people=people,
        make_fetch=make_fetch,
    )
    assert used == {p["Cookie"] for p in people}
    assert result.errors == 0


def test_timed_leaves_the_warm_up_out():
    answers = iter([9.0, 1.0, 2.0, 3.0])
    out = bench_api.timed(3, lambda: next(answers))
    assert out["p50_seconds"] == 2.0
    assert out["max_seconds"] == 3.0
    assert 2.0 < out["p95_seconds"] <= 3.0


def test_failed_reads_stop_the_benchmark(monkeypatch):
    @contextlib.contextmanager
    def no_server(env=None):
        yield type("S", (), {"base_url": "http://unused"})()

    monkeypatch.setattr(bench_api, "seeded_server", no_server)
    monkeypatch.setattr(bench_api, "add_trader", lambda *_: ("u", "p"))
    monkeypatch.setattr(bench_api, "sign_in", lambda *_: {})
    monkeypatch.setattr(
        bench_api, "run_load", lambda *a, **k: api_load.summarize([5.0], errors=1, seconds=1.0)
    )
    with pytest.raises(RuntimeError, match="1 of 2 reads failed"):
        bench_api.bench_reads(2, 0.1)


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


def test_the_preview_section_times_a_paper_and_a_broker_book(tmp_path):
    out = benchmark.bench_preview(3, samples=2, broker_delay=0.01, keep=tmp_path)
    assert 0 < out["paper_seconds"] <= out["paper_p95_seconds"]
    # the broker's portfolio, account, quotes and what-if are all waited for
    assert out["live_seconds"] > 0.04
    assert out["live_p95_seconds"] < 5.0  # REQ-EXEC-MAN-19


def test_the_parser_knows_the_throughput_sections():
    sections = (
        "ingest",
        "bars",
        "risk",
        "tickets",
        "registry",
        "imports",
        "preview",
        "tick-full",
        "reads",
        "actions",
    )
    for section in sections:
        assert benchmark.build_parser().parse_args([section]).section == section


def test_the_imports_section_previews_commits_and_undoes_one_statement(tmp_path):
    """REQ-BOOKS-IMP-17. The full 20,000 rows are timed by hand, here the
    section runs small and checks that it counts what it says."""
    out = benchmark.bench_imports(60, keep=tmp_path)
    assert out["new"] == out["rows_added"] == out["duplicates_again"] == 60
    assert out["over_budget"] == []
    assert out["preview_seconds"] > 0 and out["commit_seconds"] > 0


def test_the_imports_section_warns_over_budget_and_never_fails(monkeypatch, capsys):
    # main sets the process-wide logging, which would leak into later tests.
    monkeypatch.setattr("stonks.logging.configure_logging", lambda **_: None)
    monkeypatch.setattr(benchmark, "IMPORT_PREVIEW_BUDGET", 0.0)
    monkeypatch.setattr(benchmark, "IMPORT_COMMIT_BUDGET", 0.0)
    assert benchmark.main(["imports", "--count", "20"]) == 0
    err = capsys.readouterr().err
    assert "warning: preview took" in err and "warning: commit took" in err
