"""``python -m stonks.engine`` (roadmap 21.2.5). Hermetic: a recording on
disk, a lake and a state DB in tmp_path, the simulated broker."""

from __future__ import annotations

import json

import pytest

from stonks.config import Settings
from stonks.engine import __main__ as cli
from stonks.engine.control import EngineControl
from stonks.engine.settings import EngineSettings, control_dir_for
from stonks.store.state import SqliteState
from tests.unit.engine.engine_fixtures import day_frame, record
from tests.unit.engine.minute_lake import DAYS, TICKERS, MinuteMomentum, minute_lake


@pytest.fixture
def settings(tmp_path) -> Settings:
    s = Settings()
    s.lake.path = tmp_path / "lake.duckdb"
    s.state.path = tmp_path / "state.sqlite"
    minute_lake(path=s.lake.path).close()
    with SqliteState(s.state.path) as state:
        state.migrate()
    s.engine = EngineSettings.model_validate(
        {
            "run_in_app": False,
            "universe": list(TICKERS),
            "books": [{"id": "mm", "portfolio_id": "pf_default", "strategies": ["mm"]}],
        }
    )
    return s


def strategies():
    return {"mm": MinuteMomentum({"lookback": 10})}


def last_json(out: str) -> dict:
    return json.loads(out[out.rindex("\n{\n") + 1 :] if "\n{\n" in out else out[out.index("{") :])


def _count(path, table: str) -> int:
    with SqliteState(path) as state:
        return state.sql(f"SELECT count(*) AS n FROM {table}")[0]["n"]


def test_replay_trades_a_recording_through_the_engine(settings, tmp_path, capsys) -> None:
    rec = record(day_frame(DAYS[0]), tmp_path / "rec")
    code = cli.main(
        ["replay", str(rec), "--session", DAYS[0].isoformat()],
        settings=settings,
        strategies=strategies(),
    )
    assert code == 0
    summary = last_json(capsys.readouterr().out)
    assert summary["orders_sent"] > 20
    with SqliteState(summary["state"]) as state:
        rows = state.sql("SELECT status FROM engine_runs")
        assert [r["status"] for r in rows] == ["stopped"]
        assert state.sql("SELECT count(*) AS n FROM orders")[0]["n"] == summary["orders_sent"]
    assert not EngineControl(control_dir_for(settings.engine, settings.state.path)).running()


def test_a_replay_never_writes_the_live_ledger(settings, tmp_path, capsys) -> None:
    """A replay trades the real portfolio ids of ``[engine.books]``. Its
    orders, fills, snapshots, run rows, status row and halts land in a
    scratch copy of the state DB, never in the live one the tick and the
    live engine read."""
    settings.production.intraday_pnl.enabled = True
    rec = record(day_frame(DAYS[0]), tmp_path / "rec")
    code = cli.main(
        ["replay", str(rec), "--session", DAYS[0].isoformat()],
        settings=settings,
        strategies=strategies(),
    )
    assert code == 0
    summary = last_json(capsys.readouterr().out)
    assert summary["orders_sent"] > 0
    live = settings.state.path
    for table in (
        "orders",
        "fills",
        "portfolio_snapshots",
        "engine_runs",
        "engine_status",
        "intraday_snapshots",
        "risk_halts",
    ):
        assert _count(live, table) == 0, table
    from pathlib import Path

    scratch = Path(summary["state"])
    assert scratch.resolve() != Path(live).resolve()
    assert _count(scratch, "orders") == summary["orders_sent"]
    assert _count(scratch, "intraday_snapshots") > 0


def test_the_scratch_state_starts_as_a_copy_of_the_live_one(settings, tmp_path, capsys) -> None:
    """Strategies, portfolios and halts in force are the live ones, so the
    replay decides as the live engine would."""
    with SqliteState(settings.state.path) as state:
        before = state.sql("SELECT count(*) AS n FROM portfolios")[0]["n"]
    assert before > 0
    rec = record(day_frame(DAYS[0]), tmp_path / "rec")
    cli.main(["replay", str(rec), "--session", DAYS[0].isoformat()], settings=settings,
             strategies=strategies())  # fmt: skip
    summary = last_json(capsys.readouterr().out)
    assert _count(summary["state"], "portfolios") == before


