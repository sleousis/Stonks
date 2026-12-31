"""The worst loss of a strategy's order, known and covered before entry
(REQ-LEAD-OPT-3)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.core.combos import ComboLeg, ComboOrder
from stonks.core.options import parse_contract_id
from stonks.core.types import Portfolio
from stonks.options.live.known_loss import KnownLoss, known_loss, known_losses, strategy_level
from stonks.options.live.strategy_runs import option_strategy
from stonks.options.risk import OptionRiskView

DAY = date(2026, 4, 1)
VIEW = OptionRiskView(as_of=DAY, spots={"AAPL.US": 100.0, "MSFT.US": 100.0})
SPREADS = option_strategy("vertical_spread")
CALLS = option_strategy("covered_call")


def eur(amount: float, source: str, target: str) -> float | None:
    if source == target:
        return amount
    rates = {("USD", "EUR"): 0.8, ("EUR", "USD"): 1.25}
    return amount * rates[(source, target)] if (source, target) in rates else None


def contract(right: str, strike: int, name: str = "AAPL.US"):
    return parse_contract_id(f"{name}:2026-05-15:{right}:{strike}")


def spread(name: str = "AAPL.US", *, limit: float | None = 2.0, quantity: float = 1.0):
    """Buy the 100 call, sell the 105: it costs 200 dollars, all it can lose."""
    return ComboOrder(
        client_id=f"cmb-{name}",
        legs=(
            ComboLeg("buy", 1.0, contract=contract("C", 100, name)),
            ComboLeg("sell", 1.0, contract=contract("C", 105, name)),
        ),
        quantity=quantity,
        net_limit=limit,
        structure="bull_call_spread",
        effect="open",
    )


def short_call(name: str = "AAPL.US", client_id: str = "cmb-cc") -> ComboOrder:
    return ComboOrder(
        client_id=client_id,
        legs=(ComboLeg("sell", 1.0, contract=contract("C", 110, name)),),
        quantity=1.0,
        net_limit=-1.0,
        structure="covered_call",
        effect="open",
    )


def ask(combo: ComboOrder, strategy=SPREADS, *, cash=1_000.0, base="EUR", convert=eur, **held):
    positions = {"AAPL.US": held["shares"]} if held else {}
    return known_loss(
        combo,
        strategy,
        account=Portfolio(cash=cash, positions=positions),
        view=VIEW,
        base_currency=base,
        convert=convert,
    )


def test_a_spread_can_lose_what_it_costs_and_shows_it_in_euro():
    found = ask(spread())
    assert found == KnownLoss(200.0, "USD", 160.0, "cash")
    assert found.preview() == {
        "max_loss": 200.0,
        "max_loss_currency": "USD",
        "max_loss_eur": 160.0,
        "covered_by": "cash",
    }


def test_the_cash_must_cover_it_in_the_accounts_own_currency():
    assert isinstance(ask(spread(), cash=160.0), KnownLoss)
    refused = ask(spread(), cash=159.0)
    assert isinstance(refused, str) and "only 159.00 EUR of cash is free" in refused


def test_a_bare_short_call_is_refused_and_a_covered_one_names_its_shares():
    assert ask(short_call(), CALLS) == ("its loss has no limit (a short option nothing covers)")
    half = ask(short_call(), CALLS, shares=50.0)
    assert isinstance(half, str) and "no limit" in half
    found = ask(short_call(), CALLS, shares=100.0)
    assert isinstance(found, KnownLoss) and found.covered_by == "shares"


@pytest.mark.parametrize(
    ("combo", "text"),
    [
        (spread(limit=None), "no limit, so its worst loss is not known"),
        (short_call(), "is not one of the structures"),
    ],
)
def test_an_order_whose_loss_nobody_can_name_is_refused(combo, text):
    found = ask(combo)
    assert isinstance(found, str) and text in found


def test_no_rate_to_euro_refuses_the_order():
    found = ask(spread(), base="USD", convert=lambda a, s, t: a if s == t else None)
    assert found == "no exchange rate from USD to EUR, so its worst loss cannot be shown"


def _all(combos, strategy=SPREADS, *, cash: float, positions=None):
    return known_losses(
        combos,
        strategy,
        account=Portfolio(cash=cash, positions=positions or {}),
        view=VIEW,
        base_currency="EUR",
        convert=eur,
    )


def test_two_orders_of_one_day_never_share_the_same_cash():
    """Each spread can lose 160 euro. With 300 the second is not covered."""
    both = [spread("AAPL.US"), spread("MSFT.US")]
    losses, refused = _all(both, cash=300.0)
    assert list(losses) == ["cmb-AAPL.US"]
    assert "140.00 EUR of cash is free" in refused["cmb-MSFT.US"]
    losses, refused = _all(both, cash=320.0)
    assert len(losses) == 2 and not refused


def test_two_calls_of_one_day_never_share_the_same_shares():
    calls = [short_call(client_id="cmb-1"), short_call(client_id="cmb-2")]
    losses, refused = _all(calls, CALLS, cash=0.0, positions={"AAPL.US": 150.0})
    assert list(losses) == ["cmb-1"] and "no limit" in refused["cmb-2"]
    losses, _ = _all(calls, CALLS, cash=0.0, positions={"AAPL.US": 200.0})
    assert len(losses) == 2


def test_a_covered_call_the_account_holds_needs_no_cash():
    held = {"AAPL.US": 100.0, "AAPL.US:2026-05-15:C:110": -1.0}
    losses, refused = _all([spread("MSFT.US")], cash=160.0, positions=held)
    assert len(losses) == 1, refused
    bare = {"AAPL.US": 40.0, "AAPL.US:2026-05-15:C:110": -1.0}
    losses, refused = _all([spread("MSFT.US")], cash=160.0, positions=bare)
    assert not losses and "of cash is free" in refused["cmb-MSFT.US"]


def test_a_strategy_never_works_at_the_naked_level():
    assert strategy_level("naked") == "spreads"
    assert strategy_level("covered") == "covered"
