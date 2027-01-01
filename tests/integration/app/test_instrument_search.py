"""Instrument search for the ticker field: ranked matches, delisted names
left out by default, and an exchange filter (GET /api/market/instruments)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.ingest.pipeline import _rows_to_df
from stonks.ingest.schemas import TickerProfile
from stonks.store.lake import DuckDBLake


def _profile(id: str, name: str, exchange: str, *, delisted: bool = False) -> TickerProfile:
    return TickerProfile(id=id, name=name, exchange=exchange, is_delisted=delisted)


@pytest.fixture
def instruments(settings, seeded) -> None:
    rows = [
        _profile("AAPL.US", "Apple Inc", "US"),
        _profile("AAPL.MX", "Apple Inc", "MX"),
        _profile("AAPLX.US", "Aaplx Fund", "US"),
        _profile("AAP.US", "Advance Auto Parts", "US"),
        _profile("PINE.US", "Pineapple Energy", "US"),
        _profile("APLD.US", "Applied Digital", "US"),
        _profile("AAPL.OLD", "Apple Old Listing", "OLD", delisted=True),
        _profile("XAAPL.US", "Xaapl Holdings", "US"),
    ]
    with DuckDBLake(settings.lake.path) as lake:
        lake.upsert_instrument_profile(_rows_to_df(rows))


def _ids(services, **kw) -> list[str]:
    return [i.id for i in services.market.instruments(limit=50, offset=0, **kw).items]


def test_exact_id_then_code_then_prefixes(services, instruments):
    assert _ids(services, q="aapl.us")[0] == "AAPL.US"
    ids = _ids(services, q="aapl")
    # the code before the dot equals the query, then id prefix
    assert ids[:2] == ["AAPL.MX", "AAPL.US"]
    assert ids[2] == "AAPLX.US"
    # XAAPL.US matches on a substring only, so it comes last
    assert ids[3:] == ["XAAPL.US"]


def test_name_word_start_beats_substring(services, instruments):
    ids = _ids(services, q="app")
    # name prefix (Apple, Applied) before plain substring (Pineapple)
    assert ids.index("APLD.US") < ids.index("PINE.US")
    assert ids.index("AAPL.US") < ids.index("PINE.US")


def test_name_prefix_on_a_later_word(services, instruments):
    ids = _ids(services, q="digital")
    assert ids == ["APLD.US"]


def test_accents_never_matter(services, instruments, settings):
    with DuckDBLake(settings.lake.path) as lake:
        lake.upsert_instrument_profile(_rows_to_df([_profile("NESN.SW", "Nestlé SA", "SW")]))
    assert _ids(services, q="nestle") == ["NESN.SW"]
    assert _ids(services, q="NESTLÉ") == ["NESN.SW"]


@pytest.mark.parametrize("typed", ["Ελλάς", "ελλας", "ΕΛΛΆΣ", "ελλασ"])
def test_the_last_sigma_never_matters(services, instruments, settings, typed):
    with DuckDBLake(settings.lake.path) as lake:
        lake.upsert_instrument_profile(_rows_to_df([_profile("HEL.AT", "Ελλάς ΑΕ", "AT")]))
    assert _ids(services, q=typed) == ["HEL.AT"]


def test_delisted_left_out_unless_asked(services, instruments):
    assert "AAPL.OLD" not in _ids(services, q="aapl")
    with_delisted = _ids(services, q="aapl", include_delisted=True)
    assert "AAPL.OLD" in with_delisted
    # within the code rank, listed names come before delisted ones
    assert with_delisted[:3] == ["AAPL.MX", "AAPL.US", "AAPL.OLD"]


def test_exchange_filter(services, instruments):
    assert _ids(services, q="aapl", exchange="mx") == ["AAPL.MX"]
    assert services.market.instruments(q="aapl", exchange="MX", limit=5, offset=0).total == 1


def test_total_and_paging(services, instruments):
    page = services.market.instruments(q="aapl", limit=1, offset=1)
    assert page.total == 4  # AAPL.MX, AAPL.US, AAPLX.US, XAAPL.US
    assert [i.id for i in page.items] == ["AAPL.US"]


def test_route_takes_the_new_filters(client, instruments):
    res = client.get(
        "/api/market/instruments", params={"q": "aapl", "include_delisted": "true", "limit": 3}
    )
    assert res.status_code == 200, res.text
    assert [i["id"] for i in res.json()["items"]] == ["AAPL.MX", "AAPL.US", "AAPL.OLD"]
    res = client.get("/api/market/instruments", params={"q": "aapl", "exchange": "US"})
    assert [i["id"] for i in res.json()["items"]] == ["AAPL.US", "AAPLX.US", "XAAPL.US"]


def test_names_for_the_tickers_a_page_shows(client, instruments):
    """Every ticker carries its instrument's name (REQ-UX-COPY-9)."""
    r = client.get(
        "/api/market/instrument-names", params={"tickers": ["aapl.us", "PINE.US", "NOPE.US"]}
    )
    assert r.status_code == 200, r.text
    assert r.json() == {"names": {"AAPL.US": "Apple Inc", "PINE.US": "Pineapple Energy"}}
    too_many = client.get(
        "/api/market/instrument-names", params={"tickers": [f"T{i}.US" for i in range(101)]}
    )
    assert too_many.status_code == 422


def test_daily_bars_say_since_when_the_day_change_runs(services, instruments):
    """While the newest bar's session is open its change is not a day's yet (REQ-UX-DATA-4)."""
    last = services.market.bars("UP.US").bars[-1].timestamp.date()
    midday = datetime(last.year, last.month, last.day, 17, 0, tzinfo=UTC)
    open_session = services.market.bars("UP.US", now=midday)
    assert open_session.day_change_since is not None
    assert open_session.day_change_since.date() < last
    later = services.market.bars("UP.US", now=midday + timedelta(days=5))
    assert later.day_change_since is None
