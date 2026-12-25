"""Chain quote quality checks (REQ-ADV-OPTDATA-11): crossed, one-sided and
below-intrinsic rows are flagged, kept out of IV solving and counted on the
ingest run's row."""

from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from stonks.core.options import OptionContract
from stonks.ingest.option_schemas import OptionQuoteRow
from stonks.ingest.sources.base import DataSource
from stonks.options.analytics import analyze
from stonks.options.chain import OptionQuote
from stonks.options.data.quality import QualityTally, quote_flag
from stonks.options.ingest import ingest_option_quotes

D = date(2025, 3, 3)
E = D + timedelta(days=30)


def contract(strike=100.0, right="call", style="american") -> OptionContract:
    return OptionContract("X.US", E, strike, right, style=style)


@pytest.mark.parametrize(
    ("bid", "ask", "strike", "right", "flag"),
    [
        (2.0, 2.2, 100.0, "call", None),
        (None, None, 100.0, "call", None),
        (0.0, 2.0, 100.0, "call", "one_sided"),
        (2.0, None, 100.0, "call", "one_sided"),
        (2.4, 2.2, 100.0, "call", "crossed"),
        (18.0, 18.4, 80.0, "call", "below_intrinsic"),
        (18.0, 18.4, 120.0, "put", "below_intrinsic"),
        (20.0, 20.02, 80.0, "call", None),
    ],
)
def test_quote_flags(bid, ask, strike, right, flag):
    assert quote_flag(contract(strike, right), bid, ask, 100.0) == flag


def test_a_european_contract_below_intrinsic_is_not_flagged():
    assert quote_flag(contract(120.0, "put", "european"), 18.0, 18.4, 100.0) is None


def test_without_a_spot_intrinsic_is_not_checked():
    assert quote_flag(contract(80.0), 18.0, 18.4, None) is None


def test_a_flagged_quote_is_kept_out_of_iv_solving():
    # crossed, with a last trade that would otherwise solve
    crossed = OptionQuote(contract(), D, bid=2.4, ask=2.2, last=2.3)
    a = analyze(crossed, 100.0)
    assert (a.iv, a.greeks, a.iv_reason) == (None, None, "no_two_sided_quote")
    one_sided = OptionQuote(contract(), D, bid=None, ask=2.2, last=2.3)
    assert analyze(one_sided, 100.0).iv_reason == "no_two_sided_quote"
    below = OptionQuote(contract(80.0), D, bid=18.0, ask=18.4, last=21.0)
    assert analyze(below, 100.0).iv_reason == "below_intrinsic"
    # a clean quote still solves, and so does a last trade with no market
    assert analyze(OptionQuote(contract(), D, bid=2.2, ask=2.4), 100.0).iv is not None
    assert analyze(OptionQuote(contract(), D, last=2.3), 100.0).iv is not None


def test_tally_counts_by_flag():
    tally = QualityTally()
    tally.add(["one_sided", None, "crossed", "one_sided"])
    assert tally.as_dict() == {
        "quotes_checked": 4,
        "quotes_flagged": 3,
        "reasons": {"crossed": 1, "one_sided": 2},
    }


class _Rows(DataSource):
    source_id = "fake_options"

    def __init__(self, rows: list[OptionQuoteRow]) -> None:
        self._rows = rows

    def list_tickers(self, exchange):  # pragma: no cover - unused
        return []

    def fetch_prices(self, ticker, since=None, until=None):  # pragma: no cover - unused
        return []

    def fetch_fundamentals(self, ticker):  # pragma: no cover - unused
        raise NotImplementedError

    def fetch_option_quotes(self, underlying, since=None, until=None):
        return list(self._rows)


def _row(strike: float, bid, ask) -> OptionQuoteRow:
    return OptionQuoteRow(
        underlying="X.US",
        expiry=E,
        strike=strike,
        right="call",
        as_of=D,
        bid=bid,
        ask=ask,
        underlying_price=100.0,
    )


def test_the_ingest_run_row_counts_the_flags(lake):
    rows = [_row(100.0, 2.2, 2.4), _row(105.0, None, 0.5), _row(80.0, 18.0, 18.4)]
    result = ingest_option_quotes(_Rows(rows), lake, ["X.US"])
    assert result.rows == 3  # flagged rows are stored, as the vendor sent them
    raw = lake.con.execute(
        "SELECT quality_json FROM ingest_runs WHERE id = ?", [result.run_id]
    ).fetchone()[0]
    assert json.loads(raw) == {
        "quotes_checked": 3,
        "quotes_flagged": 2,
        "reasons": {"below_intrinsic": 1, "one_sided": 1},
    }