def test_a_replay_can_resume_on_its_own_scratch_state(settings, tmp_path, capsys) -> None:
    rec = record(day_frame(DAYS[0]), tmp_path / "rec")
    scratch = tmp_path / "replays" / "one.sqlite"
    args = ["replay", str(rec), "--session", DAYS[0].isoformat(), "--state", str(scratch)]
    assert cli.main(args, settings=settings, strategies=strategies()) == 0
    first = last_json(capsys.readouterr().out)
    assert first["state"] == str(scratch)
    assert cli.main(args, settings=settings, strategies=strategies()) == 0
    capsys.readouterr()
    # the second run continued on the same scratch ledger
    assert _count(scratch, "orders") >= first["orders_sent"]
    assert _count(scratch, "engine_runs") == 2
    assert _count(settings.state.path, "orders") == 0


def test_a_replay_refuses_the_live_state_as_its_scratch(settings, tmp_path, capsys) -> None:
    rec = record(day_frame(DAYS[0]), tmp_path / "rec")
    code = cli.main(
        ["replay", str(rec), "--session", DAYS[0].isoformat(), "--state", str(settings.state.path)],
        settings=settings,
        strategies=strategies(),
    )
    assert code == 2
    assert "live state" in capsys.readouterr().err
    assert _count(settings.state.path, "orders") == 0


def test_a_replay_runs_beside_the_live_engine(settings, tmp_path, capsys) -> None:
    """The replay keeps its own control files, so it neither waits for the
    live engine's lock nor blocks the scheduler's ``engine_start``."""
    control = EngineControl(control_dir_for(settings.engine, settings.state.path))
    lock = control.acquire()
    try:
        rec = record(day_frame(DAYS[0]), tmp_path / "rec")
        code = cli.main(["replay", str(rec), "--session", DAYS[0].isoformat()],
                        settings=settings, strategies=strategies())  # fmt: skip
    finally:
        lock.release()
    assert code == 0


def test_run_is_refused_while_the_engine_is_off(settings, capsys) -> None:
    settings.engine.enabled = False
    assert cli.main(["run"], settings=settings) == 2
    assert "off" in capsys.readouterr().err


def test_run_is_refused_while_live_prices_are_off(settings, capsys) -> None:
    settings.streaming.enabled = False
    assert cli.main(["run"], settings=settings) == 2
    assert "real-time prices are off" in capsys.readouterr().err


def test_a_second_engine_is_refused(settings, tmp_path, capsys) -> None:
    settings.engine.enabled = True
    control = EngineControl(control_dir_for(settings.engine, settings.state.path))
    lock = control.acquire()
    try:
        code = cli.main(
            ["run", "--session", DAYS[0].isoformat()], settings=settings, strategies=strategies()
        )
    finally:
        lock.release()
    assert code == 3


def test_no_books_is_a_config_error(settings, tmp_path) -> None:
    settings.engine = EngineSettings()
    assert cli.main(["replay", str(tmp_path)], settings=settings) == 2


def test_run_on_a_closed_day_does_nothing(settings, capsys) -> None:
    settings.engine.enabled = True
    assert cli.main(["run", "--session", "2026-09-26"], settings=settings) == 0
    assert "not a session" in capsys.readouterr().out


def test_status_and_stop(settings, tmp_path, capsys) -> None:
    """``status`` and ``stop`` speak about the live engine: a replay on its
    scratch state leaves no run row behind in the live ledger."""
    rec = record(day_frame(DAYS[0]), tmp_path / "rec")
    cli.main(["replay", str(rec), "--session", DAYS[0].isoformat()], settings=settings,
             strategies=strategies())  # fmt: skip
    capsys.readouterr()
    assert cli.main(["status"], settings=settings) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["running"] is False
    assert "latest" not in status
    assert cli.main(["stop"], settings=settings) == 0
    assert "no engine" in capsys.readouterr().out


