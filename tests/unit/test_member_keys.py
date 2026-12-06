"""Point-in-time member key resolution (universes/member_keys.py): a
universe member reads the stored series that holds its history over its
own member window. Hermetic: canned symbol changes, no vendor calls."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.store.lake import DuckDBLake
from stonks.universes import UniverseDefinition, UniverseStore
from stonks.universes.base import IndexChange, IndexHistory, MembershipSpan
from stonks.universes.member_keys import (
    BundledSymbolChanges,
    LakeMemberKeyResolver,
    StaticSymbolChanges,
    SymbolChange,
)
from stonks.universes.refresh import refresh_universe
from tests.fixtures.universes import seed_daily_bars

AS_OF = date(2025, 6, 30)


@pytest.fixture(params=["duckdb", "parquet"])
def lake(request, tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb", bar_backend=request.param)
    lk.migrate()
    yield lk
    lk.close()


def _instrument(lake, ticker: str, *, delisted: bool = False) -> None:
    lake.upsert_instrument_profile(
        pd.DataFrame([{"id": ticker, "exchange": "US", "is_delisted": delisted}])
    )


def _resolve(lake, spans, changes=()):
    return LakeMemberKeyResolver(StaticSymbolChanges(changes)).resolve(lake, spans, AS_OF)


def _keys(out) -> list[tuple[str, date, date | None]]:
    return sorted((s.ticker, s.start_date, s.end_date) for s in out.spans)


def test_a_case_variant_resolves_to_the_stored_key(lake):
    seed_daily_bars(lake, "CSRA_old.US", date(2016, 1, 4), date(2018, 3, 30))
    _instrument(lake, "INFO_old1.US", delisted=True)
    out = _resolve(
        lake,
        [
            MembershipSpan("CSRA_OLD.US", date(2016, 4, 4), date(2018, 4, 4)),
            MembershipSpan("INFO_OLD1.US", date(2016, 6, 1), date(2022, 2, 28)),
        ],
    )
    assert _keys(out) == [
        ("CSRA_old.US", date(2016, 4, 4), date(2018, 4, 4)),
        ("INFO_old1.US", date(2016, 6, 1), date(2022, 2, 28)),
    ]
    assert out.warnings == []


def test_a_renamed_member_reads_the_new_key_before_the_change(lake):
    seed_daily_bars(lake, "EG.US", date(2017, 1, 2), date(2017, 3, 31))
    out = _resolve(
        lake,
        [MembershipSpan("RE.US", date(2017, 1, 2), date(2023, 7, 10))],
        [SymbolChange("RE.US", "EG.US", date(2023, 7, 10))],
    )
    assert _keys(out) == [("EG.US", date(2017, 1, 2), date(2023, 7, 10))]


def test_a_span_across_the_change_is_split_point_in_time(lake):
    out = _resolve(
        lake,
        [MembershipSpan("FB.US", date(2013, 12, 23), None)],
        [SymbolChange("FB.US", "META.US", date(2022, 6, 9))],
    )
    assert _keys(out) == [
        ("FB.US", date(2022, 6, 9), None),
        ("META.US", date(2013, 12, 23), date(2022, 6, 9)),
    ]


def test_changes_chain_and_adjacent_spans_merge(lake):
    out = _resolve(
        lake,
        [
            MembershipSpan("HCP.US", date(2008, 3, 31), date(2019, 11, 5)),
            MembershipSpan("PEAK.US", date(2019, 11, 5), date(2024, 3, 4)),
            MembershipSpan("DOC.US", date(2024, 3, 4), None),
        ],
        [
            SymbolChange("HCP.US", "PEAK.US", date(2019, 11, 5)),
            SymbolChange("PEAK.US", "DOC.US", date(2024, 3, 4)),
        ],
    )
    assert _keys(out) == [("DOC.US", date(2008, 3, 31), None)]


def test_a_reused_symbol_reads_the_old_series_that_covers_the_window(lake):
    # Praxair left in 2018; PX.US now names a later company
    seed_daily_bars(lake, "PX_old.US", date(2017, 1, 2), date(2018, 10, 30))
    seed_daily_bars(lake, "PX.US", date(2024, 1, 2), date(2024, 3, 29))
    out = _resolve(lake, [MembershipSpan("PX.US", date(2016, 1, 4), date(2018, 10, 31))])
    assert _keys(out) == [("PX_old.US", date(2016, 1, 4), date(2018, 10, 31))]


def test_a_reused_symbol_with_no_history_is_kept_with_a_warning(lake):
    seed_daily_bars(lake, "LB.US", date(2024, 9, 26), date(2024, 12, 31))
    out = _resolve(lake, [MembershipSpan("LB.US", date(2016, 1, 4), date(2021, 8, 3))])
    assert _keys(out) == [("LB.US", date(2016, 1, 4), date(2021, 8, 3))]
    assert len(out.warnings) == 1
    assert "LB.US" in out.warnings[0] and "2024-09-26" in out.warnings[0]


def test_an_unknown_member_is_kept_with_a_warning(lake):
    _instrument(lake, "A.US")  # the lake lists symbols, ZZZ is not one
    out = _resolve(lake, [MembershipSpan("ZZZ.US", date(2016, 1, 4), date(2017, 1, 3))])
    assert _keys(out) == [("ZZZ.US", date(2016, 1, 4), date(2017, 1, 3))]
    assert len(out.warnings) == 1 and "ZZZ.US" in out.warnings[0]


def test_a_lake_that_lists_nothing_yet_warns_about_nothing(lake):
    out = _resolve(lake, [MembershipSpan("ZZZ.US", date(2016, 1, 4), date(2017, 1, 3))])
    assert out.warnings == []


def test_a_known_member_without_bars_yet_needs_no_warning(lake):
    _instrument(lake, "A.US")
    out = _resolve(lake, [MembershipSpan("A.US", date(2016, 1, 4), None)])
    assert _keys(out) == [("A.US", date(2016, 1, 4), None)] and out.warnings == []


def test_the_bundled_changes_cover_the_sp500_renames():
    changes = {(c.old, c.new) for c in BundledSymbolChanges().changes()}
    for pair in [
        ("RE.US", "EG.US"),
        ("ACE.US", "CB.US"),
        ("MHFI.US", "SPGI.US"),
        ("FB.US", "META.US"),
        ("PCLN.US", "BKNG.US"),
        ("LB.US", "BBWI.US"),
        ("HCP.US", "PEAK.US"),
    ]:
        assert pair in changes


def test_refresh_stores_the_resolved_keys(lake):
    seed_daily_bars(lake, "CSRA_old.US", date(2016, 1, 4), date(2018, 3, 30))
    seed_daily_bars(lake, "SPGI.US", date(2015, 1, 2), date(2015, 3, 31))
    store = UniverseStore(lake)
    store.save_index_history(
        IndexHistory(
            index_id="sp500",
            as_of=date(2025, 6, 30),
            constituents=("SPGI.US",),
            changes=(
                IndexChange("CSRA_OLD.US", date(2016, 4, 4), "add"),
                IndexChange("CSRA_OLD.US", date(2018, 4, 4), "remove"),
                IndexChange("MHFI.US", date(2015, 1, 2), "add"),
                IndexChange("MHFI.US", date(2016, 4, 28), "remove"),
                IndexChange("SPGI.US", date(2016, 4, 28), "add"),
            ),
        )
    )
    store.save(UniverseDefinition(id="sp500", kind="index", spec={"index_id": "sp500"}))
    result = refresh_universe(lake, "sp500", as_of=AS_OF)
    assert lake.members_between("sp500", date(2016, 1, 1), date(2018, 1, 1)) == [
        "CSRA_old.US",
        "SPGI.US",
    ]
    assert result.members == 2


def test_a_chain_skips_the_new_keys_change_on_the_same_day(lake):
    # Under Armour, 2016-12-07: class A moved from UA to UAA and class C
    # (UA-C) took UA. UA.US holds class C, UAA.US class A.
    seed_daily_bars(lake, "UA.US", date(2016, 4, 8), date(2016, 12, 30))
    seed_daily_bars(lake, "UAA.US", date(2015, 1, 2), date(2016, 12, 30))
    out = _resolve(
        lake,
        [
            MembershipSpan("UA.US", date(2015, 1, 2), date(2016, 12, 7)),
            MembershipSpan("UA-C.US", date(2016, 4, 8), date(2016, 12, 7)),
        ],
        [
            SymbolChange("UA.US", "UAA.US", date(2016, 12, 7)),
            SymbolChange("UA-C.US", "UA.US", date(2016, 12, 7)),
        ],
    )
    assert _keys(out) == [
        ("UA.US", date(2016, 4, 8), date(2016, 12, 7)),
        ("UAA.US", date(2015, 1, 2), date(2016, 12, 7)),
    ]


def test_a_change_applies_only_from_its_valid_from(lake):
    out = _resolve(
        lake,
        [MembershipSpan("OLD.US", date(2010, 1, 4), date(2020, 1, 2))],
        [SymbolChange("OLD.US", "NEW.US", date(2020, 1, 2), valid_from=date(2015, 1, 2))],
    )
    assert _keys(out) == [
        ("NEW.US", date(2015, 1, 2), date(2020, 1, 2)),
        ("OLD.US", date(2010, 1, 4), date(2015, 1, 2)),
    ]


def test_two_native_spans_of_one_key_stay_apart(lake):
    # old Fox (21st Century Fox B) then new Fox under the same symbol: the
    # reused-ticker guard judges each span on its own
    seed_daily_bars(lake, "FOX.US", date(2019, 3, 13), date(2019, 6, 28))
    out = _resolve(
        lake,
        [
            MembershipSpan("FOX.US", date(2015, 9, 21), date(2019, 3, 19)),
            MembershipSpan("FOX.US", date(2019, 3, 19), None),
        ],
    )
    assert _keys(out) == [
        ("FOX.US", date(2015, 9, 21), date(2019, 3, 19)),
        ("FOX.US", date(2019, 3, 19), None),
    ]


def test_the_lake_stores_symbol_changes(lake):
    rows = pd.DataFrame(
        [
            {
                "old_symbol": "HCN.US",
                "new_symbol": "WELL.US",
                "valid_from": None,
                "valid_to": date(2018, 2, 28),
                "source": "operator",
                "note": "Welltower",
            }
        ]
    )
    assert lake.upsert_symbol_changes(rows) == 1
    assert lake.upsert_symbol_changes(rows) == 1  # idempotent
    stored = lake.get_symbol_changes()
    assert len(stored) == 1
    assert stored.iloc[0]["new_symbol"] == "WELL.US"
    assert stored.iloc[0]["valid_to"] == date(2018, 2, 28)


def test_the_resolver_reads_the_lakes_symbol_changes(lake):
    seed_daily_bars(lake, "WELL.US", date(2015, 1, 2), date(2015, 3, 31))
    lake.upsert_symbol_changes(
        pd.DataFrame(
            [
                {
                    "old_symbol": "HCN.US",
                    "new_symbol": "WELL.US",
                    "valid_from": None,
                    "valid_to": date(2018, 2, 28),
                    "source": "operator",
                    "note": None,
                }
            ]
        )
    )
    out = _resolve(lake, [MembershipSpan("HCN.US", date(2015, 1, 2), date(2018, 2, 28))])
    assert _keys(out) == [("WELL.US", date(2015, 1, 2), date(2018, 2, 28))]


def test_the_curated_seed_covers_the_sp500_renames_found_in_2026():
    changes = {(c.old, c.new): c.effective for c in BundledSymbolChanges().changes()}
    assert changes[("HCN.US", "WELL.US")] == date(2018, 2, 28)
    assert changes[("NU.US", "ES.US")] == date(2015, 2, 19)
    assert changes[("Q.US", "IQV.US")] == date(2017, 11, 15)
    assert changes[("UA.US", "UAA.US")] == date(2016, 12, 7)
    assert changes[("UA-C.US", "UA.US")] == date(2016, 12, 7)


def test_a_buyer_that_took_the_targets_symbol_keeps_the_target_apart(lake):
    # ACE bought Chubb Corp and took CB: CB.US holds ACE's history, old
    # Chubb's would sit under CB_old.US
    seed_daily_bars(lake, "CB.US", date(2015, 1, 2), date(2016, 3, 31))
    out = LakeMemberKeyResolver(BundledSymbolChanges()).resolve(
        lake,
        [
            MembershipSpan("ACE.US", date(2015, 1, 1), date(2016, 1, 15)),
            MembershipSpan("CB.US", date(2015, 1, 1), date(2016, 1, 15)),
            MembershipSpan("CB.US", date(2016, 1, 15), None),
        ],
        AS_OF,
    )
    assert _keys(out) == [
        ("CB.US", date(2015, 1, 1), None),
        ("CB_old.US", date(2015, 1, 1), date(2016, 1, 15)),
    ]
