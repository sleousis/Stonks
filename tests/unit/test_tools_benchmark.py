"""The capacity tools (roadmap 14.10): the light API load and the benchmark."""

from __future__ import annotations

import contextlib
import json
import os
import time
import urllib.error
from dataclasses import replace
from pathlib import Path

import pytest

from stonks.store.state import SqliteState
from tools import api_load, bench_aged, bench_api, bench_sweep, benchmark, load_target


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
    def no_server(env=None, *, aged=False):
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


def test_the_option_pricing_section_solves_one_expiry():
    """REQ-ADV-OPTPRICE-10: IV and Greeks for one expiry of about 200
    contracts, timed over several samples."""
    out = benchmark.bench_option_pricing(200, samples=3)
    assert out["contracts"] == 200
    # Far wings without a bid, and quotes the quality checks set aside, have
    # no vol by design.
    assert out["solved"] >= 130
    assert out["samples"] == 3
    assert 0 < out["p50_seconds"] <= out["p95_seconds"]
    assert out["budget_seconds"] == 2.0
    assert out["over_budget"] == (out["p95_seconds"] > 2.0)


def test_the_ingest_section_stores_one_bar_per_ticker_and_day(tmp_path):
    out = benchmark.bench_ingest(4, history_days=30, runs=2, keep=tmp_path)
    assert out["bars_stored"] == 8
    assert out["tickers_failed"] == 0
    assert out["seconds"] > 0
    assert out["seconds_per_1000_tickers"] == pytest.approx(out["seconds"] / 4 * 1000, rel=0.01)


def test_the_ingest_section_runs_on_the_parquet_store(tmp_path):
    """Performance plan row 9: the store the owner's lake runs on."""
    from stonks.store.lake import DuckDBLake

    out = benchmark.bench_ingest(3, history_days=30, runs=2, backend="parquet", keep=tmp_path)
    assert out["backend"] == "parquet"
    assert out["bars_stored"] == 6 and out["tickers_failed"] == 0
    with DuckDBLake(tmp_path / "lake.duckdb", read_only=True) as lake:
        assert lake.bar_backend == "parquet"
    assert list((tmp_path / "bars").rglob("*.parquet"))


def test_the_history_section_stores_every_year_of_new_tickers(tmp_path):
    """Performance plan row 9: a backfill's whole-history write."""
    out = benchmark.bench_ingest_history(2, years=3, runs=2, keep=tmp_path)
    assert out["backend"] == "parquet" and out["years"] == 3
    # two runs of two new tickers, three years of business days each
    assert out["bars_stored"] == 2 * 2 * 3 * benchmark.TRADING_DAYS
    assert out["tickers_failed"] == 0
    assert out["seconds_per_ticker"] == pytest.approx(out["seconds"] / 2, rel=0.01)


def test_the_history_section_also_runs_on_the_duckdb_table(tmp_path):
    out = benchmark.bench_ingest_history(1, years=1, runs=1, backend="duckdb", keep=tmp_path)
    assert out["bars_stored"] == benchmark.TRADING_DAYS
    assert not (tmp_path / "bars").exists()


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
        "artifact",
        "candidates",
    }
    assert out["seconds"] == max(out["reads"].values())
    # A folder per strategy and one per version, each loaded against its hash.
    assert out["artifact_folders"] == 30 * 5
    assert len(list((tmp_path / "artifacts" / "bench_00007" / "versions").iterdir())) == 4


def test_the_preview_section_times_a_paper_and_a_broker_book(tmp_path):
    out = benchmark.bench_preview(3, samples=2, broker_delay=0.01, keep=tmp_path)
    assert 0 < out["paper_seconds"] <= out["paper_p95_seconds"]
    # the broker's portfolio, account, quotes and what-if are all waited for
    assert out["live_seconds"] > 0.04
    assert out["live_p95_seconds"] < 5.0  # REQ-EXEC-MAN-19


