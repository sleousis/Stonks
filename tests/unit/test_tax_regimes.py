"""Tax regimes per jurisdiction (REQ-BOOKS-TAX-16, -17, -19, -26): Cyprus
exempts gains on listed securities and charges the Special Defence
Contribution on a domiciled person's dividends at the rate of the
dividend's year; rates carry the year they apply to."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from stonks.core.jurisdictions import JURISDICTIONS, rules_region
from stonks.tax.lots import TaxFill, TaxSettings
from stonks.tax.preview import preview_trade, year_tax
from stonks.tax.regimes import (
    crypto_rate,
    dividend_contribution,
    rate_for_year,
    regime,
    registered_regimes,
)
from stonks.tax.settings import TaxConfig, TaxRates, TaxRatesConfig


def _fill(i: int, side: str, qty: float, price: float, day: date) -> TaxFill:
    return TaxFill(
        id=i,
        ticker="AAPL.US",
        side=side,  # type: ignore[arg-type]
        quantity=qty,
        price=price,
        fee=0.0,
        filled_at=datetime(day.year, day.month, day.day, tzinfo=UTC),
        currency="USD",
    )


def test_cyprus_is_its_own_jurisdiction_and_uses_eu_account_rules() -> None:
    assert "cy" in JURISDICTIONS
    assert rules_region("cy") == "eu"
    assert rules_region("us") == "us"
    assert {r.jurisdiction for r in registered_regimes()} == set(JURISDICTIONS)


def test_cyprus_names_the_exemption_and_the_adviser_note() -> None:
    cy = regime("cy")
    assert cy.gains_exempt
    assert cy.exemption and "listed" in cy.exemption.lower()
    assert cy.adviser_note and "adviser" in cy.adviser_note.lower()
    assert not regime("us").gains_exempt


def test_cyprus_gains_stay_out_of_the_estimate() -> None:
    fills = [
        _fill(1, "buy", 10, 100.0, date(2026, 1, 5)),
        _fill(2, "sell", 10, 150.0, date(2026, 3, 5)),
    ]
    rates = TaxRatesConfig()
    got = year_tax(fills, TaxSettings(jurisdiction="cy"), rates, year=2026)
    assert got.short_term_gain == pytest.approx(500.0)
    assert got.estimated_tax == 0.0
    assert got.exempt is True
    eu = year_tax(fills, TaxSettings(jurisdiction="eu"), rates, year=2026)
    assert eu.estimated_tax > 0 and eu.exempt is False


def test_cyprus_preview_owes_nothing_on_a_gain() -> None:
    fills = [_fill(1, "buy", 10, 100.0, date(2026, 1, 5))]
    got = preview_trade(
        fills,
        TaxSettings(jurisdiction="cy"),
        TaxRatesConfig(),
        ticker="AAPL.US",
        side="sell",
        quantity=10,
        price=150.0,
        when=datetime(2026, 3, 5, tzinfo=UTC),
    )
    assert got.realized_gain == pytest.approx(500.0)
    assert got.estimated_tax == 0.0
    assert got.after_tax_proceeds == pytest.approx(1500.0)


def test_sdc_rate_follows_the_dividend_year_and_domicile() -> None:
    cfg = TaxConfig()
    assert dividend_contribution("cy", "domiciled", 2025, cfg.sdc_rates) == pytest.approx(0.17)
    assert dividend_contribution("cy", "domiciled", 2026, cfg.sdc_rates) == pytest.approx(0.05)
    assert dividend_contribution("cy", "domiciled", 2031, cfg.sdc_rates) == pytest.approx(0.05)
    assert dividend_contribution("cy", "non_domiciled", 2025, cfg.sdc_rates) == 0.0
    # no SDC outside Cyprus, whatever the domicile setting says
    assert dividend_contribution("eu", "domiciled", 2025, cfg.sdc_rates) == 0.0


def test_rate_for_year_takes_the_latest_start_on_or_before_the_year() -> None:
    table = {2014: 0.17, 2026: 0.05}
    assert rate_for_year(table, 2010) == 0.17  # before the first: the first
    assert rate_for_year(table, 2025) == 0.17
    assert rate_for_year(table, 2026) == 0.05
    with pytest.raises(ValueError):
        rate_for_year({}, 2026)


def test_rates_carry_the_year_they_apply_to() -> None:
    rates = TaxRatesConfig(
        us=TaxRates(
            short_term=0.32,
            long_term=0.15,
            years={2024: {"short_term": 0.35, "long_term": 0.20}},  # type: ignore[dict-item]
        )
    )
    assert rates.for_jurisdiction("us", 2023).short_term == 0.32
    assert rates.for_jurisdiction("us", 2024).long_term == 0.20
    assert rates.for_jurisdiction("us", 2026).short_term == 0.35
    assert rates.for_jurisdiction("us").short_term == 0.32
    fills = [
        _fill(1, "buy", 10, 100.0, date(2023, 1, 5)),
        _fill(2, "sell", 10, 200.0, date(2024, 3, 5)),
    ]
    got = year_tax(fills, TaxSettings(jurisdiction="us"), rates, year=2024)
    assert got.rates.long_term == 0.20
    assert got.estimated_tax == pytest.approx(1000.0 * 0.20)


def test_sdc_rates_are_bounded() -> None:
    with pytest.raises(ValidationError):
        TaxConfig(sdc_rates={2026: 1.5})


CRYPTO = {"crypto": {"AAPL.US"}, "crypto_rates": {2026: 0.08}}


def test_cyprus_taxes_crypto_apart_from_2026() -> None:
    """REQ-BOOKS-TAX-18."""
    table = {2026: 0.08}
    assert crypto_rate("cy", 2026, table) == crypto_rate("cy", 2027, table) == 0.08
    assert crypto_rate("cy", 2025, table) is None
    assert crypto_rate("eu", 2026, table) is None
    fills = [
        _fill(1, "buy", 10, 100.0, date(2025, 1, 5)),
        _fill(2, "sell", 5, 150.0, date(2025, 3, 5)),
        _fill(3, "sell", 5, 150.0, date(2026, 3, 5)),
    ]
    cy = TaxSettings(jurisdiction="cy")
    got = year_tax(fills, cy, TaxRatesConfig(), year=2026, **CRYPTO)  # type: ignore[arg-type]
    assert (got.crypto_rate, got.crypto_disposals, got.disposals) == (0.08, 1, 0)
    assert got.crypto_gain == pytest.approx(250.0) and got.crypto_tax == pytest.approx(20.0)
    assert got.estimated_tax == got.short_term_gain == got.long_term_gain == 0.0
    old = year_tax(fills, cy, TaxRatesConfig(), year=2025, **CRYPTO)  # type: ignore[arg-type]
    assert old.crypto_rate is None and old.crypto_tax == 0.0
    assert old.short_term_gain == pytest.approx(250.0)


def test_a_crypto_loss_owes_nothing_and_the_preview_uses_the_flat_rate() -> None:
    fills = [_fill(1, "buy", 10, 100.0, date(2026, 1, 5))]
    cy = TaxSettings(jurisdiction="cy")

    def preview(price: float):
        return preview_trade(
            fills,
            cy,
            TaxRatesConfig(),
            ticker="AAPL.US",
            side="sell",
            quantity=10,
            price=price,
            when=datetime(2026, 3, 5, tzinfo=UTC),
            **CRYPTO,  # type: ignore[arg-type]
        )

    up, down = preview(150.0), preview(50.0)
    assert up.estimated_tax == up.year_tax_change == pytest.approx(40.0)
    assert up.exempt is False and up.rates.short_term == 0.08
    assert down.estimated_tax == down.year_tax_change == 0.0


def test_crypto_rates_are_bounded() -> None:
    with pytest.raises(ValidationError, match="crypto_rates needs"):
        TaxConfig(crypto_rates={})
    assert TaxConfig().crypto_rates == {2026: 0.08}
