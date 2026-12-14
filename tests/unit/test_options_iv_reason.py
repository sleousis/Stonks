"""Why a chain row has no implied vol (REQ-ADV-OPTVIEW-12): never 0, never
a blank, always a reason."""

from __future__ import annotations

from datetime import date, timedelta
from typing import get_args

import pytest

from stonks.app.options import _quote_view
from stonks.core.options import OptionContract
from stonks.options.analytics import IV_REASON_TEXT, IvReason, analyze
from stonks.options.chain import OptionQuote

D = date(2025, 3, 3)
E = D + timedelta(days=30)


def quote(strike=100.0, right="call", expiry=E, **kw) -> OptionQuote:
    return OptionQuote(OptionContract("X.US", expiry, strike, right), D, **kw)


@pytest.mark.parametrize(
    ("q", "spot", "reason"),
    [
        (quote(), 100.0, "no_two_sided_quote"),
        (quote(bid=0.0, ask=2.0), 100.0, "no_two_sided_quote"),
        (quote(strike=80.0, bid=None, ask=None, last=15.0), 100.0, "no_two_sided_quote"),
        (quote(strike=80.0, bid=18.9, ask=19.1), 100.0, "below_intrinsic"),
        (quote(strike=120.0, right="put", bid=18.9, ask=19.1), 100.0, "below_intrinsic"),
        (quote(bid=150.0, ask=151.0), 100.0, "no_solution"),
        (quote(bid=2.0, ask=2.2), None, "no_spot"),
        (quote(expiry=D, bid=2.0, ask=2.2), 100.0, "expired"),
    ],
)
def test_an_unsolved_vol_names_its_reason(q, spot, reason):
    a = analyze(q, spot)
    assert (a.iv, a.greeks, a.iv_reason) == (None, None, reason)
    view = _quote_view(q, spot)
    assert (view.iv, view.delta, view.iv_reason) == (None, None, reason)


def test_a_price_at_intrinsic_shows_no_vol_but_keeps_its_delta():
    """The solver lands on the bottom of its range: 0.0% on a screen."""
    view = _quote_view(quote(strike=80.0, bid=20.0, ask=20.0), 100.0)
    assert (view.iv, view.iv_reason) == (None, "below_intrinsic")
    assert view.delta == pytest.approx(1.0)


def test_every_reason_has_words():
    assert set(IV_REASON_TEXT) == set(get_args(IvReason))


def test_a_solved_vol_has_no_reason():
    for q in (quote(bid=2.2, ask=2.4), quote(iv=0.3), quote(last=2.3)):
        a = analyze(q, 100.0)
        assert a.iv is not None and a.iv > 0 and a.iv_reason is None


@pytest.mark.parametrize("sent", [0.0, -1.0, float("nan")])
def test_a_vendor_vol_of_zero_is_no_vol(sent):
    """Some vendors send 0 when they could not solve it."""
    assert analyze(quote(iv=sent), 100.0).iv_reason == "no_two_sided_quote"
    solved = analyze(quote(iv=sent, bid=2.2, ask=2.4), 100.0)
    assert solved.iv is not None and solved.iv > 0.1 and solved.iv_reason is None
