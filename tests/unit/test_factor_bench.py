"""The factor bench (roadmap 23.13): every factor scored on one universe,
labelled alive, reversed or dead after Benjamini-Hochberg, and counted in
the trial ledger (P2)."""

from __future__ import annotations

import math

import numpy as np
import pytest

from stonks.core.cancel import Cancelled, cancellation
from stonks.factors.base import ExpressionFactor, Provenance
from stonks.factors.bench import (
    BENCH_FAMILY,
    factor_bench,
    label_rows,
    record_bench,
    two_sided_p,
)
from stonks.factors.likeness import likeness_matrix
from stonks.factors.tearsheet import TearSheetOptions, factor_tearsheet
from stonks.lab.trials import TrialLedger
from stonks.store.state import SqliteState
from tests.unit.test_factor_tearsheet import TICKERS, Oracle, _request
from tests.unit.test_factor_tearsheet import lake as lake


def _noise() -> ExpressionFactor:
    return ExpressionFactor("noise", "$volume/Ref($volume, 3)", family="test")


def test_two_sided_p():
    assert two_sided_p(0.0) == pytest.approx(1.0)
    assert two_sided_p(1.96) == pytest.approx(0.05, abs=1e-3)
    assert two_sided_p(-1.96) == pytest.approx(0.05, abs=1e-3)
    assert math.isnan(two_sided_p(math.nan))
    assert two_sided_p(math.inf) == 0.0


def test_labels_follow_fdr_and_direction():
    up, down = Oracle(5), Oracle(5)
    down.direction = -1
    weak, empty = _noise(), _noise()
    rows = label_rows(
        [
            (up, 50, 0.3, 6.0, None),
            (down, 50, 0.3, 6.0, None),
            (weak, 50, 0.01, 0.5, None),
            (empty, 0, math.nan, math.nan, None),
        ],
        q=0.1,
    )
    assert [r.label for r in rows] == ["alive", "reversed", "dead", "n/a"]


def test_fdr_runs_over_the_whole_family():
    many = [(_noise(), 50, 0.02, 2.0, None) for _ in range(20)]  # p = 0.0455 each
    assert all(r.label == "alive" for r in label_rows(many[:1], q=0.05))
    # twenty tests with the same p all pass BH too (p <= k q / m at k = m) ...
    assert all(r.label == "alive" for r in label_rows(many, q=0.05))
    # ... but one real signal among noise does not rescue the noise
    mixed = [(Oracle(5), 50, 0.3, 6.0, None)] + [(_noise(), 50, 0.01, 1.2, None) for _ in range(19)]
    labels = [r.label for r in label_rows(mixed, q=0.05)]
    assert labels[0] == "alive" and set(labels[1:]) == {"dead"}


def test_bench_on_a_lake(lake):
    oracle, flipped = Oracle(5), Oracle(5, sign=-1)
    flipped.id = "flipped"
    oracle.provenance = Provenance(
        "O (2020)", published=2020, sample_start=2000, sample_end=2010, reported="r"
    )
    result = factor_bench([oracle, flipped, _noise()], lake, _request(), horizon=5, q=0.1)
    by = {r.factor_id: r for r in result.rows}
    assert by["oracle5"].label == "alive"
    assert by["flipped"].label == "reversed"
    assert by["oracle5"].post_publication_ic == pytest.approx(1.0)
    assert by["flipped"].post_publication_ic is None
    assert result.n_tickers == len(TICKERS)
    assert result.counts()["alive"] == 1
    assert result.to_dict()["counts"]["reversed"] == 1


def test_bench_needs_a_universe(lake):
    result = factor_bench([_noise()], lake, _request(TICKERS[:3]))
    assert result.status == "n/a" and result.rows == []
    with pytest.raises(ValueError, match="q"):
        factor_bench([_noise()], lake, _request(), q=1.5)


