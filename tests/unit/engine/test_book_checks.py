"""The engine's checks on its books (owner decisions of 2026-12-06):
delayed quotes never reach a real-money book (ADV5, REQ-ADV-IRISK-8), and
one sleeve owns each ticker of a portfolio shared with the daily trading
run (ADV10, REQ-ADV-ENGINE-14)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from stonks.config import Settings
from stonks.engine import __main__ as cli
from stonks.engine.book_checks import (
    EngineBookError,
    check_delayed_quotes,
    check_sleeves,
    engine_sleeves,
)
from stonks.engine.settings import EngineSettings
from stonks.production.live.stages import change_stage
from stonks.production.ownership import without_sleeve
from stonks.store.state import SqliteState
from tests.unit.engine.engine_fixtures import day_frame, record
from tests.unit.engine.minute_lake import DAYS, TICKERS, MinuteMomentum, minute_lake

PF = "pf_default"


def book(id_="b1", portfolio_id=PF, tickers=()):
    return SimpleNamespace(id=id_, portfolio_id=portfolio_id, tickers=list(tickers))


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        yield s


def to_real_money(state, pid=PF):
    for stage in ("gateway_readonly", "broker_paper", "live_small"):
        change_stage(
            state, pid, stage, actor="u", reason="r", gate_report={"target": stage, "passed": True}
        )


def follow(state, pid=PF, mode="paper"):
    state.execute(
        "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
        " VALUES ('s1', 'x.Y', '{}', 'active', 'x', 'x')"
    )
    state.execute(
        "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, weight,"
        " created_at, updated_at) SELECT 'sub_1', owner_id, 's1', id, ?, 1.0, 'x', 'x'"
        " FROM portfolios WHERE id = ?",
        [mode, pid],
    )


# ---- delayed quotes (ADV5) ---------------------------------------------------------------


def test_delayed_quotes_off_is_never_a_problem(state):
    to_real_money(state)
    assert check_delayed_quotes(False, state, [book()]) is False


def test_delayed_quotes_on_a_paper_book_are_allowed_and_labelled(state):
    assert check_delayed_quotes(True, state, [book()]) is True


def test_delayed_quotes_on_a_real_money_portfolio_are_refused(state):
    to_real_money(state)
    with pytest.raises(EngineBookError, match="real-money engine books: b1"):
        check_delayed_quotes(True, state, [book()])


def test_delayed_quotes_on_a_live_gateway_are_refused(state):
    with pytest.raises(EngineBookError, match="b1"):
        check_delayed_quotes(True, state, [book()], real_money_brokers=["b1"])


# ---- one owner per ticker (ADV10) ---------------------------------------------------------


def test_a_book_alone_in_its_portfolio_needs_no_tickers(state):
    assert check_sleeves(state, [book()]) == {}


def test_a_shared_portfolio_without_named_tickers_is_refused(state):
    follow(state)
    with pytest.raises(EngineBookError, match="name no tickers: b1"):
        check_sleeves(state, [book()])


def test_a_shared_portfolio_with_named_tickers_gives_the_engine_its_sleeve(state):
    follow(state, mode="auto")
    assert check_sleeves(state, [book(tickers=["AAA.US"])]) == {PF: frozenset({"AAA.US"})}


def test_an_alerts_only_follow_does_not_share_the_portfolio(state):
    follow(state, mode="notify")
    assert check_sleeves(state, [book()]) == {}


def test_the_daily_run_leaves_the_engine_sleeve_alone():
    engine = EngineSettings.model_validate(
        {
            "enabled": True,
            "books": [{"id": "b1", "portfolio_id": PF, "strategies": ["x"], "tickers": ["A.US"]}],
        }
    )
    assert engine_sleeves(engine) == {PF: frozenset({"A.US"})}
    assert engine_sleeves(engine.model_copy(update={"enabled": False})) == {}
    assert without_sleeve({"A.US": 1.0, "B.US": 2.0}, frozenset({"A.US"})) == {"B.US": 2.0}
    assert without_sleeve({"A.US": 1.0}, None) == {"A.US": 1.0}


def test_the_tick_settings_carry_the_engine_sleeves():
    from stonks.production.settings_builder import build_tick_settings

    s = Settings()
    s.engine = EngineSettings.model_validate(
        {
            "enabled": True,
            "books": [{"id": "b1", "portfolio_id": PF, "strategies": ["x"], "tickers": ["A.US"]}],
        }
    )
    assert build_tick_settings(s, ["A.US", "B.US"]).engine_sleeves == {PF: frozenset({"A.US"})}


# ---- through the engine ---------------------------------------------------------------------


@pytest.fixture
def settings(tmp_path) -> Settings:
    s = Settings()
    s.lake.path = tmp_path / "lake.duckdb"
    s.state.path = tmp_path / "engine-state.sqlite"
    minute_lake(path=s.lake.path).close()
    with SqliteState(s.state.path) as st:
        st.migrate()
    s.engine = EngineSettings.model_validate(
        {
            "universe": list(TICKERS),
            "books": [{"id": "mm", "portfolio_id": PF, "strategies": ["mm"]}],
        }
    )
    return s


def _build(settings, tmp_path):
    from stonks.engine.process import build_engine
    from stonks.store.lake import DuckDBLake
    from stonks.streaming.sources.replay import ReplaySource

    rec = record(day_frame(DAYS[0]), tmp_path / "rec")
    lake = DuckDBLake(settings.lake.path, read_only=True)
    try:
        with SqliteState(settings.state.path) as st:
            return build_engine(
                settings,
                lake=lake,
                state=st,
                session=DAYS[0],
                source=ReplaySource(rec),
                strategies={"mm": MinuteMomentum({"lookback": 10})},
            )
    finally:
        lake.close()


def test_the_engine_refuses_delayed_quotes_for_a_real_money_book(settings, tmp_path):
    settings.streaming.accept_delayed_quotes = True
    with SqliteState(settings.state.path) as st:
        to_real_money(st)
    with pytest.raises(EngineBookError):
        _build(settings, tmp_path)


def test_the_engine_labels_a_paper_book_on_delayed_data(settings, tmp_path):
    settings.streaming.accept_delayed_quotes = True
    process = _build(settings, tmp_path)
    assert process.driver.builder.accept_delayed is True
    assert process.monitor.snapshot()["delayed_data"] is True


def test_a_book_with_a_sleeve_trades_only_its_own_tickers(settings, tmp_path, capsys):
    settings.engine.books[0].tickers = [TICKERS[0]]
    rec = record(day_frame(DAYS[0]), tmp_path / "rec")
    code = cli.main(
        ["replay", str(rec), "--session", DAYS[0].isoformat()],
        settings=settings,
        strategies={"mm": MinuteMomentum({"lookback": 10})},
    )
    assert code == 0
    out = capsys.readouterr().out
    summary = out[out.rindex("\n{\n") + 1 :] if "\n{\n" in out else out[out.index("{") :]
    import json

    scratch = json.loads(summary)["state"]
    with SqliteState(scratch) as st:
        tickers = {r["ticker"] for r in st.sql("SELECT DISTINCT ticker FROM orders")}
    assert tickers == {TICKERS[0]}
