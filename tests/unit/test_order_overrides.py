"""One-time admin overrides of a blocked manual order (REQ-PORT-PRE-11):
granted with a reason, audited, used once, never changing the limit.
UP.US closes at 100 and the book holds 10,000 in cash."""

from __future__ import annotations

import sqlite3
from datetime import timedelta

import pytest

from stonks.config import RiskPolicy
from stonks.production import send_lock
from stonks.production.manual import ManualOrderBusy, ManualOrderRefused, place_manual_order
from stonks.production.order_overrides import (
    OverrideRefused,
    grant_override,
    list_overrides,
)
from tests.integration.test_send_lock import held_elsewhere
from tests.unit import test_manual_orders as base
from tests.unit.test_manual_orders import NOW, _book, _order

lake, state, owner, portfolio_id, tick = (
    base.lake, base.state, base.owner, base.portfolio_id, base.tick,
)  # fmt: skip

#: At most 10% of the book in one ticker: 10 shares of UP.US.
STRICT = RiskPolicy(max_weight_per_ticker=0.10)


def grant(state, portfolio_id, **kw):
    args = {
        "portfolio_id": portfolio_id,
        "ticker": "UP.US",
        "side": "buy",
        "max_quantity": 30.0,
        "rule": "max_weight_per_ticker",
        "reason": "rebalancing into a known position",
        "actor": "user:admin",
        "now": NOW,
    }
    return grant_override(state, **(args | kw))


def place(state, lake, tick, portfolio_id, owner, **kw):
    book = _book(portfolio_id, owner, risk=kw.pop("risk", STRICT))
    order = _order(portfolio_id, owner, quantity=30.0, **kw)
    return place_manual_order(state, lake, order, book, tick, now=kw.get("now", NOW))


def test_pre11_without_an_override_the_rule_blocks(state, lake, tick, portfolio_id, owner):
    with pytest.raises(ManualOrderRefused, match="allow 10"):
        place(state, lake, tick, portfolio_id, owner)


def test_pre11_an_override_lets_the_order_through_once_and_is_audited(
    state, lake, tick, portfolio_id, owner
):
    granted = grant(state, portfolio_id)
    out = place(state, lake, tick, portfolio_id, owner, override_id=granted.id)
    assert out.status == "filled" and out.quantity == 30.0
    [used] = list_overrides(state, portfolio_id)
    assert used.used_by_order == out.client_id and used.used_at == NOW
    actions = [
        r["action"]
        for r in state.sql(
            "SELECT action FROM audit_log WHERE target_id = ? ORDER BY id", [granted.id]
        )
    ]
    assert actions == ["order.override.grant", "order.override.use"]
    # the waived rule's own adjustment is kept on the order's decision
    import json

    row = state.sql("SELECT decision_context_json FROM orders WHERE client_id = ?", [out.client_id])
    context = json.loads(row[0]["decision_context_json"])
    assert context["override"]["id"] == granted.id
    assert context["override"]["waived"][0]["rule"] == "max_weight_per_ticker"
    # once only
    with pytest.raises(ManualOrderRefused, match="already used"):
        place(state, lake, tick, portfolio_id, owner, override_id=granted.id)


def test_pre11_the_override_never_changes_the_limit(state, lake, tick, portfolio_id, owner):
    granted = grant(state, portfolio_id)
    place(state, lake, tick, portfolio_id, owner, override_id=granted.id)
    assert STRICT.max_weight_per_ticker == 0.10
    with pytest.raises(ManualOrderRefused, match="the risk rules"):
        place(state, lake, tick, portfolio_id, owner, ticker="FLAT.US")


def test_pre11_an_order_held_by_another_send_does_not_use_it(
    state, lake, tick, portfolio_id, owner, monkeypatch
):
    monkeypatch.setattr(send_lock, "SEND_WAIT_SECONDS", 0.1)
    granted = grant(state, portfolio_id)
    broker = base.WorkingBroker(cash=10_000.0)
    book = _book(portfolio_id, owner, risk=STRICT, broker=broker)
    order = _order(portfolio_id, owner, quantity=30.0, override_id=granted.id)
    with held_elsewhere(state.path, portfolio_id), pytest.raises(ManualOrderBusy):
        place_manual_order(state, lake, order, book, tick, now=NOW)
    [unused] = list_overrides(state, portfolio_id)
    assert unused.used_at is None and broker.orders == {}
    # and the same call goes through once the other send has ended
    assert place_manual_order(state, lake, order, book, tick, now=NOW).status == "pending"


def test_pre11_a_preview_does_not_use_it(state, lake, tick, portfolio_id, owner):
    granted = grant(state, portfolio_id)
    book = _book(portfolio_id, owner, risk=STRICT)
    order = _order(portfolio_id, owner, quantity=30.0, override_id=granted.id)
    out = place_manual_order(state, lake, order, book, tick, now=NOW, preview=True)
    assert out.quantity == 30.0
    assert list_overrides(state, portfolio_id)[0].used_at is None


@pytest.mark.parametrize(
    ("kw", "match"),
    [
        ({"quantity": 31.0}, "at most 30"),
        ({"ticker": "FLAT.US"}, "not this order"),
        ({"now": NOW + timedelta(hours=2)}, "expired"),
        ({"override_id": "ovr_nope"}, "no override"),
    ],
)
def test_pre11_an_override_that_does_not_fit_is_refused(
    state, lake, tick, portfolio_id, owner, kw, match
):
    granted = grant(state, portfolio_id)
    kw = {"override_id": granted.id} | kw
    quantity = kw.pop("quantity", 30.0)
    now = kw.pop("now", NOW)
    book = _book(portfolio_id, owner, risk=STRICT)
    order = _order(portfolio_id, owner, quantity=quantity, **kw)
    with pytest.raises(ManualOrderRefused, match=match):
        place_manual_order(state, lake, order, book, tick, now=now)


def test_pre11_only_pre_trade_limits_may_be_waived(state, portfolio_id):
    with pytest.raises(OverrideRefused, match="cannot be overridden"):
        grant(state, portfolio_id, rule="cash_buffer")
    with pytest.raises(OverrideRefused, match="cannot be overridden"):
        grant(state, portfolio_id, rule="circuit_breaker")
    with pytest.raises(OverrideRefused, match="no portfolio"):
        grant(state, "pf_missing")


def test_pre11_an_override_row_is_never_deleted_or_edited(state, portfolio_id):
    granted = grant(state, portfolio_id)
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        state.execute("DELETE FROM order_overrides WHERE id = ?", [granted.id])
    with pytest.raises(sqlite3.DatabaseError, match="never edited"):
        state.execute("UPDATE order_overrides SET max_quantity = 1e9 WHERE id = ?", [granted.id])
