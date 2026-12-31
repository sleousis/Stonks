"""The engine's checks on its books (owner decisions of 2026-12-06):
delayed quotes never reach a real-money book (ADV5, REQ-ADV-IRISK-8), and
one sleeve owns each ticker of a portfolio shared with the daily trading
run (ADV10, REQ-ADV-ENGINE-14)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from stonks.accounts.rules import AccountProfile
from stonks.accounts.rules.profiles import set_profile
from stonks.config import Settings
from stonks.core.types import Order
from stonks.engine import __main__ as cli
from stonks.engine.book_checks import (
    EngineBookError,
    check_day_trading,
    check_delayed_quotes,
    check_sleeves,
    config_problem,
    engine_sleeves,
)
from stonks.engine.settings import EngineSettings
from stonks.production.live.stages import change_stage
from stonks.production.ownership import without_sleeve
from stonks.production.rules._account_settings import AccountRulesSettings
from stonks.production.tick import _record_order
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


# ---- pattern day trader (REQ-ADV-ENGINE-12) ------------------------------------------------


RULES = AccountRulesSettings()


def account(state, *, kind="margin", jurisdiction="us", pid=PF):
    set_profile(state, AccountProfile(pid, jurisdiction, kind), actor="u")


def cash_book(cash=10_000.0, broker="simulated"):
    return SimpleNamespace(
        id="b1", portfolio_id=PF, tickers=[], broker=broker, initial_cash=cash, strategies=["x"]
    )


def test_a_margin_book_under_the_threshold_is_refused(state):
    account(state)
    with pytest.raises(EngineBookError, match=r"b1 .*10,000.* 25,000"):
        check_day_trading(state, [cash_book()], RULES, None, on=DAYS[0])


def test_a_margin_book_at_the_threshold_is_allowed(state):
    account(state)
    check_day_trading(state, [cash_book(25_000.0)], RULES, None, on=DAYS[0])


def test_cash_accounts_and_no_profile_are_not_subject(state):
    check_day_trading(state, [cash_book()], RULES, None, on=DAYS[0])
    account(state, kind="cash")
    check_day_trading(state, [cash_book()], RULES, None, on=DAYS[0])


def test_another_country_keeps_the_old_rule_until_the_broker_confirms(state):
    """REQ-LEAD-INTRA-6: the stricter rule stays until the broker's word."""
    account(state, jurisdiction="eu")
    with pytest.raises(EngineBookError, match="pattern day trader"):
        check_day_trading(state, [cash_book()], RULES, None, on=DAYS[0])


def test_the_brokers_equity_decides_for_a_broker_book(state):
    account(state)
    broker_book = [cash_book(broker="ibkr")]
    check_day_trading(state, broker_book, RULES, None, on=DAYS[0], equity={"b1": 30_000.0})
    with pytest.raises(EngineBookError):
        check_day_trading(state, broker_book, RULES, None, on=DAYS[0], equity={"b1": 24_999.0})
    with pytest.raises(EngineBookError, match="did not report"):
        check_day_trading(state, broker_book, RULES, None, on=DAYS[0], equity={"b1": None})
    # before the broker is asked there is nothing to judge
    check_day_trading(state, broker_book, RULES, None, on=DAYS[0])


def test_losses_in_the_ledger_count_for_a_simulated_book(state):
    account(state)
    order = Order("o1", "A.US", "buy", 100.0)
    _record_order(state, order, status="filled", portfolio_id=PF)
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at, portfolio_id)"
        " VALUES ('o1', 'A.US', 100, 10, 50, '2026-09-24T14:00:00+00:00', ?)",
        [PF],
    )
    with pytest.raises(EngineBookError, match="24,950"):
        check_day_trading(state, [cash_book(25_000.0)], RULES, None, on=DAYS[0])


def test_config_problem_is_one_sentence_or_none(state):
    s = Settings()
    assert config_problem(s, state) is None
    s.engine = EngineSettings.model_validate(
        {"books": [{"id": "b1", "portfolio_id": PF, "strategies": ["x"], "initial_cash": 5000}]}
    )
    assert config_problem(s, state) is None
    account(state)
    assert "pattern day trader" in (config_problem(s, state) or "")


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