def test_stop_times_out_while_the_engine_holds_on(settings, capsys) -> None:
    control = EngineControl(control_dir_for(settings.engine, settings.state.path))
    lock = control.acquire()
    try:
        assert cli.main(["stop", "--timeout", "0"], settings=settings) == 1
        assert control.stop_requested()
    finally:
        lock.release()


def test_a_replay_writes_the_engine_status_and_intraday_pnl(settings, tmp_path, capsys) -> None:
    """``build_engine`` wires the monitor (21.3.4) and, with
    ``[production.intraday_pnl] enabled``, the P&L tracker (21.3.3)."""
    settings.production.intraday_pnl.enabled = True
    rec = record(day_frame(DAYS[0]), tmp_path / "rec")
    code = cli.main(["replay", str(rec), "--session", DAYS[0].isoformat()], settings=settings,
                    strategies=strategies())  # fmt: skip
    assert code == 0
    summary = last_json(capsys.readouterr().out)
    with SqliteState(summary["state"]) as state:
        status = state.sql("SELECT calendar, stopped_at, snapshot_json FROM engine_status")
        assert len(status) == 1 and status[0]["stopped_at"] is not None
        latency = json.loads(status[0]["snapshot_json"])["latency"]["event_to_order"]
        assert sum(latency["counts"]) == summary["orders_sent"]
        snaps = state.sql("SELECT count(*) AS n FROM intraday_snapshots")[0]["n"]
        assert snaps > 0


def test_build_engine_takes_the_delayed_quote_settings(settings, tmp_path) -> None:
    from datetime import timedelta

    from stonks.engine.process import build_engine
    from stonks.store.lake import DuckDBLake
    from stonks.streaming.sources.replay import ReplaySource

    settings.streaming.accept_delayed_quotes = True
    settings.streaming.delayed_lag_seconds = 600
    rec = record(day_frame(DAYS[0]), tmp_path / "rec")
    lake = DuckDBLake(settings.lake.path, read_only=True)
    try:
        with SqliteState(settings.state.path) as state:
            process = build_engine(
                settings,
                lake=lake,
                state=state,
                session=DAYS[0],
                source=ReplaySource(rec),
                strategies=strategies(),
            )
            assert process.driver.builder.accept_delayed is True
            assert process.step.delayed_lag == timedelta(minutes=10)
    finally:
        lake.close()


def test_a_paper_book_pays_the_coin_fees_its_portfolio_chose(settings, tmp_path) -> None:
    """REQ-LEAD-COIN-1, on the engine's own simulated broker."""
    from datetime import UTC, datetime

    from stonks.accounts import Scope
    from stonks.accounts.coins import save_coin_settings
    from stonks.backtest.costs import Trade
    from stonks.engine.process import build_engine
    from stonks.store.lake import DuckDBLake
    from stonks.streaming.sources.replay import ReplaySource

    source = ReplaySource(record(day_frame(DAYS[0]), tmp_path / "rec"))
    pid = settings.engine.books[0].portfolio_id
    lake = DuckDBLake(settings.lake.path, read_only=True)
    try:
        with SqliteState(settings.state.path) as state:

            def fee(route: str) -> float:
                save_coin_settings(
                    state, Scope.service("test"), pid, quote_currency="EUR", fee_route=route,
                    now=datetime.now(UTC),
                )  # fmt: skip
                process = build_engine(settings, lake=lake, state=state, session=DAYS[0],
                                       source=source, strategies=strategies())  # fmt: skip
                costs = process.books[0].cost_model
                coin = Trade("BTC-EUR.CC", "buy", 1.0, 10_000.0, "crypto")
                return costs.cost(coin).fee

            assert fee("kraken") == pytest.approx(80.0, rel=0.01)
            assert fee("ibkr_crypto") == pytest.approx(18.0, rel=0.01)
    finally:
        lake.close()


def test_run_refuses_when_the_engine_belongs_in_the_app(settings, capsys) -> None:
    """``[engine] run_in_app``: the app runs the engine (REQ-ADV-STREAM-13),
    so the command line never opens the lake as a second writer."""
    settings.engine.enabled = True
    settings.engine.run_in_app = True
    assert cli.main(["run", "--session", DAYS[0].isoformat()], settings=settings) == 2
    assert "stonks serve" in capsys.readouterr().err
