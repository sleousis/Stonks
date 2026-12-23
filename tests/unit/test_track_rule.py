"""One phrase by one rule (REQ-LEAD-GAP-3) and proof at a result's own
Sharpe ratio (REQ-LEAD-GAP-4)."""

from __future__ import annotations

import numpy as np
import pytest

from stonks.insights.track import (
    PHRASE_WORDS,
    over_sessions,
    proof,
    sessions_needed,
    track_verdict,
)


def _verdict(**kw):
    base = {"sessions": 100, "min_sessions": 63, "result": 0.05, "expected_low": -0.10}
    return track_verdict(**{**base, **kw})


def test_the_three_phrases_and_their_words():
    assert PHRASE_WORDS == {
        "on_track": "On track",
        "below_test": "Below what its test suggested",
        "too_early": "Too early to tell",
    }


def test_too_few_sessions_are_too_early():
    v = _verdict(sessions=20)
    assert v.phrase == "too_early" and "20 of the 63" in v.reason
    assert v.words == "Too early to tell"


def test_nothing_to_compare_with_is_too_early():
    assert _verdict(expected_low=None).phrase == "too_early"
    assert _verdict(result=None).phrase == "too_early"


def test_a_result_under_the_carried_low_end_is_below_its_test():
    # -10% a year carried over 126 sessions is about -5.1%
    assert _verdict(sessions=126, result=-0.04).phrase == "on_track"
    v = _verdict(sessions=126, result=-0.06)
    assert v.phrase == "below_test" and v.words == "Below what its test suggested"


def test_a_deeper_drop_than_expected_is_below_its_test():
    v = _verdict(worst_drop=0.25, expected_worst_drop=0.20)
    assert v.phrase == "below_test" and "25.0%" in v.reason
    assert _verdict(worst_drop=0.15, expected_worst_drop=0.20).phrase == "on_track"


def test_over_sessions_compounds_a_yearly_return():
    assert over_sessions(0.10, 252) == pytest.approx(0.10)
    assert over_sessions(0.10, 0) == 0.0
    assert over_sessions(-1.0, 10) is None


def test_a_yearly_sharpe_of_one_needs_about_two_point_seven_years():
    needed = sessions_needed(1.0)
    assert needed is not None and 2.6 < needed / 252 < 2.8
    assert sessions_needed(0.0) is None


def test_proof_counts_sessions_at_the_results_own_sharpe():
    rng = np.random.default_rng(7)
    good = rng.normal(0.002, 0.01, 800)  # a yearly Sharpe ratio of about 3
    p = proof(list(good))
    assert p.sessions == 800 and p.needed is not None and p.needed < 800
    assert p.proven and p.words == "Proof"
    short = proof(list(good[:30]))
    assert not short.proven and short.words == "Not proof yet"


def test_a_losing_or_tiny_record_is_never_proof():
    assert proof([-0.01, 0.0, -0.02, 0.005]).needed is None
    assert not proof([-0.01, 0.0, -0.02, 0.005]).proven
    assert proof([0.01]).needed is None and proof([]).sessions == 0