def test_an_intraday_paper_book_pays_the_share_tax(settings, tmp_path):
    """REQ-LAB-DATA-21: the same tax as a daily paper fill and a backtest."""
    from stonks.backtest.costs import Trade
    from stonks.store.lake import DuckDBLake

    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            "INSERT OR REPLACE INTO instruments (id, asset_class, isin, security_type)"
            " VALUES (?, 'equity', 'FR0000121014', 'common_stock')",
            [TICKERS[0]],
        )
    process = _build(settings, tmp_path)
    costs = process._expected_costs
    assert costs is not None
    buy = costs.cost(Trade(ticker=TICKERS[0], side="buy", quantity=100, price=100.0))
    sell = costs.cost(Trade(ticker=TICKERS[0], side="sell", quantity=100, price=100.0))
    assert buy.tax > 0 and sell.tax == 0


def test_the_engine_refuses_delayed_quotes_for_a_real_money_book(settings, tmp_path):
    settings.streaming.accept_delayed_quotes = True
    with SqliteState(settings.state.path) as st:
        to_real_money(st)
    with pytest.raises(EngineBookError):
        _build(settings, tmp_path)


def test_the_engine_refuses_a_margin_book_under_the_day_trader_threshold(
    settings, tmp_path, capsys
):
    """REQ-ADV-ENGINE-12: refused before the first order, in plain words."""
    settings.engine.books[0].initial_cash = 10_000.0
    with SqliteState(settings.state.path) as st:
        account(st)
    with pytest.raises(EngineBookError, match="pattern day trader"):
        _build(settings, tmp_path)
    code = cli.main(
        ["replay", str(tmp_path / "rec"), "--session", DAYS[0].isoformat()],
        settings=settings,
        strategies={"mm": MinuteMomentum({"lookback": 10})},
    )
    assert code == 2
    assert "pattern day trader" in capsys.readouterr().err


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


def test_an_engine_book_takes_the_portfolio_owner_and_follow_limits(settings, tmp_path):
    """An engine book is sized with the same limits the daily run uses for
    its portfolio: the global caps tightened by the owner's, the
    portfolio's and each followed strategy's own."""
    with SqliteState(settings.state.path) as st:
        st.execute(
            "UPDATE portfolios SET risk_policy_json = ? WHERE id = ?",
            ['{"max_weight_per_ticker": 0.05}', PF],
        )
        st.execute(
            "UPDATE users SET risk_policy_json = ? WHERE id = (SELECT owner_id FROM portfolios"
            " WHERE id = ?)",
            ['{"max_open_positions": 4}', PF],
        )
        st.execute(
            "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
            " VALUES ('mm', 'x.Y', '{}', 'active', 'x', 'x')"
        )
        st.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, weight,"
            " risk_overrides_json, created_at, updated_at) SELECT 'sub_mm', owner_id, 'mm', id,"
            " 'paper', 1.0, '{\"max_weight_per_ticker\": 0.02}', 'x', 'x' FROM portfolios"
            " WHERE id = ?",
            [PF],
        )
    # the follow shares the portfolio with the daily run: the book owns its tickers
    settings.engine.books[0].tickers = list(TICKERS)
    engine = _build(settings, tmp_path)
    spec = engine.books[0].spec
    assert spec.risk is not None
    assert spec.risk.max_weight_per_ticker == pytest.approx(0.05)
    assert spec.risk.max_open_positions == 4
    assert spec.risk_overrides["mm"].max_weight_per_ticker == pytest.approx(0.02)


def test_an_engine_book_of_an_unknown_portfolio_keeps_the_global_limits(state):
    from stonks.config import RiskPolicy
    from stonks.engine.book_checks import book_risk
    from stonks.engine.book_defaults import with_intraday_defaults

    base = RiskPolicy(max_weight_per_ticker=0.3)
    # with the intraday rules on (REQ-LEAD-INTRA-3)
    assert book_risk(state, "pf_nowhere", ["mm"], base) == (with_intraday_defaults(base), {})
