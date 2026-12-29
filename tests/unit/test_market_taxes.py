"""The registry of market taxes and what a trade pays (REQ-LAB-DATA-21)."""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from stonks.backtest.costs import CostModelSettings, Trade
from stonks.backtest.market_taxes import MarketTaxSettings, TaxFacts, market_taxes
from stonks.backtest.market_taxes.base import MarketTax, TaxRate

SHARE = "common_stock"
OFFICIAL = (
    "https://www.legislation.gov.uk/",
    "https://www.gov.uk/",
    "https://www.revenue.ie/",
    "https://www.irishstatutebook.ie/",
    "https://www.legifrance.gouv.fr/",
    "https://bofip.impots.gouv.fr/",
    "https://www.agenziaentrate.gov.it/",
)


def _bps(ticker: str, facts: TaxFacts, day: date | None, side: str = "buy") -> float:
    return MarketTaxSettings(enabled=True, facts={ticker: facts}).bps(ticker, side, day)


def _big(country: str, *years: int, kind: str | None = SHARE) -> TaxFacts:
    return TaxFacts(company_country=country, kind=kind, values_eur=dict.fromkeys(years, 5e9))


def test_the_four_countries_are_found_without_a_list():
    assert set(market_taxes()) >= {"GB", "IE", "FR", "IT"}


def test_each_country_names_its_home_market():
    assert all(tax.home_markets for tax in market_taxes().values())


def test_every_number_names_an_official_page():
    for tax in market_taxes().values():
        rules = [*tax.rates, *tax.kinds, tax.size, tax.listing, tax.venues]
        for rule in rules:
            if rule is not None:
                assert rule.source.startswith(OFFICIAL), (tax.name, rule)


@pytest.mark.parametrize(
    ("ticker", "country", "day", "bps"),
    [
        ("VOD.LSE", "GB", date(1996, 6, 30), 0.0),
        ("VOD.LSE", "GB", date(1996, 7, 1), 50.0),
        ("VOD.LSE", "GB", date(2026, 12, 29), 50.0),
        ("RYA.IR", "IE", date(2020, 1, 2), 100.0),
        ("MC.PA", "FR", date(2012, 7, 31), 0.0),
        ("MC.PA", "FR", date(2012, 8, 1), 20.0),
        ("MC.PA", "FR", date(2016, 12, 31), 20.0),
        ("MC.PA", "FR", date(2017, 1, 1), 30.0),
        ("MC.PA", "FR", date(2025, 3, 31), 30.0),
        ("MC.PA", "FR", date(2025, 4, 1), 40.0),
        ("ENI.MI", "IT", date(2013, 2, 28), 0.0),
        ("ENI.MI", "IT", date(2013, 3, 1), 12.0),
        ("ENI.MI", "IT", date(2014, 1, 1), 10.0),
        ("ENI.MI", "IT", date(2025, 12, 31), 10.0),
        ("ENI.MI", "IT", date(2026, 1, 1), 20.0),
    ],
)
def test_the_rate_of_the_day_is_charged(ticker, country, day, bps):
    assert _bps(ticker, _big(country, day.year), day) == bps


def test_only_buys_are_taxed():
    assert _bps("VOD.LSE", _big("GB"), date(2026, 1, 5), "sell") == 0.0


def test_no_date_means_the_newest_rate():
    assert _bps("MC.PA", _big("FR", 2026), None) == 40.0


def test_the_tax_follows_the_company_not_the_exchange():
    day = date(2026, 1, 5)
    assert _bps("MC.LSE", _big("FR", 2026), day) == 40.0
    assert _bps("AAPL.LSE", TaxFacts(company_country="US", kind=SHARE), day) == 0.0


def test_uk_and_irish_shares_in_new_york_pay_nothing():
    day = date(2026, 1, 5)
    assert _bps("ARM.US", _big("GB"), day) == 0.0
    assert _bps("ACN.US", _big("IE", 2026), day) == 0.0
    assert _bps("STLA.US", _big("IT", 2026), day) == 20.0


def test_etfs():
    assert _bps("ISF.LSE", _big("GB", kind="etf"), date(2014, 4, 27)) == 50.0
    assert _bps("ISF.LSE", _big("GB", kind="etf"), date(2014, 4, 28)) == 0.0
    assert _bps("VUSA.LSE", _big("IE", kind="etf"), date(2026, 1, 5)) == 0.0
    assert _bps("CAC.PA", _big("FR", kind="etf"), date(2026, 1, 5)) == 0.0
    # an investment trust is a company, so its shares are taxed
    assert _bps("SMT.LSE", _big("GB", kind="fund"), date(2026, 1, 5)) == 50.0


def test_receipts():
    day = date(2026, 1, 5)
    assert _bps("AZN.LSE", _big("GB", kind="adr"), day) == 0.0
    assert _bps("SNY.US", _big("FR", 2012, kind="adr"), date(2012, 11, 30)) == 0.0
    assert _bps("SNY.US", _big("FR", 2012, kind="adr"), date(2012, 12, 1)) == 20.0


def test_small_french_and_italian_companies_pay_nothing():
    day = date(2026, 1, 5)
    for country, limit in (("FR", 1e9), ("IT", 5e8)):
        small = TaxFacts(company_country=country, kind=SHARE, values_eur={2026: limit - 1})
        at = TaxFacts(company_country=country, kind=SHARE, values_eur={2026: limit})
        assert _bps("X.PA", small, day) == 0.0
        assert _bps("X.PA", at, day) > 0.0