def test_the_rules_section_times_each_template(tmp_path):
    """REQ-FLOW-SPEED-1."""
    out = benchmark.bench_rules(2, templates=("sma_trend_following",), repeats=1, keep=tmp_path)
    assert (out["tickers"], out["bars"]) == (2, 252)
    assert out["sma_trend_following"] > 0


@pytest.mark.parametrize("as_filed", [False, True])
def test_the_company_figures_section_times_an_open_and_a_day_step(as_filed):
    """REQ-FLOW-LIVE-13: figures from stored reports, as the worker gets them,
    alone and under the figures as filed with the SEC."""
    out = benchmark.bench_flow_figures(2, quarters=12, shown=60, steps=2, as_filed=as_filed)
    assert out["first_open_s"] > 0 and out["day_step_p95_s"] > 0
    assert out["read_reports_s"] > 0 and out["known"] is True


@pytest.mark.slow
def test_the_flow_load_section_times_ticks_and_health_with_and_without_previews():
    """REQ-FLOW-LIVE-7: the numbers in docs/capacity.md come from this section."""
    out = benchmark.bench_flow_load(n_tickers=4, ticks=1, health_calls=5, people=1)
    assert out["tick_s_alone"] > 0 and out["tick_s_with_previews"] > 0
    assert out["health_p95_ms_alone"] > 0 and out["health_p95_ms_with_previews"] > 0
    # the previews really ran while the ticks and health checks were timed
    assert out["previews"]["ready"] >= 1
    assert out["previews"]["failed"] == 0


@pytest.mark.slow
def test_the_app_day_step_section_times_a_step_through_the_service():
    """REQ-FLOW-TRACE-4: a day step in the app, lake read and worker included."""
    out = benchmark.bench_flow_day_step_app(n_tickers=6, years=2, steps=3)
    assert out["steps"] == 3
    assert 0 < out["day_step_p50_s"] <= out["day_step_p95_s"]
    assert out["first_open_s"] > 0
    assert out["answers"] == {"ready": 4}
    assert out["traced"] is True


def test_the_swing_section_times_classic_and_playbook(tmp_path):
    """REQ-STRAT-CAT-20. The S&P 500 size (500 names) is timed by hand,
    here a few names show the case runs and reports its budgets."""
    out = benchmark.bench_swing(4, repeats=1, classic_baseline=1e-6, keep=tmp_path)
    assert out["tickers"] == 4
    assert out["classic_seconds"] > 0 and out["playbook_seconds"] > 0
    assert out["ratio"] == pytest.approx(out["playbook_seconds"] / out["classic_seconds"], 0.01)
    assert out["ratio_budget"] == 1.5
    assert out["drift_budget"] == 0.05
    # a classic time far over the given baseline is named
    assert any("classic" in w for w in out["over_budget"])


def test_the_swing_section_without_a_baseline_judges_the_ratio_only(tmp_path):
    out = benchmark.bench_swing(3, repeats=1, keep=tmp_path)
    assert out["classic_drift"] is None
    assert not any("baseline" in w for w in out["over_budget"])


def test_the_parser_knows_the_throughput_sections():
    sections = (
        "swing",
        "ingest",
        "ingest-history",
        "bars",
        "risk",
        "construction",
        "tickets",
        "registry",
        "imports",
        "books",
        "books-large",
        "password",
        "preview",
        "tick-full",
        "reads",
        "actions",
    )
    for section in sections:
        assert benchmark.build_parser().parse_args([section]).section == section
    args = benchmark.build_parser().parse_args(["ingest", "--backend", "parquet"])
    assert args.backend == "parquet"


def test_the_imports_section_previews_commits_and_undoes_one_statement(tmp_path):
    """REQ-BOOKS-IMP-17. The full 20,000 rows are timed by hand, here the
    section runs small and checks that it counts what it says."""
    out = benchmark.bench_imports(60, keep=tmp_path)
    assert out["new"] == out["rows_added"] == out["duplicates_again"] == 60
    assert out["over_budget"] == []
    assert out["preview_seconds"] > 0 and out["commit_seconds"] > 0


