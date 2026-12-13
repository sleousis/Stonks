"""REQ-DATA-UNI-7: a permanent id per instrument that survives a ticker
change and a reused ticker, and joins bars, membership and fund holdings."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pandas as pd
import pytest

from stonks.store.lake import DuckDBLake
from stonks.universes.instruments import InstrumentIndex
from stonks.universes.member_keys import StaticSymbolChanges, SymbolChange
from tests.fixtures.universes import seed_daily_bars

TODAY = date(2026, 6, 30)


@pytest.fixture(params=["duckdb", "parquet"])
def lake(request, tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb", bar_backend=request.param)
    lk.migrate()
    yield lk
    lk.close()


def _add(lake: DuckDBLake, ticker: str, isin: str | None = None) -> None:
    lake.upsert_instrument_profile(pd.DataFrame([{"id": ticker, "isin": isin}]))


def _held_since(lake: DuckDBLake, day: date) -> None:
    """The lake learned every id on ``day``."""
    lake.con.execute("UPDATE instrument_ids SET held_since = ?", [day])


def _id(lake: DuckDBLake, ticker: str) -> str | None:
    return lake.instrument_ids([ticker]).get(ticker)


def _change(lake: DuckDBLake, *rows: tuple[str, str, date]) -> None:
    lake.upsert_symbol_changes(
        pd.DataFrame(
            [{"old_symbol": o, "new_symbol": n, "valid_to": d, "source": "op"} for o, n, d in rows]
        )
    )


def test_every_instrument_gets_one_id_and_keeps_it(lake):
    _add(lake, "A.US")
    lake.insert_missing_instruments(pd.DataFrame([{"id": "B.US"}]))
    first = lake.instrument_ids(["A.US", "B.US", "NOPE.US"])
    assert set(first) == {"A.US", "B.US"}
    assert len(set(first.values())) == 2
    assert all(v.startswith("ins_") for v in first.values())
    _add(lake, "A.US", isin="US0000000001")
    lake.insert_missing_instruments(pd.DataFrame([{"id": "B.US"}]))
    assert lake.instrument_ids(["A.US", "B.US"]) == first


def test_the_id_moves_with_the_company_when_its_ticker_changes(lake):
    _add(lake, "FB.US")
    company = _id(lake, "FB.US")
    _held_since(lake, date(2020, 1, 1))
    _change(lake, ("FB.US", "META.US", date(2022, 6, 9)))
    assert _id(lake, "META.US") == company
    # the freed ticker names another company from now on
    assert _id(lake, "FB.US") not in (None, company)
    # the same change again moves nothing
    ids = lake.instrument_ids(["FB.US", "META.US"])
    _change(lake, ("FB.US", "META.US", date(2022, 6, 9)))
    assert lake.instrument_ids(["FB.US", "META.US"]) == ids


def test_a_lake_filled_after_the_change_keeps_its_ids(lake):
    """Keys first stored after the change already name today's companies."""
    _add(lake, "FB.US")
    _add(lake, "META.US")
    ids = lake.instrument_ids(["FB.US", "META.US"])
    _change(lake, ("FB.US", "META.US", date(2022, 6, 9)))
    assert lake.instrument_ids(["FB.US", "META.US"]) == ids


def test_a_change_told_late_merges_the_id_the_new_ticker_got(lake):
    _add(lake, "FB.US")
    _held_since(lake, date(2020, 1, 1))
    _add(lake, "META.US")  # the vendor sent the new ticker before anyone recorded the change
    company, later = _id(lake, "FB.US"), _id(lake, "META.US")
    _change(lake, ("FB.US", "META.US", date(2022, 6, 9)))
    assert _id(lake, "META.US") == company
    # the id handed out meanwhile still finds the company
    assert lake.tickers_by_instrument_id([later, company]) == {
        later: "META.US",
        company: "META.US",
    }


def test_the_company_a_rename_pushes_out_is_not_merged(lake):
    """META.US named a fund before Facebook took the ticker."""
    _add(lake, "FB.US")
    _add(lake, "META.US")
    _held_since(lake, date(2020, 1, 1))
    company, fund = _id(lake, "FB.US"), _id(lake, "META.US")
    _change(lake, ("FB.US", "META.US", date(2022, 6, 9)))
    assert _id(lake, "META.US") == company
    assert lake.tickers_by_instrument_id([fund]) == {}


def test_two_changes_on_one_day_swap_together(lake):
    """ACE took the CB ticker the day Chubb's history moved to CB_old."""
    _add(lake, "ACE.US")
    _add(lake, "CB.US")
    _held_since(lake, date(2015, 1, 1))
    ace, chubb = _id(lake, "ACE.US"), _id(lake, "CB.US")
    _change(
        lake,
        ("ACE.US", "CB.US", date(2016, 1, 15)),
        ("CB.US", "CB_old.US", date(2016, 1, 15)),
    )
    assert _id(lake, "CB.US") == ace
    assert _id(lake, "CB_old.US") == chubb
    ids = lake.con.execute("SELECT instrument_id FROM instrument_ids").fetchall()
    assert len(ids) == len(set(ids)), "one key per id"


