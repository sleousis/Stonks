"""FactorService (roadmap 22.2, 22.3, 22.8): the catalog, formula checks,
values at a date and tear sheets, over a real lake."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date

import numpy as np
import pandas as pd
import pytest

import stonks.app.factors as factors_module
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, ValidationError
from stonks.app.factors import (
    ExpressionCheckRequest,
    FactorBenchRequest,
    FactorService,
    FactorTearSheetRequest,
    FactorValuesRequest,
    RankTestRequest,
)
from stonks.core.cancel import Cancelled
from stonks.factors.cache import ParquetPanelCache
from stonks.store.lake import DuckDBLake

TICKERS = [f"FAC{i:02d}.US" for i in range(12)]


def seed_factor_lake(path) -> None:
    rng = np.random.default_rng(9)
    dates = pd.bdate_range(start="2025-06-02", end="2026-04-01")
    rows = []
    for i, ticker in enumerate(TICKERS):
        closes = 50.0 * np.exp(np.cumsum(rng.normal(0.0002 * i, 0.02, len(dates))))
        for d, c in zip(dates, closes, strict=True):
            rows.append(
                {"ticker": ticker, "date": d.date(), "open": c * 0.998, "high": c * 1.01,
                 "low": c * 0.99, "close": c, "adj_close": c, "volume": 1_000_000}
            )  # fmt: skip
    lake = DuckDBLake(path)
    try:
        lake.migrate()
        lake.upsert_prices(pd.DataFrame(rows))
        lake.upsert_universe_membership(
            pd.DataFrame(
                [
                    {
                        "universe_id": "fac",
                        "ticker": t,
                        "start_date": date(2025, 1, 1),
                        "end_date": None if i < 11 else date(2026, 1, 2),
                    }
                    for i, t in enumerate(TICKERS)
                ]
            )
        )
    finally:
        lake.close()


@pytest.fixture
def service(settings) -> FactorService:
    seed_factor_lake(settings.lake.path)
    return FactorService(AppContext(settings))


def test_catalog_and_filters(service):
    full = service.catalog()
    names = {s.name: s.count for s in full.sets}
    assert names["alpha158"] == 157
    assert len(full.factors) == sum(names.values())
    alpha = service.catalog(set="alpha158")
    assert len(alpha.factors) == 157
    assert all(f.set == "alpha158" for f in alpha.factors)
    value = service.catalog(family="value")
    assert {f.id for f in value.factors} >= {"ebit_tev", "book_to_market"}
    assert all(f.kind == "fundamental" for f in service.catalog(kind="fundamental").factors)
    with pytest.raises(NotFoundError):
        service.catalog(set="nope")


def test_get_one_factor(service):
    view = service.get("mom_12_1")
    assert view.family == "momentum" and view.set == "classic"
    assert view.lookback_bars == 252
    with pytest.raises(NotFoundError):
        service.get("nope")


def test_check_expression(service):
    ok = service.check_expression(ExpressionCheckRequest(expression="Mean($close, 5) / $close"))
    assert ok.ok and ok.canonical == "Div(Mean($close,5),$close)" and ok.lookback_bars == 4
    bad = service.check_expression(ExpressionCheckRequest(expression="Ref($close, -1)"))
    assert not bad.ok and "future" in bad.error
    mixed = service.check_expression(ExpressionCheckRequest(expression="$close > 10"))
    assert not mixed.ok


def test_a_repeated_check_is_answered_from_the_cache(service):
    """REQ-UNIV-FAC-18: the answer depends on the text alone, so typing the
    same formula again costs no parse, and each caller gets its own copy."""
    from stonks.app.factors import _checked

    _checked.cache_clear()
    request = ExpressionCheckRequest(expression="Mean($close, 10) / $close")
    first = service.check_expression(request)
    second = service.check_expression(request)
    assert first == second and first is not second
    assert _checked.cache_info().hits == 1


def test_values_rank_in_the_factor_direction(service):
    view = service.values(
        FactorValuesRequest(factor="low_vol_60", universe=TICKERS, as_of=date(2026, 3, 2))
    )
    assert view.direction == -1
    values = [v.value for v in view.values]
    assert values == sorted(values)  # calmest first
    assert [v.rank for v in view.values] == list(range(1, len(values) + 1))
    by_universe = service.values(
        FactorValuesRequest(factor="KMID", universe_id="fac", as_of=date(2026, 3, 2))
    )
    assert len(by_universe.values) == 11  # FAC11 left the universe on 2026-01-02
    with pytest.raises(ValidationError):
        service.values(
            FactorValuesRequest(factor="$close > 1", universe=TICKERS, as_of=date(2026, 3, 2))
        )
    with pytest.raises(NotFoundError):
        service.values(
            FactorValuesRequest(factor="KMID", universe_id="nope", as_of=date(2026, 3, 2))
        )


def test_request_needs_exactly_one_universe():
    with pytest.raises(ValueError, match="exactly one"):
        FactorValuesRequest(factor="KMID", as_of=date(2026, 3, 2))
    with pytest.raises(ValueError, match="exactly one"):
        FactorValuesRequest(factor="KMID", universe=["A"], universe_id="x", as_of=date(2026, 3, 2))
    with pytest.raises(ValueError, match="before"):
        FactorTearSheetRequest(
            factor="KMID", universe=["A"], start=date(2026, 1, 2), end=date(2026, 1, 1)
        )


def test_tearsheet_through_the_panel_cache(service):
    assert isinstance(service.cache, ParquetPanelCache)
    request = FactorTearSheetRequest(
        factor="ROC5", universe=TICKERS, start=date(2025, 9, 1), end=date(2026, 3, 31),
        horizons=[1, 5], every_bars=5,
    )  # fmt: skip
    view = service.run_tearsheet(request)
    assert view.status == "ok"
    assert view.factor.id == "ROC5" and view.factor.set == "alpha158"
    assert [h.horizon for h in view.horizons] == [1, 5]
    assert set(view.ic_by_group) == {"sector", "asset_class", "size"}
    assert view.monthly_ic and len(view.monthly_ic[0].months) == 12
    # REQ-UNIV-FAC-9: the spread after the configured cost model
    net = view.spread_after_costs
    costs = service._ctx.settings.backtest.costs
    assert net is not None and net.period_bars == 5 and net.asset_class == "equity"
    assert net.one_way_bps == pytest.approx(costs.one_way_cost_bps("equity"))
    assert net.net_mean == pytest.approx(net.gross_mean - net.costs_mean)
    misses = service.cache.misses
    again = service.run_tearsheet(request)
    assert service.cache.hits >= 1 and service.cache.misses == misses
    assert again.horizons == view.horizons


class _Job:
    """The part of a job context a tear sheet uses."""

    job_id = "job-1"

    def __init__(self) -> None:
        self.cancelled = False
        self.callbacks: list = []

    @contextmanager
    def interrupting(self, callback):
        self.callbacks.append(callback)
        try:
            yield
        finally:
            self.callbacks.remove(callback)

    def check_cancelled(self) -> None:
        if self.cancelled:
            raise Cancelled("stop")


def test_a_cancel_interrupts_the_tearsheet_and_leaves_no_trial(service, monkeypatch):
    """The running query is interrupted, and a sheet built from reads that
    were cut short is neither returned nor counted."""
    job, bound = _Job(), []
    original = factors_module.factor_tearsheet

    def cancelled_on_the_way(*args, **kwargs):
        sheet = original(*args, **kwargs)
        bound.extend(job.callbacks)
        job.cancelled = True
        return sheet

    monkeypatch.setattr(factors_module, "factor_tearsheet", cancelled_on_the_way)
    recorded: list = []
    monkeypatch.setattr(service, "_record_tearsheet", lambda *a: recorded.append(a))
    request = FactorTearSheetRequest(
        factor="ROC20", universe=TICKERS, start=date(2025, 9, 1), end=date(2026, 3, 31)
    )
    with pytest.raises(Cancelled):
        service.run_tearsheet(request, job=job)
    assert [callback.__name__ for callback in bound] == ["interrupt"]
    assert job.callbacks == [] and recorded == []


def test_tearsheet_over_a_stored_universe(service):
    request = FactorTearSheetRequest(
        factor="mom_6_1", universe_id="fac", start=date(2025, 9, 1), end=date(2026, 3, 31),
    )  # fmt: skip
    view = service.run_tearsheet(request)
    assert view.universe_id == "fac"
    assert view.n_tickers == 12
    with pytest.raises(NotFoundError):
        service.run_tearsheet(request.model_copy(update={"universe_id": "nope"}))


def _rank_runs(service) -> list[dict]:
    from stonks.lab.research_trials import RANK_TEST_CLASS
    from stonks.lab.trials import TrialLedger

    with service._ctx.state() as state:
        ledger = TrialLedger(state, service._ctx.settings.registry.artifacts_dir)
        return ledger.runs(RANK_TEST_CLASS)


def test_rank_test_over_a_stored_universe_counts_as_a_trial(service):
    request = RankTestRequest(
        factor="ROC5", universe_id="fac", start=date(2025, 9, 1), end=date(2026, 3, 31),
        n_buckets=5, every_bars=10, benchmark="FAC00.US",
    )  # fmt: skip
    result = service.rank_test(request)
    assert result.status == "ok"
    assert [b.bucket for b in result.buckets] == [1, 2, 3, 4, 5]
    assert result.benchmark == "FAC00.US"
    whole = result.buckets[0].periods[0]
    assert whole.period == "whole" and whole.costs > 0  # [backtest.costs] is realistic
    assert result.n_decisions > 10
    runs = _rank_runs(service)
    assert len(runs) == 1
    dry = service.rank_test(request.model_copy(update={"record": False}))
    assert dry.spread == result.spread
    assert len(_rank_runs(service)) == 1


def test_a_rank_test_names_the_currency_of_its_money(service):
    """The money is counted in the currency the names trade in. A request in
    another one is refused before it is queued: nothing is converted."""
    request = RankTestRequest(
        factor="ROC5", universe_id="fac", start=date(2025, 9, 1), end=date(2026, 3, 31),
        n_buckets=5, every_bars=10, record=False,
    )  # fmt: skip
    unknown = service.rank_test(request)
    assert unknown.capacity is not None and unknown.capacity.currency is None
    with service._ctx.lake() as lake:
        lake.con.executemany(
            "INSERT OR REPLACE INTO instruments (id, asset_class, currency) VALUES (?, 'equity', 'EUR')",
            [[t] for t in TICKERS],
        )
    in_euros = service.rank_test(request.model_copy(update={"currency": "EUR"}))
    assert in_euros.capacity is not None and in_euros.capacity.currency == "EUR"
    in_dollars = request.model_copy(update={"currency": "USD"})
    for refuse in (service.rank_test_size, service.rank_test):
        with pytest.raises(ValidationError, match="they trade in EUR"):
            refuse(in_dollars)
    # the books count London shares in pounds, so the amount is in pounds too
    with service._ctx.lake() as lake:
        lake.con.execute("UPDATE instruments SET currency = 'GBX' WHERE currency = 'EUR'")
    in_pounds = service.rank_test(request.model_copy(update={"currency": "GBP"}))
    assert in_pounds.capacity is not None and in_pounds.capacity.currency == "GBP"


def test_rank_test_requests_are_checked():
    with pytest.raises(ValueError):
        RankTestRequest(factor="ROC5", universe=["A"], start=date(2026, 1, 1),
                        end=date(2026, 2, 1), n_buckets=7)  # fmt: skip


def test_rank_tests_show_how_many_were_tried_beside_the_return(service):
    """REQ-LEAD-RANK-8: every rank test of a factor is one more trial, and
    the result carries the count."""
    request = RankTestRequest(
        factor="ROC5", universe_id="fac", start=date(2025, 9, 1), end=date(2026, 3, 31),
        n_buckets=5, every_bars=10,
    )  # fmt: skip
    first = service.rank_test(request)
    assert first.trials == 1
    again = service.rank_test(request.model_copy(update={"n_buckets": 10}))
    assert again.trials == 2
    other = service.rank_test(request.model_copy(update={"factor": "ROC20"}))
    assert other.trials == 1
    dry = service.rank_test(request.model_copy(update={"record": False}))
    assert dry.trials == 2
    assert first.to_dict()["trials"] == 1


@pytest.mark.lockbox
def test_rank_tests_stop_the_day_before_the_lockbox(service, monkeypatch):
    """REQ-LEAD-RANK-8: a window that reaches into the lockbox is cut to end
    the day before it, and one that starts inside it is refused."""
    monkeypatch.setattr("stonks.app.lab_lockbox.LabLockbox.start", lambda self: date(2026, 2, 2))
    request = RankTestRequest(
        factor="ROC5", universe_id="fac", start=date(2025, 9, 1), end=date(2026, 3, 31),
        n_buckets=5, every_bars=10,
    )  # fmt: skip
    result = service.rank_test(request)
    assert result.window[1] <= "2026-02-01"
    assert result.lockbox_start == "2026-02-02"
    assert "lockbox" in result.note
    with pytest.raises(ValidationError, match="lockbox"):
        service.rank_test(request.model_copy(update={"start": date(2026, 2, 10)}))


@pytest.mark.lockbox
def test_a_stored_rank_test_never_reruns_inside_the_lockbox(service, monkeypatch):
    """REQ-LEAD-RANK-10: a lockbox made longer later would cut the window, and
    the cut would read as drift."""
    lockbox = "stonks.app.lab_lockbox.LabLockbox.start"
    monkeypatch.setattr(lockbox, lambda self: None)
    request = RankTestRequest(
        factor="ROC5", universe_id="fac", start=date(2025, 9, 1), end=date(2026, 3, 31),
        n_buckets=5, every_bars=10,
    )  # fmt: skip
    service.rank_test(request)
    [run] = _rank_runs(service)
    assert not service.verify_rank_test(run["id"]).moved
    monkeypatch.setattr(lockbox, lambda self: date(2026, 2, 2))
    with pytest.raises(ValidationError, match="lockbox"):
        service.verify_rank_test(run["id"])


def test_a_rank_test_runs_unchanged_on_a_second_universe(service):
    """REQ-LEAD-RANK-9: the same test on two stored universes, side by side."""
    from stonks.lab.rank_test import side_by_side

    with DuckDBLake(service._ctx.settings.lake.path) as lake:
        lake.upsert_universe_membership(
            pd.DataFrame(
                [
                    {"universe_id": "half", "ticker": t, "start_date": date(2025, 1, 1),
                     "end_date": None}
                    for t in TICKERS[:6]
                ]
            )
        )  # fmt: skip
    request = RankTestRequest(
        factor="ROC5", universe_id="fac", start=date(2025, 9, 1), end=date(2026, 3, 31),
        n_buckets=5, every_bars=10,
    )  # fmt: skip
    a, b = service.rank_test_pair(request, "half")
    assert (a.universe_id, b.universe_id) == ("fac", "half")
    assert a.status == b.status == "ok"
    assert a.window == b.window and a.n_buckets == b.n_buckets
    assert a.spread != b.spread
    rows = side_by_side(a, b)
    assert len(rows) == 3 * 6
    assert len(_rank_runs(service)) == 2
    with pytest.raises(ValidationError):
        service.rank_test_pair(request, "fac")


# ---- ranking systems in a rank test (REQ-LEAD-RANK-8) --------------------------------


def _person(settings, email: str):
    from stonks.accounts import Role, UserRepository
    from tests.integration.auth.helpers import session_principal

    with AppContext(settings).state() as state:
        state.migrate()
        user = UserRepository(state).create(
            email=email, display_name=email, role=Role.TRADER, actor="test"
        )
    return session_principal(user.id, Role.TRADER)


def _tree(*, factor: str = "ROC5", weight: float = 1.0, name: str = "Trend") -> dict:
    return {
        "root": {
            "children": [
                {"kind": "group", "name": name, "weight": 2 * weight,
                 "children": [{"factor": factor}]},
                {"factor": "$close", "direction": "lower", "weight": weight},
            ]
        }
    }  # fmt: skip


SYSTEM_TEST = RankTestRequest(
    factor="set below", universe=TICKERS, start=date(2025, 9, 1), end=date(2026, 3, 31),
    n_buckets=5, every_bars=10, benchmark="none",
)  # fmt: skip


def test_every_change_of_a_system_and_its_copies_is_one_count(settings, service):
    """REQ-LEAD-RANK-8 (P2): factors, weights and buckets changed, a copy, a
    renamed tree and a deleted one saved again all count as the same system."""
    from stonks.app.ranking import RankingService, RankingSystemCreate, RankingSystemUpdate

    rankings, ann = RankingService(service._ctx), _person(settings, "ann@example.com")

    def tested(ranking_id: str, **change) -> int | None:
        request = SYSTEM_TEST.model_copy(update={"factor": ranking_id} | change)
        result = service.rank_test(request, owner_id=ann.user_id)
        assert result.status == "ok"
        return result.trials

    def save(name: str, **body):
        return rankings.create(ann, RankingSystemCreate.model_validate({"name": name} | body))

    first = save("Trend", spec=_tree())
    assert first.origin_id == first.id
    assert tested(first.id) == 1
    assert tested(first.id, n_buckets=10) == 2
    rankings.update(ann, first.id, RankingSystemUpdate.model_validate({"spec": _tree(weight=1)}))
    rankings.update(
        ann, first.id, RankingSystemUpdate.model_validate({"spec": _tree(factor="ROC20")})
    )
    assert tested(first.id) == 3

    copy = save("My copy", copy_of=first.id)
    assert copy.spec == rankings.get(ann, first.id).spec and copy.origin_id == first.id
    edited = save("Edited copy", copy_of=first.id, spec=_tree(factor="ROC10"))
    assert tested(copy.id) == 4 and tested(edited.id) == 5
    # the same tree typed again, with other names and evenly scaled weights
    assert save("Typed again", spec=_tree(weight=3, name="Other")).origin_id == first.id
    for system in (first, copy):
        rankings.delete(ann, system.id)
    back = save("Back", spec=_tree(factor="ROC20"))
    assert tested(back.id) == 6

    # another idea, and another person, start their own count
    other = save("Low prices", spec={"root": {"children": [{"factor": "$close"}]}})
    assert tested(other.id) == 1
    bob = _person(settings, "bob@example.com")
    with pytest.raises(NotFoundError):
        service.rank_test(SYSTEM_TEST.model_copy(update={"factor": back.id}), owner_id=bob.user_id)
    theirs = rankings.create(
        bob, RankingSystemCreate.model_validate({"name": "T", "spec": _tree()})
    )
    assert theirs.origin_id == theirs.id


def test_a_stored_test_of_a_system_reruns_the_tree_it_tested(settings, service):
    """REQ-LEAD-RANK-10: an edit or a delete later does not change the rerun."""
    from stonks.app.ranking import RankingService, RankingSystemCreate

    rankings, ann = RankingService(service._ctx), _person(settings, "ann@example.com")
    saved = rankings.create(
        ann, RankingSystemCreate.model_validate({"name": "Trend", "spec": _tree()})
    )
    service.rank_test(SYSTEM_TEST.model_copy(update={"factor": saved.id}), owner_id=ann.user_id)
    with service._ctx.state() as state:
        run = state.sql("SELECT id FROM lab_runs")[0]["id"]
    rankings.delete(ann, saved.id)
    check = service.verify_rank_test(run)
    assert check.moved is False and check.data_changed is False


def test_a_rank_test_takes_as_many_names_as_the_limit_says(settings, service):
    """REQ-LAB-PERF-1, LEAD8: refused in words before any bar is read."""
    settings.lab.limits.max_tickers = 3
    settings.lab.limits.max_ranking_tickers = 11
    request = SYSTEM_TEST.model_copy(update={"factor": "ROC5"})
    with pytest.raises(ValidationError, match="12 tickers is more than the 11"):
        service.rank_test(request)
    settings.lab.limits.max_ranking_tickers = 12
    assert service.rank_test_size(request) == 12
    with pytest.raises(ValidationError, match="daily bars only"):
        service.rank_test_size(
            request.model_copy(update={"interval": "1h", "start": date(2025, 11, 1)})
        )


# ---- the factor bench (REQ-UNIV-FAC-21) ------------------------------------------------


def _bench(**changes) -> FactorBenchRequest:
    base = {
        "factors": "classic,ROC5", "universe_id": "fac", "horizon": 5,
        "start": date(2025, 9, 1), "end": date(2026, 3, 31),
    }  # fmt: skip
    return FactorBenchRequest.model_validate(base | changes)


def test_a_bench_shows_horizons_years_and_the_configured_costs(service):
    result = service.bench(_bench())
    assert result.status == "ok" and result.horizons == [1, 5, 21, 63]
    row = next(r for r in result.rows if r.factor_id == "ROC5")
    assert [y.year for y in row.years] == [2025, 2026]
    one_way = service._ctx.settings.backtest.costs.one_way_cost_bps("equity")
    assert row.costs is not None and row.costs.one_way_bps == pytest.approx(one_way)
    assert result.run_id and result.n_trials_family == 7


@pytest.mark.lockbox
def test_a_bench_stops_the_day_before_the_lockbox(service, monkeypatch):
    monkeypatch.setattr("stonks.app.lab_lockbox.LabLockbox.start", lambda self: date(2026, 2, 2))
    result = service.bench(_bench())
    assert result.window[1] == "2026-02-01" and result.lockbox_start == "2026-02-02"
    same = service.bench(_bench(end=date(2026, 2, 1), record=False))
    assert [r.score for r in same.rows] == pytest.approx(
        [r.score for r in result.rows], nan_ok=True
    )
    assert same.lockbox_start is None
    with pytest.raises(ValidationError, match="lockbox"):
        service.bench(_bench(start=date(2026, 2, 10)))


def test_a_cancelled_bench_counts_nothing(service, monkeypatch):
    job = _Job()
    original = factors_module.factor_bench

    def cancelled_on_the_way(*args, **kwargs):
        result = original(*args, **kwargs)
        job.cancelled = True
        return result

    monkeypatch.setattr(factors_module, "factor_bench", cancelled_on_the_way)
    recorded: list = []
    monkeypatch.setattr(service, "_record_bench", lambda *a: recorded.append(a))
    with pytest.raises(Cancelled):
        service.bench(_bench(), job=job)
    assert recorded == [] and job.callbacks == []


def test_a_universe_without_members_yet_says_so(service):
    """A new universe is empty until its first update. It does exist, so
    the answer is what to do, never that it is gone."""
    from stonks.universes.base import UniverseDefinition
    from stonks.universes.store import UniverseStore

    with service._ctx.lake() as lake:
        UniverseStore(lake).save(
            UniverseDefinition(id="fresh", kind="list", name="Fresh", spec={"tickers": TICKERS})
        )
    with pytest.raises(ValidationError, match="no members yet"):
        service.bench(_bench(universe_id="fresh"))
    with pytest.raises(NotFoundError, match="no universe"):
        service.bench(_bench(universe_id="nope"))


def test_a_bench_that_cannot_be_counted_says_so(service, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(factors_module, "record_bench", broken)
    result = service.bench(_bench())
    assert result.status == "ok" and result.rows and result.run_id is None


def test_a_bench_refuses_too_many_factors(service, monkeypatch):
    monkeypatch.setattr(factors_module, "MAX_BENCH_FACTORS", 6)
    with pytest.raises(ValidationError, match="more than one bench takes"):
        service.bench(_bench())