def test_the_construction_section_times_a_book_with_every_rule_on():
    """REQ-PORT-CON-20. The 500 tickers are timed by hand and in the gate."""
    out = benchmark.bench_construction(40, 3, repeats=1)
    assert set(out["seconds_by_constructor"]) == set(benchmark.CONSTRUCTION_METHODS)
    assert all(n > 0 for n in out["orders_by_constructor"].values())  # the rules let it trade
    assert out["seconds"] == out["seconds_by_constructor"][out["slowest"]]
    # the time itself is not asserted: a busy test machine can pass 2 s on one run
    assert isinstance(out["over_budget"], list) and benchmark.CONSTRUCTION_BUDGET == 2.0


def test_the_construction_section_warns_over_budget_and_never_fails(monkeypatch, capsys):
    monkeypatch.setattr("stonks.logging.configure_logging", lambda **_: None)
    monkeypatch.setattr(benchmark, "CONSTRUCTION_BUDGET", 0.0)
    assert benchmark.main(["construction", "--count", "20", "--strategy-count", "2"]) == 0
    assert "warning: build_orders with" in capsys.readouterr().err


def test_the_imports_section_warns_over_budget_and_never_fails(monkeypatch, capsys):
    # main sets the process-wide logging, which would leak into later tests.
    monkeypatch.setattr("stonks.logging.configure_logging", lambda **_: None)
    monkeypatch.setattr(benchmark, "IMPORT_PREVIEW_BUDGET", 0.0)
    monkeypatch.setattr(benchmark, "IMPORT_COMMIT_BUDGET", 0.0)
    assert benchmark.main(["imports", "--count", "20"]) == 0
    err = capsys.readouterr().err
    assert "warning: preview took" in err and "warning: commit took" in err


def test_the_books_section_times_every_read_of_the_books_pages(tmp_path):
    """REQ-BOOKS-X-4. The full 5,000 fills are timed by hand, here the
    section runs small and checks that each read saw the whole ledger."""
    out = benchmark.bench_books(300, keep=tmp_path)
    assert out["fills"] == out["orders_costed"] == 300
    assert out["trades_closed"] > 0
    assert {"journal_trades", "insights", "look_through", "behaviour", "tax_year"} <= set(
        out["seconds"]
    )


def test_the_books_section_warns_over_budget_and_never_fails(monkeypatch, capsys):
    monkeypatch.setattr("stonks.logging.configure_logging", lambda **_: None)
    monkeypatch.setattr(benchmark, "BOOKS_READ_BUDGET", 0.0)
    assert benchmark.main(["books", "--count", "200"]) == 0
    assert "warning: insights took" in capsys.readouterr().err


def test_the_large_books_section_times_the_journal_tax_and_behaviour_reads(tmp_path):
    """REQ-BOOKS-PERF-3. The full 50,000 fills are timed by hand (docs/capacity.md),
    here the section runs small: the second journal read comes from the ledger
    cache, so one ledger is built for the whole run."""
    out = benchmark.bench_books(
        300, keep=tmp_path, budget=benchmark.BOOKS_LARGE_BUDGET, only=benchmark.BOOKS_LARGE_READS
    )
    assert list(out["seconds"]) == list(benchmark.BOOKS_LARGE_READS)
    assert out["budget_seconds"] == 5.0 and out["over_budget"] == []
    assert out["ledgers_built"] == 1
    assert out["trades_closed"] > 0
    assert benchmark.BOOKS_LARGE_FILLS == 50_000


def test_the_password_section_times_one_hash_at_the_shipped_costs(monkeypatch):
    """REQ-ACCT-OPS-3: floor 0.2 s, cap 0.5 s, outside warns."""
    from stonks.config import load_settings

    cheap = load_settings()
    cheap.auth = cheap.auth.model_copy(
        update={"password_time_cost": 1, "password_memory_kib": 8192, "password_parallelism": 1}
    )
    monkeypatch.setattr("stonks.config.load_settings", lambda: cheap)
    out = benchmark.bench_password(samples=2)
    assert (out["time_cost"], out["memory_kib"], out["parallelism"]) == (1, 8192, 1)
    assert (out["floor_seconds"], out["cap_seconds"]) == (0.2, 0.5)
    assert out["seconds"] < 0.2 and "under the 0.2 s floor" in out["over_budget"][0]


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