def test_an_unknown_size_is_charged_and_named():
    facts = TaxFacts(company_country="FR", kind=SHARE, values_eur={2025: 1e8})
    rules = MarketTaxSettings(enabled=True, facts={"X.PA": facts})
    day = date(2026, 1, 5)
    assert rules.bps("X.PA", "buy", day) == 40.0
    assert rules.gap("X.PA", "buy", day) == "size_unknown"
    assert rules.gap("X.PA", "sell", day) is None


def test_a_company_listed_after_the_measuring_day_counts_as_small():
    facts = TaxFacts(company_country="FR", kind=SHARE, listed_on=date(2026, 3, 2))
    assert _bps("X.PA", facts, date(2026, 6, 1)) == 0.0
    assert _bps("X.PA", facts, date(2027, 1, 4)) == 40.0


def test_ireland_spares_small_companies_from_2026_to_2030():
    small = TaxFacts(
        company_country="IE", kind=SHARE, values_eur=dict.fromkeys(range(2020, 2035), 2e8)
    )
    assert _bps("X.IR", small, date(2025, 12, 31)) == 100.0
    assert _bps("X.IR", small, date(2026, 1, 1)) == 0.0
    assert _bps("X.IR", small, date(2030, 12, 31)) == 0.0
    assert _bps("X.IR", small, date(2031, 1, 1)) == 100.0


def test_a_new_uk_listing_pays_nothing_for_three_years():
    def bps(listed: date, day: date) -> float:
        return _bps("X.LSE", TaxFacts(company_country="GB", kind=SHARE, listed_on=listed), day)

    assert bps(date(2025, 11, 26), date(2025, 12, 1)) == 50.0
    assert bps(date(2025, 11, 27), date(2025, 12, 1)) == 0.0
    assert bps(date(2025, 11, 27), date(2028, 11, 26)) == 0.0
    assert bps(date(2025, 11, 27), date(2028, 11, 27)) == 50.0


def test_a_named_ticker_is_exempt():
    rules = MarketTaxSettings(enabled=True, exempt=("AIM.LSE",), facts={"AIM.LSE": _big("GB")})
    assert rules.bps("AIM.LSE", "buy", date(2026, 1, 5)) == 0.0
    assert rules.gap("AIM.LSE", "buy", date(2026, 1, 5)) is None


def test_an_unknown_company_is_not_charged_but_named():
    rules = MarketTaxSettings(enabled=True, facts={"X.LSE": TaxFacts()})
    assert rules.bps("X.LSE", "buy", date(2026, 1, 5)) == 0.0
    assert rules.gap("X.LSE", "buy", date(2026, 1, 5)) == "company_unknown"


def test_an_unknown_kind_is_charged_and_named():
    rules = MarketTaxSettings(enabled=True, facts={"X.LSE": _big("GB", kind=None)})
    assert rules.bps("X.LSE", "buy", date(2026, 1, 5)) == 50.0
    assert rules.gap("X.LSE", "buy", date(2026, 1, 5)) == "kind_unknown"


def test_rates_must_be_in_date_order():
    page = "https://www.gov.uk/x"
    rates = tuple(TaxRate(since=date(y, 1, 1), bps=1.0, source=page) for y in (2020, 2019))
    with pytest.raises(ValidationError):
        MarketTax(country="XX", name="x", label="x", rates=rates)


# ---- the cost model ---------------------------------------------------------------


def _model(base: CostModelSettings, **taxes):
    rules = MarketTaxSettings(enabled=True, facts={"VOD.LSE": _big("GB")}, **taxes)
    return base.model_copy(update={"market_taxes": rules})


BUY = Trade(ticker="VOD.LSE", side="buy", quantity=100.0, price=10.0, day=date(2026, 1, 5))


def test_the_tax_is_in_the_fee_and_apart():
    plain = CostModelSettings.realistic().build().cost(BUY)
    taxed = _model(CostModelSettings.realistic()).build().cost(BUY)
    assert plain.tax == 0.0
    assert taxed.fill_price == plain.fill_price
    assert taxed.tax == pytest.approx(taxed.fill_price * 100.0 * 0.005)
    assert taxed.fee == pytest.approx(plain.fee + taxed.tax)


def test_the_cost_stress_scales_the_tax():
    settings = _model(CostModelSettings())
    assert settings.scaled(2.0).build().cost(BUY).tax == pytest.approx(
        2.0 * settings.build().cost(BUY).tax
    )
    assert settings.scaled(0.0).build().cost(BUY).tax == 0.0


def test_a_tax_alone_is_a_cost():
    settings = _model(CostModelSettings())
    assert not settings.charges_nothing()
    assert settings.build().cost(BUY).fee == pytest.approx(5.0)
    assert CostModelSettings().charges_nothing()


def test_only_shares_are_taxed():
    coin = Trade(ticker="VOD.LSE", side="buy", quantity=1.0, price=10.0, asset_class="crypto")
    assert _model(CostModelSettings()).build().cost(coin).tax == 0.0


def test_the_presets_charge_taxes_and_the_free_one_does_not():
    assert CostModelSettings.realistic().market_taxes.enabled
    assert CostModelSettings.ibkr("tiered").market_taxes.enabled
    # a stored run from before the taxes scores as it did
    assert not CostModelSettings().market_taxes.enabled


def test_the_rules_survive_storage():
    settings = _model(CostModelSettings.realistic())
    assert CostModelSettings.model_validate(settings.model_dump(mode="json")) == settings
