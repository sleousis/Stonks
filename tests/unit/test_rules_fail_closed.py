"""Rules and constructors fail closed (REQ-PORT-RULE-18, REQ-PORT-CON-17).

A risk rule that raises drops the opening orders of its book, names the
rule and the error, and lets the book's closes through the other rules. A
constructor that raises, or returns non-finite or (long-only) negative
weights, fails only its own book and names the constructor.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import date

import pytest

from stonks.config import RiskPolicy
from stonks.core.types import Order, Portfolio
from stonks.portfolio.base import ConstructorSettings, TargetBook
from stonks.portfolio.pipeline import (
    BookInput,
    ConstructionSettings,
    ConstructorFailed,
    MarketView,
    build_orders,
)
from stonks.production import rules as _rules
from stonks.production.risk import apply_risk
from stonks.production.rules import OrderRule, RiskAdjustment, RiskContext, RiskRule
from tests.fixtures.risk_rules import buy, sell

PRICES = {"A": 10.0, "B": 20.0, "H": 5.0}
HELD = Portfolio(cash=10_000.0, positions={"H": 100.0})


class _BoomBatch(RiskRule):
    name = "boom_batch"
    order = 3

    def apply(
        self, orders: Sequence[Order], ctx: RiskContext
    ) -> tuple[list[Order], list[RiskAdjustment]]:
        raise RuntimeError("bad data")


class _BoomOrder(OrderRule):
    name = "boom_order"
    order = 45

    def check(self, order, qty, book, ctx, record):
        raise ZeroDivisionError("division by zero")


class _Halve(RiskRule):
    """A later rule that still runs: halves every sell, so we can see the
    closes went through the other rules."""

    name = "halve_sells"
    order = 90

    def apply(self, orders, ctx):
        return [o if o.side == "buy" else replace(o, quantity=o.quantity / 2) for o in orders], []


def _with_rules(monkeypatch: pytest.MonkeyPatch, *extra: RiskRule) -> None:
    real = _rules.registered_rules()

    def rules() -> list[RiskRule]:
        return sorted([*real, *extra], key=lambda r: (r.order, r.name))

    monkeypatch.setattr(_rules, "registered_rules", rules)


def _run(orders: list[Order]):
    return apply_risk(orders, HELD, PRICES, dict.fromkeys(PRICES, "equity"), RiskPolicy())


@pytest.mark.parametrize("boom", [_BoomBatch(), _BoomOrder()], ids=["batch", "order"])
def test_a_raising_rule_drops_opening_orders_and_names_itself(monkeypatch, boom):
    _with_rules(monkeypatch, boom)
    result = _run([buy("A", 10), buy("B", 5), sell("H", 40)])
    assert [o.ticker for o in result.orders] == ["H"]
    assert result.orders[0].quantity == 40
    dropped = [a for a in result.adjustments if a.rule == boom.name]
    assert sorted(a.ticker for a in dropped) == ["A", "B"]
    assert all(a.adjusted_quantity == 0 for a in dropped)
    assert all("failed" in a.reason and boom.name in a.reason for a in dropped)
    assert list(result.failed_rules) == [boom.name]
    assert type(boom).__name__ != result.failed_rules[boom.name]
    assert ("bad data" in result.failed_rules[boom.name]) or (
        "division by zero" in result.failed_rules[boom.name]
    )


def test_closes_still_pass_the_other_rules_after_a_failure(monkeypatch):
    _with_rules(monkeypatch, _BoomBatch(), _Halve())
    result = _run([buy("A", 10), sell("H", 40)])
    [close] = result.orders
    assert close.ticker == "H" and close.quantity == 20


def test_the_sell_within_position_clip_still_runs_on_closes_after_a_failure(monkeypatch):
    _with_rules(monkeypatch, _BoomOrder())
    result = _run([sell("H", 400)])
    [close] = result.orders
    assert close.quantity == 100


def test_without_a_failure_nothing_is_listed(monkeypatch):
    result = _run([buy("A", 10)])
    assert result.failed_rules == {}


# ---- constructors (REQ-PORT-CON-17) ------------------------------------------


class _FakeConstructor:
    name = "fake_ctor"

    def __init__(self, weights=None, raises: Exception | None = None, long_only=True):
        self.settings = ConstructorSettings(long_only=long_only)
        self._weights = weights or {}
        self._raises = raises

    def normalization(self) -> str:
        return "rank"

    def target_weights(self, inp):
        if self._raises is not None:
            raise self._raises
        book = TargetBook()
        book.weights.update(self._weights)  # bypass the finite check, as a buggy one could
        return book


def _build(monkeypatch, ctor) -> object:
    monkeypatch.setattr(ConstructionSettings, "build", lambda self: ctor)
    return build_orders(
        {"s": {"A": 1.0, "B": 0.5}},
        BookInput(
            portfolio=HELD,
            construction=ConstructionSettings(method="equal_weight_top_n"),
        ),
        MarketView(as_of=date(2026, 3, 20), prices=PRICES),
    )


@pytest.mark.parametrize(
    ("ctor", "words"),
    [
        (_FakeConstructor(raises=RuntimeError("solver blew up")), "solver blew up"),
        (_FakeConstructor(weights={"A": float("nan")}), "non-finite"),
        (_FakeConstructor(weights={"A": float("inf")}), "non-finite"),
        (_FakeConstructor(weights={"A": -0.2}), "negative"),
    ],
    ids=["raises", "nan", "inf", "negative"],
)
def test_a_bad_constructor_fails_its_book_and_names_itself(monkeypatch, ctor, words):
    with pytest.raises(ConstructorFailed) as err:
        _build(monkeypatch, ctor)
    message = str(err.value)
    assert "equal_weight_top_n" in message and words in message
    assert err.value.constructor == "equal_weight_top_n"


def test_negative_weights_are_fine_in_a_long_short_constructor(monkeypatch):
    from stonks.portfolio.pipeline import _checked_targets

    ctor = _FakeConstructor(weights={"A": 0.3, "B": -0.2}, long_only=False)
    book = _checked_targets(ctor, None, "ls_ctor")  # type: ignore[arg-type]
    assert book.weights == {"A": 0.3, "B": -0.2}