def test_the_books_section_times_a_tick_beside_a_journal_read():
    """REQ-BOOKS-PERF-4: the report compares the same tick alone and beside
    reads of a book with the fills asked for."""
    from tools.bench_books import bench_books_tick

    report = bench_books_tick(40, ticks=1, n_strategies=1, n_portfolios=1, n_tickers=3)
    assert report["fills"] == 40
    assert report["tick_alone_seconds"] > 0 and report["tick_beside_read_seconds"] > 0
    assert report["journal_reads"] >= 1
    assert report["bar"] == 0.10
    assert report["over_bar"] is (report["slowdown"] > 0.10)


def test_the_startup_section_times_fresh_imports_and_their_memory():
    """Performance plan rows 4 and 15: fresh-interpreter imports, timed."""
    assert benchmark.build_parser().parse_args(["startup"]).section == "startup"
    out = benchmark.bench_startup(modules=("stonks.core.types",), repeats=1)
    case = out["stonks.core.types"]
    assert case["seconds"] > 0
    assert case["heavy"] == []
    assert out["over_budget"] == []


def test_the_aged_section_times_the_reads_of_an_old_state(tmp_path):
    out = bench_aged.bench_aged(
        samples=1,
        keep=tmp_path,
        tick_runs=30,
        summary_bytes=1_000,
        job_runs=400,
        notifications=2_000,
        audit_rows=500,
    )
    assert set(out["aged_seconds"]) == set(out["new_seconds"]) == set(bench_aged.HOT_READS)
    assert out["clean_up"]["removed"] == 100 and out["clean_up"]["writes"] == 2
    with SqliteState(tmp_path / "state.sqlite") as state:
        assert state.sql("SELECT COUNT(*) AS n FROM tick_runs")[0]["n"] == 30
        [newest] = state.sql("SELECT started_at, summary_json FROM tick_runs WHERE id = 'aged_30'")
        assert len(json.loads(newest["summary_json"])["pad"]) == 1_000
        assert state.sql("SELECT COUNT(*) AS n FROM alerts")[0]["n"] == 1_900
    args = benchmark.build_parser().parse_args(["reads", "--aged"])
    assert args.aged and benchmark.build_parser().parse_args(["aged"]).section == "aged"


def test_the_aged_section_warns_over_budget_and_never_fails(monkeypatch, capsys):
    monkeypatch.setattr(bench_aged, "bench_aged", lambda: {"over_budget": ["a slow read"]})
    assert benchmark.main(["aged"]) == 0
    assert "warning: a slow read" in capsys.readouterr().err


# ---- the sweep on many workers (REQ-LEAD-SPEED-7) -------------------------------------


def test_the_sweep_section_gives_the_same_scores_on_workers():
    report = bench_sweep.bench_sweep(2, 4, task_seconds=0.01, n_tickers=3, days=60)
    assert report["identical"] is True
    assert (report["workers"], report["tasks"]) == (2, 4)
    assert report["one_process_s"] >= 0 and report["workers_s"] > 0
    assert report["lowest_free_gb"] is None or report["lowest_free_gb"] > 0


@pytest.mark.parametrize(
    ("patch", "words"),
    [
        ({}, None),
        ({"speedup": 9.9}, "9.9 times faster"),
        ({"identical": False}, "differ"),
        ({"lowest_free_gb": 7.5}, "under the reserve of 8 GB"),
        ({"lowest_free_gb": None}, None),
    ],
)
def test_the_sweep_section_names_what_it_missed(patch, words):
    report = {
        "workers": 16,
        "speedup": 12.0,
        "bar": 10.0,
        "identical": True,
        "lowest_free_gb": 9.0,
        "reserve_gb": 8.0,
    }
    found = bench_sweep.misses(report | patch)
    assert [w for w in found if words is None or words not in w] == []
    assert len(found) == (0 if words is None else 1)
