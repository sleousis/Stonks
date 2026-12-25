"""A stored rank test run again (REQ-LEAD-RANK-10): the same numbers on
unchanged data, else the changed tickers and the size of the drift."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, ValidationError
from stonks.app.factors import FactorService, RankTestRequest
from stonks.store.lake import DuckDBLake
from tests.integration.app.test_factors_service import seed_factor_lake


@pytest.fixture
def service(settings) -> FactorService:
    seed_factor_lake(settings.lake.path)
    return FactorService(AppContext(settings))


REQUEST = RankTestRequest(
    factor="ROC5", universe_id="fac", start=date(2025, 9, 1), end=date(2026, 3, 31),
    n_buckets=5, every_bars=10, benchmark="FAC00.US",
)  # fmt: skip


def _last_run(service: FactorService) -> str:
    from stonks.lab.research_trials import RANK_TEST_CLASS
    from stonks.lab.trials import TrialLedger

    with service._ctx.state() as state:
        return TrialLedger(state, service._ctx.settings.registry.artifacts_dir).runs(
            RANK_TEST_CLASS
        )[0]["id"]


def _restate(service: FactorService, ticker: str, factor: float) -> None:
    """A vendor correction: every close of ``ticker`` from 2026-01-02 on."""
    lake = DuckDBLake(service._ctx.settings.lake.path)
    try:
        bars = lake.get_prices(ticker, date(2026, 1, 2), date(2026, 4, 1))
        bars["ticker"] = ticker
        for col in ("open", "high", "low", "close", "adj_close"):
            bars[col] = bars[col] * factor
        lake.upsert_prices(bars)
    finally:
        lake.close()


def test_a_rerun_on_unchanged_data_gives_the_same_numbers(service):
    service.rank_test(REQUEST)
    check = service.verify_rank_test(_last_run(service))
    assert check.moved is False
    assert check.data_changed is False
    assert check.changed_tickers == []
    assert check.drifts == [] and check.max_drift == 0.0
    assert check.code_changed is False
    assert check.factor == "ROC5"


def test_changed_vendor_data_names_the_tickers_and_the_drift(service):
    service.rank_test(REQUEST)
    run_id = _last_run(service)
    _restate(service, "FAC03.US", 1.4)
    check = service.verify_rank_test(run_id)
    assert check.data_changed is True
    assert check.changed_tickers == ["FAC03.US"]
    assert check.moved is True
    assert check.max_drift > 0
    assert any(d.name.startswith("bucket") for d in check.drifts)
    # the rerun is not a new trial
    from stonks.lab.research_trials import RANK_TEST_CLASS
    from stonks.lab.trials import TrialLedger

    with service._ctx.state() as state:
        ledger = TrialLedger(state, service._ctx.settings.registry.artifacts_dir)
        assert len(ledger.runs(RANK_TEST_CLASS)) == 1


def test_only_stored_rank_tests_can_be_rerun(service):
    with pytest.raises(NotFoundError):
        service.verify_rank_test("lab_nope")
    from stonks.lab.trials import LabRunSpec, TrialLedger

    with service._ctx.state() as state:
        state.migrate()
        ledger = TrialLedger(state, service._ctx.settings.registry.artifacts_dir)
        other = ledger.start_run(LabRunSpec(strategy_class="x:Y", tuner="grid", budget=1))
    with pytest.raises(ValidationError):
        service.verify_rank_test(other)
