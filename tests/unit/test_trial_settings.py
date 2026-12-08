"""What the trials view needs beside the trials (docs/design/live-progress.md,
section 5): the objective's name, the strategy's parameter spec, the settings
the search varied, the ones every trial shared, and a note when the scores
cannot be told apart."""

from __future__ import annotations

from stonks.app.trial_settings import score_note, trials_summary
from stonks.lab.trials import TrialRecord

MOMENTUM = "stonks.strategies.examples.momentum:Momentum"


def _t(i: int, params: dict, score: float, n_trades: int | None = None) -> TrialRecord:
    return TrialRecord(i, params, score, n_trades=n_trades)


def test_the_objective_is_named():
    s = trials_summary(MOMENTUM, "sharpe", [])
    assert (s.objective, s.objective_label) == ("sharpe", "Sharpe")
    assert trials_summary(MOMENTUM, "cv_sharpe", []).objective_label == "Sharpe on purged folds"


def test_an_unknown_objective_keeps_its_name_without_a_label():
    s = trials_summary(MOMENTUM, "nope", [])
    assert (s.objective, s.objective_label) == ("nope", None)


def test_parameters_come_from_the_strategy_spec():
    s = trials_summary(MOMENTUM, "sharpe", [])
    names = [p.name for p in s.parameters]
    assert names[:2] == ["lookback_days", "skip_days"]
    lookback = s.parameters[0]
    assert lookback.tunable and lookback.bounds == [5, 252]


def test_tuned_is_the_tunable_spec_plus_whatever_varied_in_spec_order():
    trials = [
        _t(0, {"lookback_days": 60, "skip_days": 21, "threshold": 0.0}, 0.4),
        _t(1, {"lookback_days": 90, "skip_days": 10, "threshold": 0.0}, 0.2),
    ]
    s = trials_summary(MOMENTUM, "sharpe", trials)
    tunable = [p.name for p in s.parameters if p.tunable]
    # skip_days is fixed in the spec but varied here, so it counts as tuned
    assert "skip_days" in s.tuned
    assert set(tunable) <= set(s.tuned)
    order = [p.name for p in s.parameters]
    assert s.tuned == sorted(s.tuned, key=order.index)


def test_fixed_is_what_every_trial_shared_and_the_search_did_not_tune():
    trials = [
        _t(0, {"lookback_days": 60, "skip_days": 21}, 0.4),
        _t(1, {"lookback_days": 90, "skip_days": 21}, 0.2),
    ]
    s = trials_summary(MOMENTUM, "sharpe", trials)
    assert s.fixed == {"skip_days": 21}
    assert "lookback_days" not in s.fixed


def test_an_unknown_class_treats_whatever_varied_as_tuned():
    trials = [_t(0, {"a": 1, "b": 2}, 0.4), _t(1, {"a": 3, "b": 2}, 0.1)]
    s = trials_summary("gone.module:Gone", "sharpe", trials)
    assert s.parameters == []
    assert s.tuned == ["a"]
    assert s.fixed == {"b": 2}


def test_failed_trials_do_not_make_a_setting_vary():
    trials = [
        _t(0, {"a": 1}, 0.4),
        _t(1, {"a": 1}, 0.2),
        TrialRecord(2, {}, float("nan")),
    ]
    s = trials_summary("gone.module:Gone", "sharpe", trials)
    assert s.tuned == []
    assert s.fixed == {"a": 1}


# ---- the note on the scores ----------------------------------------------------


def test_no_trades_in_any_trial():
    assert score_note([_t(0, {}, 0.0, 0), _t(1, {}, 0.0, 0)]) == "no_trades"


def test_some_trials_made_no_trades():
    assert score_note([_t(0, {}, 0.0, 0), _t(1, {}, 0.7, 4)]) == "some_no_trades"


def test_all_zero_without_trade_counts_is_hedged():
    assert score_note([_t(0, {}, 0.0), _t(1, {}, 0.0)]) == "all_zero"


def test_all_equal_scores_that_are_not_zero():
    assert score_note([_t(0, {}, 0.5, 3), _t(1, {}, 0.5, 3)]) == "all_equal"


def test_scores_that_vary_with_trades_need_no_note():
    assert score_note([_t(0, {}, 0.5, 3), _t(1, {}, 0.7, 4)]) is None


def test_one_trial_or_failed_trials_alone_say_nothing():
    assert score_note([_t(0, {}, 0.0, 0)]) is None
    assert score_note([_t(0, {}, 0.0, 0), TrialRecord(1, {}, float("nan"))]) is None
