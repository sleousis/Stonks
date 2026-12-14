"""Company figures (value and quality) as rule indicators (REQ-STRAT-STUDIO-22).

They are read through the point-in-time view of the decision (P12): a
report counts from the day after its filing, and a restatement only once
Stonks saw it."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.core.types import Portfolio
from stonks.lab.manifest import strategy_data_tables
from stonks.store.pit import PitSession
from stonks.strategies._common import decision_interval
from stonks.strategies.examples.quality_value import QualityValue
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules import FUNDAMENTAL_KINDS, RuleSpecError, validate_spec
from stonks.strategies.rules.interpreter import evaluate
from stonks.strategies.rules.sample import SampleLake, synthetic_bars
from stonks.strategies.rules.spec import RuleSpec
from tests.unit.test_quality_value import QUARTERS_2023, _prices, _quarter

FILED = date(2024, 2, 1)
TICKER = "AAA.US"


def _cmp(left: str, op: str, right) -> dict:
    side = (
        {"type": "indicator", "id": right}
        if isinstance(right, str)
        else {"type": "constant", "value": right}
    )
    return {"type": "compare", "left": {"type": "indicator", "id": left}, "op": op, "right": side}


def _spec(**overrides) -> dict:
    return {
        "version": 1,
        "indicators": [{"id": "roe", "kind": "roe"}, {"id": "ey", "kind": "earnings_yield"}],
        "entry": _cmp("roe", ">", 0.1),
        "rank": {"by": "ey"},
        **overrides,
    }


def _view(lake, day: date):
    return PitSession(lake).at(
        datetime(day.year, day.month, day.day), decision_interval=Interval.DAY_1
    )


def _score(strategy, lake, day: date, ticker: str = TICKER):
    with decision_interval(Interval.DAY_1):
        return strategy.estimate_return(
            ticker, datetime(day.year, day.month, day.day), _view(lake, day)
        )


@pytest.fixture
def company(lake):
    """Four quarters filed on ``FILED``: TTM net income 40, equity 200 (ROE
    20%), 100 shares at 10 (earnings yield 4%)."""
    _prices(lake, TICKER, 10.0)
    _quarter(lake, TICKER, QUARTERS_2023, filing_date=FILED)
    return lake


def test_every_fundamental_kind_validates():
    assert set(FUNDAMENTAL_KINDS) == {
        "earnings_yield",
        "fcf_yield",
        "roe",
        "gross_margin",
        "leverage",
    }
    for kind in FUNDAMENTAL_KINDS:
        spec = validate_spec(
            _spec(
                indicators=[{"id": "x", "kind": kind}],
                entry=_cmp("x", ">", 0.0),
                rank={"by": "x"},
            )
        )
        assert isinstance(spec, RuleSpec)


def test_company_figures_need_equities_in_the_rules():
    with pytest.raises(RuleSpecError) as exc:
        validate_spec(_spec(universe={"asset_classes": ["crypto"]}))
    assert [i.path for i in exc.value.issues] == ["indicators[0].kind", "indicators[1].kind"]
    assert "equities" in exc.value.issues[0].message


def test_a_report_counts_from_the_day_after_its_filing(company):
    strategy = RuleStrategy({"spec": _spec()})
    assert _score(strategy, company, FILED - timedelta(days=1)) is None
    assert _score(strategy, company, FILED) is None
    assert (_score(strategy, company, FILED + timedelta(days=1)) or 0) > 0


def test_the_figures_are_those_of_quality_value(company):
    day = FILED + timedelta(days=1)
    with decision_interval(Interval.DAY_1):
        figures = QualityValue({}).extract_features(
            TICKER, datetime(day.year, day.month, day.day), _view(company, day)
        )
    for kind in FUNDAMENTAL_KINDS:
        value = figures.values[kind]
        for op, holds in ((">", True), ("<", False)):
            strategy = RuleStrategy(
                {
                    "spec": _spec(
                        indicators=[{"id": "x", "kind": kind}],
                        entry=_cmp("x", op, value - 1e-9),
                        rank={"by": "x"},
                    )
                }
            )
            assert (_score(strategy, company, day) is not None) is holds, kind


def test_a_restatement_counts_once_stonks_saw_it(company):
    """The restated rows keep the old filing date; a decision before Stonks
    saw them still reads the first version."""
    for table in ("income_statement", "balance_sheet", "cash_flow_statement"):
        company.con.execute(
            f"UPDATE {table}_versions SET known_at = CAST(filing_date AS TIMESTAMP)"
        )
    seen = FILED + timedelta(days=20)
    rows = company.get_statement_history("income_statement", TICKER).drop(
        columns=["available_date"]
    )
    rows["net_income"] = -10.0
    company.upsert_income_statement(rows, known_at=datetime(seen.year, seen.month, seen.day, 12))
    strategy = RuleStrategy({"spec": _spec()})
    assert _score(strategy, company, seen - timedelta(days=1)) is not None
    assert _score(strategy, company, seen + timedelta(days=1)) is None


def test_a_filing_can_cross_a_level(company):
    """``crosses_above`` compares with the figure known on the previous bar."""
    _quarter(
        company,
        TICKER,
        [date(2024, 3, 31)],
        filing_date=date(2024, 5, 1),
        net_income=50.0,
    )
    strategy = RuleStrategy({"spec": _spec(entry=_cmp("roe", "crosses_above", 0.3))})
    assert _score(strategy, company, date(2024, 5, 1)) is None
    assert _score(strategy, company, date(2024, 5, 2)) is not None
    assert _score(strategy, company, date(2024, 5, 3)) is None


def test_an_unknown_figure_never_buys_or_sells(lake):
    """No report: ``not (roe > 0.1)`` is unknown too, so nothing fires."""
    _prices(lake, TICKER, 10.0)
    negated = {"type": "not", "condition": _cmp("roe", ">", 0.1)}
    spec = _spec(
        indicators=[{"id": "roe", "kind": "roe"}, {"id": "close", "kind": "close"}],
        entry=negated,
        exit=negated,
        rank={"by": "close"},
    )
    strategy = RuleStrategy({"spec": spec})
    day = date(2024, 3, 1)
    assert _score(strategy, lake, day) is None
    orders = strategy.decide(
        [], Portfolio(cash=0.0, positions={TICKER: 5.0}), {TICKER: 10.0}, datetime(2024, 3, 1)
    )
    assert orders == []


def test_a_price_leg_still_works_beside_an_unknown_figure():
    values = {"roe": (float("nan"), float("nan")), "close": (9.0, 11.0)}
    spec = validate_spec(
        _spec(
            indicators=[{"id": "roe", "kind": "roe"}, {"id": "close", "kind": "close"}],
            entry={"type": "any", "conditions": [_cmp("roe", ">", 0.1), _cmp("close", ">", 10)]},
            exit={"type": "all", "conditions": [_cmp("roe", ">", 0.1), _cmp("close", ">", 10)]},
            rank={"by": "close"},
        )
    )
    assert evaluate(spec.entry, values) is True
    assert evaluate(spec.exit, values) is False


def test_the_run_fingerprint_covers_the_statements_it_reads():
    tables = {"income_statement", "balance_sheet", "cash_flow_statement", "shares_outstanding"}
    assert set(RuleStrategy({"spec": _spec()}).data_tables) == tables
    assert set(strategy_data_tables(RuleStrategy.bind(_spec()))) == tables
    assert set(strategy_data_tables(RuleStrategy, {"spec": _spec()})) == tables
    assert RuleStrategy({}).data_tables == ()
    assert strategy_data_tables(RuleStrategy) == ()


def test_a_lake_without_statements_gives_no_signal():
    frame = synthetic_bars(60)
    strategy = RuleStrategy({"spec": _spec()})
    as_of = pd.Timestamp(frame["timestamp"].iloc[-1]).to_pydatetime()
    assert strategy.estimate_return("S", as_of, SampleLake({"S": frame})) is None
