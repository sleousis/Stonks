"""Effective number of bets and risk contributions (BL-44, P33)."""

from __future__ import annotations

import numpy as np
import pytest

from stonks.portfolio.diversification import (
    component_shares,
    effective_number_of_bets,
    independent_bets,
    risk_contributions,
)


@pytest.mark.parametrize("n", [1, 2, 5, 10])
def test_enb_is_n_for_identity_and_equal_weights(n: int) -> None:
    assert effective_number_of_bets(np.full(n, 1.0 / n), np.eye(n)) == pytest.approx(n)


def test_enb_is_one_for_a_single_factor() -> None:
    beta = np.array([1.0, 0.5, 2.0, 1.5])
    cov = np.outer(beta, beta) * 0.04  # rank one: every name is the same bet
    assert effective_number_of_bets(np.full(4, 0.25), cov) == pytest.approx(1.0)


def test_enb_of_one_name_is_one() -> None:
    assert effective_number_of_bets(np.array([1.0, 0.0, 0.0]), np.eye(3)) == pytest.approx(1.0)


def test_enb_of_empty_book_is_zero() -> None:
    assert effective_number_of_bets(np.zeros(3), np.eye(3)) == 0.0


def test_risk_contributions_sum_to_one() -> None:
    cov = np.array([[0.04, 0.01], [0.01, 0.09]])
    rc = risk_contributions(np.array([0.6, 0.4]), cov)
    assert rc.sum() == pytest.approx(1.0)
    w = np.array([0.6, 0.4])
    expected = w * (cov @ w) / (w @ cov @ w)
    np.testing.assert_allclose(rc, expected)


def test_shape_mismatch_raises() -> None:
    with pytest.raises(ValueError):
        effective_number_of_bets(np.ones(2), np.eye(3))


# ---- how many independent bets a person holds (REQ-BOOKS-TOG-5) ----------------------


@pytest.mark.parametrize("n", [1, 2, 5, 10])
def test_independent_bets_is_n_for_unrelated_equal_holdings(n: int) -> None:
    assert independent_bets(np.full(n, 1.0 / n), np.eye(n)) == pytest.approx(n)


def test_independent_bets_falls_smoothly_as_holdings_move_together() -> None:
    """Ten names that hardly move together stay about ten bets, and ten that
    move as one are about one (P33). The principal component count jumps from
    ten to one at the first trace of likeness, so it cannot be shown."""

    def ten(rho: float) -> float:
        cov = np.full((10, 10), rho)
        np.fill_diagonal(cov, 1.0)
        return independent_bets(np.full(10, 0.1), cov)

    assert ten(0.01) == pytest.approx(10 / 1.09)
    assert ten(0.5) == pytest.approx(10 / 5.5)
    assert ten(0.99) == pytest.approx(1.0, abs=0.02)
    counts = [ten(r) for r in (0.0, 0.1, 0.3, 0.6, 0.9)]
    assert counts == sorted(counts, reverse=True)


def test_independent_bets_counts_risk_and_not_only_money() -> None:
    # half the money in a holding that swings ten times as much is one bet
    assert independent_bets(np.array([0.5, 0.5]), np.diag([1.0, 0.01])) == pytest.approx(
        1.21 / 1.01
    )


def test_independent_bets_never_passes_the_number_of_holdings() -> None:
    hedge = np.array([[1.0, -0.9], [-0.9, 1.0]])
    assert independent_bets(np.array([0.5, 0.5]), hedge) == 2.0
    assert independent_bets(np.array([0.5, 0.5, 0.0]), np.eye(3)) == pytest.approx(2.0)


def test_independent_bets_of_no_risk_is_zero() -> None:
    assert independent_bets(np.zeros(3), np.eye(3)) == 0.0
    assert independent_bets(np.array([1.0]), np.zeros((1, 1))) == 0.0


def test_component_shares_match_the_covariance_split_and_sum_to_one() -> None:
    rng = np.random.default_rng(5)
    r = rng.normal(0, 0.01, (200, 3))
    w = np.array([0.5, 0.3, 0.2])
    shares = component_shares(r * w)
    assert shares.sum() == pytest.approx(1.0)
    np.testing.assert_allclose(shares, risk_contributions(w, np.cov(r, rowvar=False)))
    assert component_shares(np.zeros((10, 2))).tolist() == [0.0, 0.0]
