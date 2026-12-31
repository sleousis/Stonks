"""Trade by trade history from EODHD (REQ-LEAD-TICK-2). Hermetic: every
answer comes from a fake session."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.ingest.sources.base import (
    DataSourceError,
    PlanLacksDataError,
    SchemaDriftError,
    UnknownSymbolError,
    UnsupportedCapabilityError,
)
from stonks.ingest.sources.eodhd import parse_ticks_response, request_cost
from tests.unit.test_eodhd_backfill_support import _Response, _Session, _source

START = datetime(2026, 12, 21, 14, 30, tzinfo=UTC)
MS = int(START.timestamp() * 1000)


def _answer(offsets_ms: list[int], **over: list[object]) -> dict[str, list[object]]:
    n = len(offsets_ms)
    return {
        "ts": [MS + ms for ms in offsets_ms],
        "price": [100.0 + i for i in range(n)],
        "shares": [10] * n,
        "mkt": ["Q"] * n,
        "sub_mkt": [""] * n,
        "sl": ["@"] * n,
        "seq": list(range(n)),
        **over,
    }


def test_one_request_costs_one_call() -> None:
    assert request_cost("/ticks/") == 1


def test_trades_are_read_in_utc_and_in_order() -> None:
    frame = parse_ticks_response("AAPL.US", _answer([1500, 250]))
    assert frame["timestamp"].tolist() == [
        datetime(2026, 12, 21, 14, 30, 0, 250_000),
        datetime(2026, 12, 21, 14, 30, 1, 500_000),
    ]
    assert frame["price"].tolist() == [101.0, 100.0]
    assert list(frame.columns) == ["timestamp", "price", "size", "seq"]


def test_a_row_without_a_price_or_a_size_is_no_trade() -> None:
    answer = _answer([0, 1, 2, 3], price=[100.0, None, 0.0, 101.0], shares=[5, 5, 5, 0])
    assert parse_ticks_response("AAPL.US", answer)["price"].tolist() == [100.0]


@pytest.mark.parametrize("payload", [[], {}, {k: [] for k in ("ts", "price", "shares", "seq")}])
def test_no_trades_is_an_empty_frame(payload: object) -> None:
    assert parse_ticks_response("AAPL.US", payload).empty


def test_a_changed_or_broken_answer_is_an_error() -> None:
    answer = _answer([0, 1])
    del answer["shares"]
    with pytest.raises(SchemaDriftError, match="shares"):
        parse_ticks_response("AAPL.US", answer)
    with pytest.raises(DataSourceError, match="different lengths"):
        parse_ticks_response("AAPL.US", _answer([0, 1], price=[1.0]))
    with pytest.raises(DataSourceError, match="unexpected"):
        parse_ticks_response("AAPL.US", 7)


def test_the_window_leaves_its_end_out() -> None:
    session = _Session({"/ticks/": _answer([0, 59_999, 60_000, 60_500])})
    frame = _source(session).fetch_trades("aapl.us", START, START + timedelta(minutes=1))
    assert len(frame) == 2
    ((path, params),) = session.requests
    assert path == "/ticks/"
    assert params["s"] == "AAPL"
    assert (params["from"], params["to"]) == (str(MS // 1000), str(MS // 1000 + 60))


def test_only_us_listings_have_trades() -> None:
    session = _Session({})
    source = _source(session)
    assert source.serves_trades("AAPL.US") and not source.serves_trades("SAP.XETRA")
    with pytest.raises(UnsupportedCapabilityError):
        source.fetch_trades("SAP.XETRA", START, START + timedelta(minutes=1))
    assert session.requests == []


def test_a_plan_without_it_gets_a_plain_sentence() -> None:
    session = _Session({"/ticks/": _Response(200, "Ticks data is available for paid plans only")})
    with pytest.raises(PlanLacksDataError) as caught:
        _source(session).fetch_trades("AAPL.US", START, START + timedelta(minutes=1))
    assert str(caught.value) == (
        "The EODHD plan of this install does not include trade by trade history. "
        "Fills and charts go on with minute bars."
    )


def test_an_unknown_ticker_is_named() -> None:
    session = _Session({"/ticks/": _Response(404, "Ticker Not Found.")})
    with pytest.raises(UnknownSymbolError, match=r"NOPE\.US"):
        _source(session).fetch_trades("NOPE.US", START, START + timedelta(minutes=1))
