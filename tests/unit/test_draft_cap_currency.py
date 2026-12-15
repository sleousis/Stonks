"""CHAT-SAFE-23: the envelope caps state their currency, and a draft in
another currency is converted at a dated FX rate before the check. With no
stored rate the cap cannot be checked, so the draft is refused."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.production.order_drafts import DraftRefused, Envelope, create_draft
from tests.unit import test_manual_orders as _shared
from tests.unit.test_order_drafts import _req

NOW = _shared.NOW
lake = _shared.lake
state = _shared.state
owner = _shared.owner
portfolio_id = _shared.portfolio_id


def _quote_in(lake, ticker: str, currency: str) -> None:
    lake.con.execute("UPDATE instruments SET currency = ? WHERE id = ?", [currency, ticker])


def _rate(lake, base: str, quote: str, day: date, rate: float) -> None:
    lake.upsert_fx_rates(
        pd.DataFrame(
            [
                {
                    "base_currency": base,
                    "quote_currency": quote,
                    "observation_date": day,
                    "rate": rate,
                    "source": "test",
                }
            ]
        )
    )


def test_a_usd_draft_is_checked_against_eur_caps_at_a_dated_rate(state, lake, owner, portfolio_id):
    _quote_in(lake, "UP.US", "USD")
    _rate(lake, "EUR", "USD", date(2026, 4, 1), 1.25)  # 1 USD = 0.8 EUR
    env = Envelope(max_order_notional=900.0, cap_currency="EUR")
    draft, _ = create_draft(state, lake, _req(owner, portfolio_id), env, now=NOW)
    row = state.sql("SELECT * FROM order_drafts WHERE id = ?", [draft.id])[0]
    assert draft.notional == pytest.approx(1000.0)  # 10 x 100 USD
    assert row["instrument_currency"] == "USD" and row["cap_currency"] == "EUR"
    assert row["fx_rate"] == pytest.approx(0.8) and row["fx_rate_date"] == "2026-04-01"
    assert row["converted_notional"] == pytest.approx(800.0)


def test_the_cap_refusal_names_the_currency_and_the_converted_amount(
    state, lake, owner, portfolio_id
):
    _quote_in(lake, "UP.US", "USD")
    _rate(lake, "EUR", "USD", date(2026, 4, 1), 1.25)
    env = Envelope(max_order_notional=700.0, cap_currency="EUR")
    with pytest.raises(DraftRefused, match=r"800\.00 EUR .*per-order cap 700\.00 EUR"):
        create_draft(state, lake, _req(owner, portfolio_id), env, now=NOW)


def test_the_daily_cap_adds_converted_amounts(state, lake, owner, portfolio_id):
    _quote_in(lake, "UP.US", "USD")
    _rate(lake, "EUR", "USD", date(2026, 4, 1), 1.25)
    env = Envelope(max_day_notional=1700.0, cap_currency="EUR")
    create_draft(state, lake, _req(owner, portfolio_id), env, now=NOW)  # 800 EUR
    create_draft(state, lake, _req(owner, portfolio_id, retry_key="k2"), env, now=NOW)  # 1600
    with pytest.raises(DraftRefused, match=r"2,400\.00 EUR.*daily cap 1,700\.00 EUR"):
        create_draft(state, lake, _req(owner, portfolio_id, retry_key="k3"), env, now=NOW)


def test_no_stored_rate_refuses_the_draft(state, lake, owner, portfolio_id):
    _quote_in(lake, "UP.US", "USD")
    env = Envelope(max_order_notional=5000.0, cap_currency="EUR")
    with pytest.raises(DraftRefused, match="no FX rate from USD to EUR"):
        create_draft(state, lake, _req(owner, portfolio_id), env, now=NOW)
    assert state.sql("SELECT COUNT(*) AS n FROM order_drafts")[0]["n"] == 0


def test_a_draft_in_the_cap_currency_needs_no_rate(state, lake, owner, portfolio_id):
    _quote_in(lake, "UP.US", "EUR")
    env = Envelope(max_order_notional=5000.0, cap_currency="EUR")
    draft, _ = create_draft(state, lake, _req(owner, portfolio_id), env, now=NOW)
    row = state.sql("SELECT * FROM order_drafts WHERE id = ?", [draft.id])[0]
    assert row["fx_rate"] is None and row["converted_notional"] == pytest.approx(1000.0)
    assert row["cap_currency"] == "EUR"


def test_without_caps_nothing_is_converted(state, lake, owner, portfolio_id):
    _quote_in(lake, "UP.US", "USD")
    draft, _ = create_draft(state, lake, _req(owner, portfolio_id), Envelope(), now=NOW)
    row = state.sql("SELECT * FROM order_drafts WHERE id = ?", [draft.id])[0]
    assert row["cap_currency"] is None and row["converted_notional"] is None
