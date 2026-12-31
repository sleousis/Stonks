"""One place puts a portfolio's risk limits together, and every path that
trades or shows the book uses it (P28, REQ-PORT-RULE-21)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from stonks.accounts import DEFAULT_OWNER_ID, DEFAULT_PORTFOLIO_ID, Scope, owned_portfolio
from stonks.accounts import book as book_module
from stonks.accounts.book import BookSpec, effective_risk
from stonks.accounts.portfolios import PortfolioRepository
from stonks.accounts.users import UserRepository
from stonks.config import RiskPolicy
from stonks.production.rules._common import settings_of
from stonks.store.state import SqliteState

PF = DEFAULT_PORTFOLIO_ID
SERVICE = Scope.service("test")
SYSTEM = RiskPolicy(max_weight_per_ticker=0.5, cash_buffer_fraction=0.01, max_open_positions=30)
OWNER = {"max_weight_per_ticker": 0.2, "rules": {"price_band": {"max_gap_pct": 0.04}}}
OWN = {"max_open_positions": 7, "rules": {"price_band": {"max_gap_pct": 0.02}}}


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        UserRepository(s).set_risk_policy(DEFAULT_OWNER_ID, OWNER, actor="t")
        PortfolioRepository(s).set_risk_policy(SERVICE, PF, OWN)
        yield s


def _portfolio(state):
    return owned_portfolio(state, SERVICE, PF)


def _ctx():
    return SimpleNamespace(
        settings=SimpleNamespace(production=SimpleNamespace(risk=SYSTEM)),
    )


def _tick(state):
    return BookSpec.for_portfolio(
        _portfolio(state),
        [],
        global_risk=SYSTEM,
        default_initial_cash=0.0,
        owner_risk=UserRepository(state).risk_policy(DEFAULT_OWNER_ID),
    ).risk


def _live(state):
    from stonks.app.live import LiveService

    service = LiveService.__new__(LiveService)
    service._ctx = _ctx()
    return service._policy(state, _portfolio(state))


def _manual(state):
    from stonks.app.manual_orders import ManualOrdersService

    service = ManualOrdersService.__new__(ManualOrdersService)
    service._ctx = _ctx()
    return service._risk(state, _portfolio(state))


def _options(state):
    from stonks.options.live.run import _book_policy

    return _book_policy(state, PF, SYSTEM)


PATHS = {"tick": _tick, "live": _live, "manual orders": _manual, "live options": _options}


@pytest.mark.parametrize("path", PATHS)
def test_every_path_follows_the_owner_and_the_portfolio(state, path):
    risk = PATHS[path](state)
    assert risk == effective_risk(state, PF, SYSTEM)
    assert risk.max_weight_per_ticker == 0.2  # the owner's
    assert risk.max_open_positions == 7  # the portfolio's
    assert risk.cash_buffer_fraction == 0.01  # the system's
    assert settings_of(risk, "price_band").max_gap_pct == 0.02


def test_the_submit_pass_takes_the_tightest_price_band(state):
    from stonks.production.submit import _price_band

    assert _price_band(state, PF, SYSTEM) == settings_of(_tick(state), "price_band")
    assert _price_band(state, PF, SYSTEM).max_gap_pct == 0.02


def test_a_new_layer_of_limits_reaches_every_path(state, monkeypatch):
    from stonks.production.submit import _price_band

    layer = {"max_open_positions": 2, "rules": {"price_band": {"max_gap_pct": 0.005}}}
    merge = book_module.book_risk
    monkeypatch.setattr(
        book_module, "book_risk", lambda *layers: book_module.tighter_of(merge(*layers), layer)
    )
    for name, path in PATHS.items():
        assert path(state).max_open_positions == 2, name
    assert _price_band(state, PF, SYSTEM).max_gap_pct == 0.005


def test_the_portfolios_own_limits_can_be_left_out(state):
    risk = effective_risk(state, PF, SYSTEM, own_limits=False)
    assert (risk.max_weight_per_ticker, risk.max_open_positions) == (0.2, 30)


def test_an_unknown_portfolio_keeps_the_system_policy(state):
    assert effective_risk(state, "pf_gone", SYSTEM) == SYSTEM
    assert effective_risk(state, "pf_gone", None) == RiskPolicy()