def test_an_older_change_recorded_later_does_not_move_the_wrong_company(lake):
    _add(lake, "FB.US")
    _held_since(lake, date(2020, 1, 1))
    company = _id(lake, "FB.US")
    _change(lake, ("FB.US", "META.US", date(2022, 6, 9)))
    _change(lake, ("META.US", "METV.US", date(2021, 1, 4)))
    assert _id(lake, "META.US") == company


def test_a_future_change_waits_for_its_day(lake):
    _add(lake, "A.US")
    _held_since(lake, date(2020, 1, 1))
    company = _id(lake, "A.US")
    _change(lake, ("A.US", "Z.US", date(2999, 1, 1)))
    assert _id(lake, "A.US") == company
    assert _id(lake, "Z.US") is None


def test_a_reused_ticker_gives_the_old_company_its_id_back(lake):
    """The vendor moves the old company to ``_old``: its ISIN proves it."""
    _add(lake, "INFO.US", isin="US0000000001")
    company = _id(lake, "INFO.US")
    _add(lake, "INFO_old.US", isin="US0000000001")
    assert _id(lake, "INFO.US") == company, "one ISIN on both proves nothing yet"
    _add(lake, "INFO.US", isin="US0000000002")  # another company holds the ticker now
    assert _id(lake, "INFO_old.US") == company
    assert _id(lake, "INFO.US") not in (None, company)


def test_an_isin_change_alone_keeps_the_id(lake):
    """A reverse split or a new domicile changes the ISIN, not the company."""
    _add(lake, "A.US", isin="US0000000001")
    company = _id(lake, "A.US")
    _add(lake, "A.US", isin="US0000000002")
    assert _id(lake, "A.US") == company


def test_ids_join_bars_membership_and_holdings(lake):
    seed_daily_bars(lake, "META.US", date(2021, 1, 4), date(2023, 1, 31))
    seed_daily_bars(lake, "FB.US", date(2025, 1, 6), date(2025, 3, 31))  # a later company
    for ticker in ("META.US", "FB.US"):
        _add(lake, ticker)
    meta, other = _id(lake, "META.US"), _id(lake, "FB.US")
    assert meta is not None
    lake.upsert_universe_membership(
        pd.DataFrame(
            [
                {"universe_id": "u", "ticker": "META.US", "start_date": date(2021, 1, 4)},
                {"universe_id": "u", "ticker": "NEW.US", "start_date": date(2021, 1, 4)},
            ]
        )
    )
    holdings = [
        {"fund": "SPY.US", "holding": "FB.US", "as_of": date(2021, 6, 30), "weight": 0.02},
        {"fund": "SPY.US", "holding": "CASH", "as_of": date(2021, 6, 30), "weight": 0.01},
    ]
    lake.upsert_fund_holdings(pd.DataFrame(holdings).assign(source="eodhd"))
    index = InstrumentIndex(
        lake,
        as_of=datetime.now(UTC).date(),
        changes=StaticSymbolChanges([SymbolChange("FB.US", "META.US", date(2022, 6, 9))]),
    )

    assert index.ids_at([("FB.US", date(2021, 6, 30)), ("FB.US", date(2025, 2, 3))]) == [
        meta,
        other,
    ]
    assert index.ids_at([]) == []
    bars = index.bars(meta, start=date(2021, 1, 1), end=date(2026, 1, 1))
    assert set(bars["ticker"]) == {"META.US"}
    assert set(bars["instrument_id"]) == {meta}
    members = index.membership("u").set_index("ticker")["instrument_id"]
    assert members["META.US"] == meta
    assert members["NEW.US"] is not None
    assert members["NEW.US"] == _id(lake, "NEW.US")
    held = index.fund_holdings(["SPY.US"]).set_index("holding")["instrument_id"]
    assert held["FB.US"] == meta
    assert pd.isna(held["CASH"])
    assert index.bars("ins_unknown").empty


def test_existing_instruments_get_ids_when_the_lake_is_migrated(tmp_path, monkeypatch):
    from stonks.store import lake as lake_module

    files = lake_module.migration_files(lake_module.MIGRATIONS_DIR)
    number = next(n for n, p in files if "provenance" in p.stem)
    monkeypatch.setattr(
        lake_module, "migration_files", lambda folder: [f for f in files if f[0] < number]
    )
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        lake.migrate()
        _add(lake, "A.US", isin="US0000000001")  # an older lake still takes writes
        seed_daily_bars(lake, "A.US", date(2025, 1, 6), date(2025, 1, 10))
        assert lake.instrument_ids(["A.US"]) == {}
        assert lake.bar_writes(["A.US"]).empty
    monkeypatch.undo()
    with DuckDBLake(tmp_path / "lake.duckdb") as lake:
        lake.migrate()
        assert _id(lake, "A.US") is not None


def test_a_universe_refresh_applies_the_recorded_changes(lake):
    from stonks.universes import UniverseDefinition, UniverseStore
    from stonks.universes.refresh import refresh_universe

    _add(lake, "RE.US")
    _held_since(lake, date(2020, 1, 1))
    company = _id(lake, "RE.US")
    UniverseStore(lake).save(
        UniverseDefinition(id="u", kind="list", name="U", spec={"tickers": ["EG.US"]})
    )
    refresh_universe(lake, "u", as_of=TODAY)
    assert _id(lake, "EG.US") == company  # the bundled change RE to EG
