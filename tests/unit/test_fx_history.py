"""FX rate versions, stale rates, the pairs the portfolios need and the
health check on them (REQ-BOOKS-FX-6, REQ-BOOKS-FX-8, REQ-BOOKS-FX-9)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pandas as pd
import pytest

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.core.countries import isin_country, payer_country
from stonks.fx import is_stale, load_fx_rates, rate_age
from stonks.fx.needs import missing_conversions, needed_conversions, pairs_to_load
from stonks.ingest.pipeline import _rows_to_df
from stonks.ingest.schemas import TickerProfile
from stonks.production.data_checks import fx_rates_check
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState

DAY = date(2025, 1, 2)
TODAY = date(2026, 3, 4)
NOW = datetime(2026, 3, 4, 12, tzinfo=UTC)


@pytest.fixture
def lake(tmp_path):
    with DuckDBLake(tmp_path / "l.duckdb") as lake:
        lake.migrate()
        yield lake


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "s.sqlite") as state:
        state.migrate()
        yield state


def _put(lake, rate: float, known_at: datetime, *, day: date = DAY, pair=("EUR", "USD")) -> None:
    lake.upsert_fx_rates(
        pd.DataFrame(
            [
                {
                    "base_currency": pair[0],
                    "quote_currency": pair[1],
                    "observation_date": day,
                    "rate": rate,
                    "source": "fake",
                }
            ]
        ),
        known_at=known_at,
    )


def _book(state, base: str, ticker: str, *, name: str = "A", qty: float = 5) -> str:
    users = UserRepository(state)
    user = users.create(
        display_name=name, role=Role.TRADER, actor="service:test", email=f"{name}@example.com"
    )
    pid = PortfolioRepository(state).create(Scope(user_id=user.id, role=Role.TRADER), name=name).id
    state.execute("UPDATE portfolios SET base_currency = ? WHERE id = ?", [base, pid])
    state.execute(
        "INSERT INTO portfolio_snapshots (taken_at, as_of, cash, positions_json, total_value,"
        " portfolio_id) VALUES ('2026-03-03', '2026-03-03', 0, ?, 1, ?)",
        [json.dumps({ticker: qty}), pid],
    )
    return pid


def test_a_later_revision_leaves_past_reads_alone(lake):
    _put(lake, 1.10, datetime(2025, 1, 2, 22, tzinfo=UTC))
    _put(lake, 1.11, datetime(2025, 1, 4, tzinfo=UTC))  # the vendor settles the close
    _put(lake, 1.30, datetime(2025, 6, 1, tzinfo=UTC))  # a revision months later
    assert load_fx_rates(lake, {"EUR", "USD"}).rate("EUR", "USD", DAY) == pytest.approx(1.11)

    def known(at: datetime) -> float | None:
        return load_fx_rates(lake, {"EUR", "USD"}, known_at=at).rate("EUR", "USD", DAY)

    assert known(datetime(2025, 1, 3, tzinfo=UTC)) == pytest.approx(1.10)
    assert known(datetime(2026, 1, 1, tzinfo=UTC)) == pytest.approx(1.30)
    assert known(datetime(2024, 1, 1, tzinfo=UTC)) is None
    # sending the same rate again adds no version
    _put(lake, 1.30, datetime(2025, 7, 1, tzinfo=UTC))
    assert lake.sql("SELECT COUNT(*) AS n FROM fx_rates_versions")["n"][0] == 3


def test_history_loaded_late_is_usable(lake):
    _put(lake, 1.10, datetime(2026, 1, 1, tzinfo=UTC))
    assert load_fx_rates(lake, {"EUR", "USD"}).rate("EUR", "USD", DAY) == pytest.approx(1.10)


def test_the_age_of_a_rate_counts_business_days():
    friday = date(2026, 2, 27)
    assert rate_age(friday, date(2026, 3, 1)) == 0  # Sunday
    assert rate_age(friday, date(2026, 3, 2)) == 1
    assert not is_stale(friday, date(2026, 3, 6))  # 5 business days
    assert is_stale(friday, date(2026, 3, 9))
    assert not is_stale(None, TODAY)


def test_the_pairs_the_portfolios_need(lake, state):
    lake.upsert_instrument_profile(
        _rows_to_df(
            [
                TickerProfile(id="UP.US", name="Up", asset_class="equity", currency="USD"),
                TickerProfile(id="VOD.LSE", name="Vod", asset_class="equity", currency="GBX"),
                TickerProfile(id="7203.TSE", name="Car", asset_class="equity", currency="JPY"),
            ]
        )
    )
    _book(state, "EUR", "UP.US", name="a")
    _book(state, "EUR", "VOD.LSE", name="b")
    _book(state, "USD", "7203.TSE", name="c")
    _book(state, "USD", "UP.US", name="d")  # its own currency
    _book(state, "USD", "VOD.LSE", name="e", qty=0)  # nothing held
    needed = needed_conversions(state, lake, today=TODAY)
    assert needed == [("GBP", "EUR"), ("JPY", "USD"), ("USD", "EUR")]

    _put(lake, 1.1, NOW, day=date(2026, 3, 3))
    assert pairs_to_load(lake, needed) == {
        ("EUR", "USD"): date(2026, 2, 21),
        ("GBP", "USD"): None,
        ("USD", "JPY"): None,
    }
    missing = missing_conversions(lake, needed, today=TODAY)
    assert missing == [("GBP", "EUR", None), ("JPY", "USD", None)]

    # one warning for all of them, and it names no portfolio
    check = fx_rates_check(state, lake, NOW)
    assert not check.ok and check.warning and check.name == "fx_rates"
    assert "GBP to EUR (never loaded)" in check.detail and "JPY to USD" in check.detail
    _put(lake, 1.3, NOW, day=date(2026, 3, 3), pair=("GBP", "USD"))
    _put(lake, 150.0, NOW, day=date(2026, 2, 2), pair=("USD", "JPY"))
    assert "JPY to USD (last 2026-02-02)" in fx_rates_check(state, lake, NOW).detail
    _put(lake, 150.0, NOW, day=date(2026, 3, 3), pair=("USD", "JPY"))
    assert fx_rates_check(state, lake, NOW).ok


def test_no_portfolio_needs_no_pair(lake, state):
    assert needed_conversions(state, lake, today=TODAY) == []
    assert pairs_to_load(lake, []) == {} and fx_rates_check(state, lake, NOW).ok


def test_the_country_that_withholds():
    assert isin_country("DE0007164600") == "DE"
    assert isin_country("XS0000000009") is None and isin_country("AAPL.US") is None
    assert payer_country(isin="IE00B4L5Y983", country_iso="US") == "IE"
    assert payer_country(country_iso="FR") == "FR"
    # a receipt's ISIN names the bank's country, so only the address counts
    assert payer_country(isin="US0000000002", security_type="adr") is None
    assert (
        payer_country(isin="US0000000002", security_type="adr", address_country="Denmark") == "DK"
    )
    assert payer_country() is None
