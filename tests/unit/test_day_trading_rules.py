"""Which day trading rule holds for an account (REQ-LEAD-INTRA-6): the old
25,000 USD count, the intraday margin standard that replaced it on
2026-06-04, or none. Without the broker's word the old rule stays."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from stonks.accounts.rules import AccountProfile
from stonks.accounts.rules.day_trading import (
    PHASE_IN_ENDS,
    day_trading_rule,
    rule_confirmed,
)
from stonks.accounts.rules.profiles import ProfileError, get_profile, set_profile
from stonks.engine.book_checks import EngineBookError, check_day_trading
from stonks.production.rules._account_settings import AccountRulesSettings
from stonks.store.state import SqliteState
from tests.unit import test_account_rules as accounts

PF = "pf_default"
RULES = AccountRulesSettings()
TODAY = date(2026, 12, 23)


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        yield s


def margin(rule=None, on="2026-12-01", jurisdiction="us") -> AccountProfile:
    return AccountProfile(
        PF,
        jurisdiction,
        "margin",
        day_trading_rule=rule,
        day_trading_confirmed_on=on if rule else None,
    )


def paper(cash=10_000.0, broker="simulated"):
    return SimpleNamespace(
        id="b1", portfolio_id=PF, tickers=[], broker=broker, initial_cash=cash, strategies=["x"]
    )


# ---- which rule ------------------------------------------------------------------------


def test_a_cash_account_has_no_day_trading_rule():
    assert day_trading_rule(AccountProfile(PF, "us"), TODAY) is None
    assert day_trading_rule(None, TODAY) is None


def test_without_the_brokers_word_the_old_count_stays():
    assert day_trading_rule(margin(), TODAY) == "pattern_day_trader"
    assert rule_confirmed(margin()) is False
    # an Irish or British account too, until its broker confirmed otherwise
    assert day_trading_rule(margin(jurisdiction="eu"), TODAY) == "pattern_day_trader"


@pytest.mark.parametrize("rule", ["pattern_day_trader", "intraday_margin", "none"])
def test_the_rule_the_broker_confirmed_holds(rule):
    assert day_trading_rule(margin(rule), TODAY) == rule
    assert rule_confirmed(margin(rule)) is True


def test_the_old_count_ends_with_the_phase_in():
    """No US broker may apply the old count after 2027-10-20."""
    assert date(2027, 10, 20) == PHASE_IN_ENDS
    assert day_trading_rule(margin(), PHASE_IN_ENDS) == "pattern_day_trader"
    assert day_trading_rule(margin(), date(2027, 10, 21)) == "intraday_margin"
    old = margin("pattern_day_trader")
    assert day_trading_rule(old, date(2027, 10, 21)) == "intraday_margin"


# ---- the profile -----------------------------------------------------------------------


def test_the_profile_keeps_the_rule_and_the_day_it_was_confirmed(state):
    set_profile(state, margin("intraday_margin"), actor="u")
    got = get_profile(state, PF)
    assert got is not None
    assert (got.day_trading_rule, got.day_trading_confirmed_on) == (
        "intraday_margin",
        "2026-12-01",
    )
    set_profile(state, margin(), actor="u")
    got = get_profile(state, PF)
    assert got is not None and got.day_trading_rule is None


def test_a_rule_needs_the_day_the_broker_confirmed_it(state):
    with pytest.raises(ProfileError, match="day your broker confirmed"):
        set_profile(state, margin("none", on=None), actor="u")
    with pytest.raises(ProfileError, match="future"):
        set_profile(state, margin("none", on="2999-01-01"), actor="u")
    with pytest.raises(ProfileError, match="date"):
        set_profile(state, margin("none", on="soon"), actor="u")
    with pytest.raises(ProfileError, match="must be one of"):
        set_profile(state, margin("weekly"), actor="u")


# ---- the engine's check ------------------------------------------------------------------


def test_the_old_rule_refuses_a_small_book_and_names_itself(state):
    set_profile(state, margin(), actor="u")
    with pytest.raises(EngineBookError, match=r"pattern day trader rule .*25,000"):
        check_day_trading(state, [paper()], RULES, None, on=TODAY)


def test_an_unconfirmed_account_is_told_how_to_change_the_rule(state):
    set_profile(state, margin(), actor="u")
    with pytest.raises(EngineBookError, match="Ask your broker which rule it applies"):
        check_day_trading(state, [paper()], RULES, None, on=TODAY)


def test_no_count_and_the_new_standard_allow_a_small_paper_book(state):
    for rule in ("none", "intraday_margin"):
        set_profile(state, margin(rule), actor="u")
        check_day_trading(state, [paper()], RULES, None, on=TODAY)


def test_the_new_standard_refuses_an_account_in_an_intraday_margin_deficit(state):
    set_profile(state, margin("intraday_margin"), actor="u")
    book = [paper(broker="ibkr")]
    check_day_trading(
        state, book, RULES, None, equity={"b1": 5_000.0}, spare={"b1": 10.0}, on=TODAY
    )
    with pytest.raises(EngineBookError, match=r"intraday margin standard.*250"):
        check_day_trading(
            state, book, RULES, None, equity={"b1": 5_000.0}, spare={"b1": -250.0}, on=TODAY
        )
    with pytest.raises(EngineBookError, match=r"intraday margin standard.*did not report"):
        check_day_trading(
            state, book, RULES, None, equity={"b1": None}, spare={"b1": None}, on=TODAY
        )
    # before the broker is asked there is nothing to judge
    check_day_trading(state, book, RULES, None, on=TODAY)


# ---- the rule on each order ----------------------------------------------------------------


def _margin_inputs(rule, **account):
    profile = accounts.profile(
        account_type="margin",
        day_trading_rule=rule,
        day_trading_confirmed_on="2026-09-01" if rule else None,
    )
    acct = accounts.account(account_type="margin", **account)
    return accounts.inputs(profile, account=acct, day_trades=[accounts.AS_OF] * 5)


def test_the_count_holds_orders_only_under_the_old_rule():
    kept, verdicts = accounts.run([accounts.buy("SPY.US", 1.0)], _margin_inputs(None))
    assert kept == [] and "pattern day trader rule" in verdicts[0].reason
    for rule in ("none", "intraday_margin"):
        kept, _ = accounts.run([accounts.buy("SPY.US", 1.0)], _margin_inputs(rule))
        assert kept


def test_the_new_standard_opens_nothing_while_the_account_is_short_of_margin():
    inp = _margin_inputs("intraday_margin", excess_liquidity=-100.0)
    kept, verdicts = accounts.run([accounts.buy("SPY.US", 1.0)], inp)
    assert kept == []
    pdt = [v for v in verdicts if v.rule == "pdt"]
    assert pdt and "intraday margin standard" in pdt[0].reason
    # a close always goes on
    close = accounts.sell("SPY.US", 1.0)
    kept, _ = accounts.run([close], inp, positions={"SPY.US": 1.0})
    assert kept == [close]