def test_every_benched_factor_is_a_trial(lake, tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as state:
        state.migrate()
        ledger = TrialLedger(state, tmp_path / "artifacts")
        result = factor_bench([Oracle(5), _noise()], lake, _request(), horizon=5)
        first = record_bench(ledger, result)
        assert first.run_id is not None
        assert first.n_trials_family == 2
        second = record_bench(ledger, result)
        assert second.n_trials_family == 4
        assert ledger.n_trials_family(BENCH_FAMILY) == 4
        trials = ledger.trials(first.run_id)
        assert [t.params["factor"] for t in trials] == ["oracle5", "noise"]
        assert ledger.run(first.run_id)["verdict"] == "pass"


def _oracle(name: str, horizon: int = 5, sign: int = 1, direction: int = 1) -> Oracle:
    factor = Oracle(horizon, sign=sign)
    factor.id, factor.direction = name, direction
    return factor


def test_each_factor_has_its_score_by_horizon_and_by_year(lake):
    """The scores are turned by the factor's direction, so above 0 always
    means it worked as it claims."""
    low = _oracle("low", sign=-1, direction=-1)
    result = factor_bench([low], lake, _request(), horizon=5, horizons=(1, 21))
    assert result.horizons == [1, 5, 21]
    row = result.rows[0]
    assert row.mean_ic == pytest.approx(-1.0) and row.score == pytest.approx(1.0)
    assert [h.horizon for h in row.horizons] == [1, 5, 21]
    main = row.horizons[1]
    assert main.score == pytest.approx(1.0) and main.n_dates == row.n_dates
    assert 0 < row.horizons[2].score < 1 and row.horizons[2].t_stat > 0
    assert [(y.year, y.n_dates) for y in row.years] == [(2024, row.n_dates)]
    assert row.years[0].score == pytest.approx(1.0)


def test_the_cost_stands_beside_the_score(lake):
    from tests.unit.test_factor_tearsheet import _costs

    result = factor_bench([Oracle(5)], lake, _request(), horizon=5, costs=_costs(8.0, 2.0))
    costs = result.rows[0].costs
    assert costs is not None and costs.one_way_bps == pytest.approx(10.0)
    assert costs.costs_annual > 0
    assert costs.net_annual == pytest.approx(costs.gross_annual - costs.costs_annual)
    # the same figure as the factor's own tear sheet
    sheet = factor_tearsheet(
        Oracle(5), lake, _request(), TearSheetOptions(horizons=(5,)), costs=_costs(8.0, 2.0)
    )
    assert sheet.spread_after_costs is not None
    assert costs.net_annual == pytest.approx(sheet.spread_after_costs.net_annual)
    assert factor_bench([Oracle(5)], lake, _request(), horizon=5).rows[0].costs is None


def test_factors_that_say_the_same_thing_are_named(lake):
    """A copy, also one stored the other way round, is the same bet."""
    twin = _oracle("twin", sign=-1, direction=-1)
    against = _oracle("against", sign=-1)
    # the market's volumes never change, so _noise() gives every name the same value
    past = ExpressionFactor("past", "$close/Ref($close, 3)", family="test")
    flat = _noise()
    result = factor_bench([Oracle(5), twin, against, past, flat], lake, _request(), horizon=5)
    by = {r.factor_id: r for r in result.rows}
    near = {n.factor_id: n.likeness for n in by["oracle5"].nearest}
    assert near["twin"] == pytest.approx(1.0)
    assert near["against"] == pytest.approx(-1.0)
    assert abs(near["past"]) < 0.5
    assert by["noise"].nearest == []
    assert [(g.lead, [m.factor_id for m in g.members]) for g in result.groups] == [
        ("oracle5", ["twin"])
    ]
    assert result.likeness_dates > 0


def test_likeness_skips_names_that_only_one_factor_knows():
    a = np.array([[1.0, 2.0, 3.0, 4.0, 5.0, np.nan]])
    b = np.array([[1.0, 2.0, 3.0, 4.0, 5.0, 0.0]])
    empty = np.full((1, 6), np.nan)
    found = likeness_matrix([a, b, empty], min_names=5)
    assert found[0, 1] == pytest.approx(1.0) and found[1, 0] == found[0, 1]
    assert np.isnan(found[0, 2])
    assert np.isnan(likeness_matrix([a, b], min_names=6)[0, 1])


def test_one_broken_factor_does_not_stop_the_bench(lake, tmp_path):
    class Broken(Oracle):
        def panel(self, lake, request, dates=None):
            raise RuntimeError("no such table")

    broken = Broken(5)
    broken.id = "broken"
    result = factor_bench([broken, Oracle(5)], lake, _request(), horizon=5)
    by = {r.factor_id: r for r in result.rows}
    assert by["broken"].label == "n/a" and "could not be computed" in by["broken"].note
    assert "no such table" not in by["broken"].note  # the raw error is in the log
    assert by["oracle5"].label == "alive" and by["oracle5"].note == ""
    with SqliteState(tmp_path / "state.sqlite") as state:
        state.migrate()
        ledger = TrialLedger(state, tmp_path / "artifacts")
        assert record_bench(ledger, result, job_id="job_1").n_trials_family == 2


def test_a_cancel_stops_between_two_factors(lake):
    class Stop(Cancelled):
        pass

    seen: list[str] = []

    class Seen(Oracle):
        def panel(self, lake, request, dates=None):
            seen.append(self.id)
            return super().panel(lake, request, dates)

    def check() -> None:
        if seen:
            raise Stop

    with cancellation(check), pytest.raises(Stop):
        factor_bench([Seen(5), Seen(1)], lake, _request(), horizon=5)
    assert seen == ["oracle5"]


def test_a_broken_formula_does_not_stop_the_ones_that_share_its_read(lake, monkeypatch):
    from stonks.factors import engine as factor_engine

    compile_sql = factor_engine.compile_sql

    def compiled(node, source):
        if "Ref($close,7)" in str(node):
            raise RuntimeError("no such column")
        return compile_sql(node, source)

    monkeypatch.setattr(factor_engine, "compile_sql", compiled)
    factors = [
        ExpressionFactor(name, f"$close/Ref($close, {bars})", family="test")
        for name, bars in (("before", 3), ("broken", 7), ("after", 4))
    ]
    rows = factor_bench(factors, lake, _request(), horizon=5).rows
    assert [bool(r.note) for r in rows] == [False, True, False]
    assert rows[0].n_dates > 0 and rows[2].n_dates > 0
