"""The written comparison a paid statement source needs (REQ-LEAD-HIST-15):
the gain, the price and what the licence allows, before the source is used."""

from __future__ import annotations

import json
from datetime import date

import pandas as pd
import pytest

from stonks.ingest.sources import registry
from stonks.production import source_comparison as sc
from tests.contract.sources.kit import overridden, serves, source_classes

NAMES = [f"T{i:03d}.US" for i in range(100)]
TERMS = {
    "price": 600.0,
    "currency": "EUR",
    "per": "year",
    "family_install": "allowed",
    "licence": "One household may read the data on its own server.",
    "read_in": "the vendor's terms page",
    "read_on": date(2026, 12, 1),
}


def _value(ticker, year, value, *, item="revenue", known=None):
    return {
        "ticker": ticker,
        "frequency": "A",
        "period_end": date(year, 12, 31),
        "line_item": item,
        "value": value,
        "known_on": known,
    }


def _fact(ticker, year, value, version=1):
    return {
        "ticker": ticker,
        "line_item": "revenue",
        "period_start": date(year, 1, 1),
        "period_end": date(year, 12, 31),
        "value": value,
        "version": version,
    }


def test_the_gain_the_loss_and_the_agreement_are_counted():
    candidate = pd.DataFrame(
        [
            _value("T000.US", 2016, 90.0, known=date(2017, 2, 1)),  # stored, not dated here
            _value("T000.US", 2020, 100.0, known=date(2021, 2, 1)),  # as first filed
            _value("T000.US", 2021, 55.0, item="goodwill"),  # only it has this
            _value("T000.US", 2022, 130.0, known=date(2025, 1, 1)),  # not the first filing's
            _value("OTHER.US", 2020, 1.0),
            _value("T000.US", 2010, 1.0),
        ]
    )
    vendor = pd.DataFrame(
        [
            _value("T000.US", 2016, 90.0),
            _value("T000.US", 2020, 105.0),  # filled back
            _value("T000.US", 2019, 80.0),  # the candidate lacks it
        ]
    ).drop(columns="known_on")
    facts = pd.DataFrame(
        [
            _fact("T000.US", 2020, 100.0),
            _fact("T000.US", 2020, 105.0, version=2),
            _fact("T000.US", 2022, 120.0),
        ]
    )
    counts = sc.compare_candidate(
        candidate, vendor, facts, tickers=["T000.US"], first_year=2016, last_year=2025
    )
    assert counts.companies == 1 and counts.years == 7
    assert (counts.held_now, counts.candidate) == (4, 4)
    assert (counts.only_candidate, counts.missing, counts.newly_dated) == (1, 1, 1)
    assert (counts.candidate_checked, counts.candidate_agrees) == (2, 1)
    assert (counts.vendor_checked, counts.vendor_agrees) == (1, 0)


def test_a_file_without_its_columns_is_refused_in_words():
    with pytest.raises(ValueError, match="no line_item, value column"):
        sc.compare_candidate(
            pd.DataFrame({"ticker": [], "frequency": [], "period_end": []}),
            pd.DataFrame(),
            pd.DataFrame(),
            tickers=[],
            first_year=2016,
            last_year=2025,
        )


def _record(source_id="acme", years=10, companies=NAMES, **terms) -> sc.SourceComparison:
    rows = [_value(t, y, 1.0) for t in companies for y in range(2026 - years, 2026)]
    counts = sc.compare_candidate(
        pd.DataFrame(rows),
        pd.DataFrame(columns=["ticker", "frequency", "period_end", "line_item", "value"]),
        pd.DataFrame(),
        tickers=list(companies),
        first_year=2026 - years,
        last_year=2025,
    )
    return sc.SourceComparison(
        source_id=source_id,
        compared_on=date(2026, 12, 1),
        counts=counts,
        terms=sc.SourceTerms.model_validate(TERMS | terms),
    )


def test_a_record_needs_100_companies_10_years_and_a_family_licence():
    assert sc.comparison_gaps(_record()) == []
    text = sc.render_comparison(_record())
    assert "gain: 1,000 values only it has" in text and "600.00 EUR a year" in text
    assert "a family install is allowed" in text and "this record is complete" in text
    short = _record(years=9, companies=NAMES[:99], family_install="unclear")
    assert len(sc.comparison_gaps(short)) == 3
    assert "not enough yet" in sc.render_comparison(short)


def test_a_paid_source_cannot_be_used_without_its_record(tmp_path, monkeypatch):
    class Paid(source_classes()["defillama"]):  # one module, no reader changed
        statement_terms = "paid"

    monkeypatch.setitem(registry._FACTORIES, "acme", lambda cfg: Paid())
    monkeypatch.setattr(sc.require_comparison, "__kwdefaults__", {"records": tmp_path})
    from stonks.config import SourcesConfig

    with pytest.raises(registry.SourceConfigError, match="no written comparison"):
        registry.build_source("acme", SourcesConfig())
    path = tmp_path / "acme.json"
    path.write_text(_record(family_install="not_allowed").model_dump_json(), encoding="utf-8")
    with pytest.raises(registry.SourceConfigError, match="family install"):
        registry.build_source("acme", SourcesConfig())
    path.write_text(_record("other").model_dump_json(), encoding="utf-8")
    with pytest.raises(registry.SourceConfigError, match="record of other"):
        registry.build_source("acme", SourcesConfig())
    path.write_text(_record().model_dump_json(), encoding="utf-8")
    assert registry.build_source("acme", SourcesConfig()).statement_terms == "paid"


def test_every_source_that_gives_statements_says_on_what_terms():
    for source_id, cls in source_classes().items():
        gives = overridden(cls, "fetch_fundamentals") and serves(source_id, "fetch_fundamentals")
        assert (cls.statement_terms != "none") == gives, source_id


def test_every_stored_record_is_complete():
    for path in sc.RECORDS.glob("*.json"):
        record = sc.SourceComparison.model_validate(json.loads(path.read_text(encoding="utf-8")))
        assert record.source_id == path.stem and sc.comparison_gaps(record) == []
