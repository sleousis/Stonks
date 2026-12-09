"""Point-in-time read helpers on the lake: statements visible as of a date
(by filing date, or period end + a conservative lag when the filing date is
unknown) and macro observations visible after a publication lag."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from stonks.store.lake import DuckDBLake


@pytest.fixture
def lake(tmp_path):
    db = DuckDBLake(tmp_path / "lake.duckdb")
    db.migrate()
    db.upsert_income_statement(
        pd.DataFrame(
            [
                # filed normally
                {
                    "ticker": "A.US",
                    "period_end": date(2024, 3, 31),
                    "frequency": "Q",
                    "filing_date": date(2024, 5, 2),
                    "revenue": 100.0,
                    "net_income": 10.0,
                },
                # filing date unknown -> period_end + lag
                {
                    "ticker": "A.US",
                    "period_end": date(2024, 6, 30),
                    "frequency": "Q",
                    "filing_date": None,
                    "revenue": 110.0,
                    "net_income": 11.0,
                },
                # nonsense filing date before period end -> clamp to period end
                {
                    "ticker": "A.US",
                    "period_end": date(2024, 9, 30),
                    "frequency": "Q",
                    "filing_date": date(2024, 9, 1),
                    "revenue": 120.0,
                    "net_income": 12.0,
                },
                {
                    "ticker": "A.US",
                    "period_end": date(2023, 12, 31),
                    "frequency": "A",
                    "filing_date": date(2024, 2, 20),
                    "revenue": 400.0,
                    "net_income": 40.0,
                },
                {
                    "ticker": "B.US",
                    "period_end": date(2024, 3, 31),
                    "frequency": "Q",
                    "filing_date": date(2024, 4, 20),
                    "revenue": 5.0,
                },
            ]
        )
    )
    yield db
    db.close()


def test_statement_history_adds_available_date(lake):
    df = lake.get_statement_history("income_statement", "A.US", missing_filing_lag_days=90)
    assert list(df["period_end"]) == sorted(df["period_end"])
    avail = dict(zip(df["period_end"], df["available_date"], strict=True))
    # the day after the filing date (BE-22)
    assert avail[date(2024, 3, 31)] == date(2024, 5, 3)
    assert avail[date(2024, 6, 30)] == date(2024, 9, 28)  # + 90 days
    assert avail[date(2024, 9, 30)] == date(2024, 9, 30)  # clamped
    assert avail[date(2023, 12, 31)] == date(2024, 2, 21)
    assert set(df["ticker"]) == {"A.US"}
    assert "revenue" in df.columns


def test_statements_as_of_hides_unfiled_rows(lake):
    df = lake.get_statements_as_of("income_statement", "A.US", date(2024, 5, 2))
    assert list(df["period_end"]) == [date(2023, 12, 31)]
    df = lake.get_statements_as_of("income_statement", "A.US", date(2024, 5, 3))
    # newest first
    assert list(df["period_end"]) == [date(2024, 3, 31), date(2023, 12, 31)]


def test_a_statement_is_known_from_the_day_after_its_filing(lake):
    # A filing dated 2 May may be accepted up to the evening, after the
    # daily tick has run, so the run on 2 May must not use it. The run on
    # 3 May may (BE-22, reversing the DS-06 reading).
    on = lake.get_statements_as_of("income_statement", "A.US", date(2024, 5, 2))
    assert date(2024, 3, 31) not in set(on["period_end"])
    after = lake.get_statements_as_of("income_statement", "A.US", date(2024, 5, 3))
    assert date(2024, 3, 31) in set(after["period_end"])


def test_a_restated_statement_is_read_from_when_stonks_saw_it(lake):
    """P12, DuckDB 018: the restatement below is first seen now, long after
    its filing date, so earlier days keep reading the numbers as filed."""
    lake.upsert_income_statement(
        pd.DataFrame(
            [
                {
                    "ticker": "A.US",
                    "period_end": date(2024, 3, 31),
                    "frequency": "Q",
                    "filing_date": date(2024, 8, 1),
                    "revenue": 90.0,
                }
            ]
        )
    )
    q1 = date(2024, 3, 31)
    for day in (date(2024, 7, 1), date(2024, 8, 2)):
        seen = lake.get_statements_as_of("income_statement", "A.US", day)
        assert seen[seen["period_end"] == q1].iloc[0]["revenue"] == 100.0
    today = datetime.now(UTC).replace(tzinfo=None) + timedelta(minutes=1)
    after = lake.get_statements_as_of("income_statement", "A.US", date(2024, 8, 2), known_by=today)
    row = after[after["period_end"] == q1].iloc[0]
    assert row["revenue"] == 90.0 and row["net_income"] == 10.0
    assert (
        lake.get_income_statement("A.US")
        .set_index("period_end")
        .loc[pd.Timestamp(q1), "revenue"]
        .item()
        == 90.0
    )


def test_members_between_treats_end_date_as_the_first_day_out(lake):
    lake.upsert_universe_membership(
        pd.DataFrame(
            [
                {
                    "universe_id": "u",
                    "ticker": "A.US",
                    "start_date": date(2024, 1, 1),
                    "end_date": date(2024, 6, 1),
                }
            ]
        )
    )
    assert lake.members_between("u", date(2024, 6, 1), date(2024, 6, 30)) == []
    assert lake.members_between("u", date(2024, 5, 31), date(2024, 6, 30)) == ["A.US"]
    assert lake.members_between("u", date(2023, 6, 1), date(2024, 1, 1)) == ["A.US"]
    assert lake.members_as_of("u", date(2024, 6, 1)) == []


def test_statements_as_of_applies_missing_filing_lag(lake):
    q2 = date(2024, 6, 30)
    before = lake.get_statements_as_of(
        "income_statement", "A.US", date(2024, 9, 27), missing_filing_lag_days=90
    )
    assert q2 not in set(before["period_end"])
    on = lake.get_statements_as_of(
        "income_statement", "A.US", date(2024, 9, 28), missing_filing_lag_days=90
    )
    assert q2 in set(on["period_end"])


def test_statements_as_of_filters_frequency(lake):
    df = lake.get_statements_as_of("income_statement", "A.US", date(2025, 1, 1), frequency="A")
    assert list(df["frequency"]) == ["A"]


def test_statements_as_of_accepts_datetimes(lake):
    from datetime import datetime

    df = lake.get_statements_as_of("income_statement", "A.US", datetime(2024, 5, 3, 16, 0))
    assert date(2024, 3, 31) in set(df["period_end"])
    df = lake.get_statements_as_of("income_statement", "A.US", datetime(2024, 5, 2, 16, 0))
    assert date(2024, 3, 31) not in set(df["period_end"])


def test_statement_helpers_reject_unknown_tables(lake):
    with pytest.raises(ValueError, match="statement"):
        lake.get_statement_history("bars", "A.US")
    with pytest.raises(ValueError, match="statement"):
        lake.get_statements_as_of("instruments; DROP TABLE bars", "A.US", date(2025, 1, 1))


def test_statement_history_of_unknown_ticker_is_empty_with_columns(lake):
    df = lake.get_statement_history("balance_sheet", "NOPE.US")
    assert df.empty
    assert {"period_end", "available_date", "total_assets"} <= set(df.columns)


# ---- macro -------------------------------------------------------------------


@pytest.fixture
def macro_lake(lake):
    lake.upsert_macro_indicators(
        pd.DataFrame(
            [
                {
                    "country_iso": "USA",
                    "indicator": "unemployment_total_percent",
                    "observation_date": date(2022, 12, 31),
                    "period": "annual",
                    "country_name": "United States",
                    "value": 3.6,
                },
                {
                    "country_iso": "USA",
                    "indicator": "unemployment_total_percent",
                    "observation_date": date(2023, 12, 31),
                    "period": "annual",
                    "country_name": "United States",
                    "value": 3.9,
                },
                {
                    "country_iso": "DEU",
                    "indicator": "unemployment_total_percent",
                    "observation_date": date(2023, 12, 31),
                    "period": "annual",
                    "country_name": "Germany",
                    "value": 3.0,
                },
            ]
        )
    )
    return lake


def test_macro_series_returns_one_series_oldest_first(macro_lake):
    df = macro_lake.get_macro_series("USA", "unemployment_total_percent", stamped_at="period_end")
    assert list(df["observation_date"]) == [date(2022, 12, 31), date(2023, 12, 31)]
    assert list(df["value"]) == [3.6, 3.9]
    # With no lag each annual print takes its default 90 days (REQ-DATA-PIT-6).
    assert list(df["available_date"]) == [d + timedelta(days=90) for d in df["observation_date"]]


def test_macro_series_as_of_respects_publication_lag(macro_lake):
    df = macro_lake.get_macro_series(
        "USA",
        "unemployment_total_percent",
        as_of=date(2024, 3, 29),
        publication_lag_days=90,
        stamped_at="period_end",
    )
    assert list(df["observation_date"]) == [date(2022, 12, 31)]
    df = macro_lake.get_macro_series(
        "USA",
        "unemployment_total_percent",
        as_of=date(2024, 3, 30),
        publication_lag_days=90,
        stamped_at="period_end",
    )
    assert list(df["observation_date"]) == [date(2022, 12, 31), date(2023, 12, 31)]
    assert df["available_date"].iloc[-1] == date(2024, 3, 30)


def test_shares_outstanding_history_oldest_first(lake):
    lake.upsert_shares_outstanding(
        pd.DataFrame(
            [
                {"ticker": "A.US", "date": date(2024, 6, 30), "shares": 1_000.0},
                {"ticker": "A.US", "date": date(2024, 3, 31), "shares": 900.0},
                {"ticker": "B.US", "date": date(2024, 3, 31), "shares": 5.0},
            ]
        )
    )
    df = lake.get_shares_outstanding("A.US")
    assert list(df["date"]) == [date(2024, 3, 31), date(2024, 6, 30)]
    assert list(df["shares"]) == [900.0, 1_000.0]


def test_macro_series_rejects_negative_lag(macro_lake):
    with pytest.raises(ValueError, match="lag"):
        macro_lake.get_macro_series("USA", "x", publication_lag_days=-1)


@pytest.mark.parametrize(
    ("observation_date", "period", "period_end"),
    [
        (date(2023, 1, 1), "annual", date(2023, 12, 31)),
        (date(2023, 4, 1), "quarterly", date(2023, 6, 30)),
        (date(2024, 2, 1), "monthly", date(2024, 2, 29)),
        (date(2023, 1, 1), None, date(2023, 12, 31)),  # unknown cadence: assume a year
    ],
)
def test_period_start_stamps_are_available_only_after_the_period_ends(
    lake, observation_date, period, period_end
):
    """Vendors like EODHD stamp an annual observation at the start of the
    year it describes (2023-01-01 = full-year 2023). It can't be known
    before that year is over, whatever the publication lag."""
    lake.upsert_macro_indicators(
        pd.DataFrame(
            [
                {
                    "country_iso": "USA",
                    "indicator": "x",
                    "observation_date": observation_date,
                    "period": period,
                    "country_name": "United States",
                    "value": 1.0,
                }
            ]
        )
    )
    df = lake.get_macro_series(
        "USA", "x", publication_lag_days=10, allow_shorter_lag=True
    )  # default: period_start
    assert df["available_date"].iloc[0] == period_end + timedelta(days=10)


def test_macro_series_rejects_unknown_stamp(macro_lake):
    with pytest.raises(ValueError, match="stamped_at"):
        macro_lake.get_macro_series("USA", "x", stamped_at="middle")


# ---- default publication lags (REQ-DATA-PIT-6) -------------------------------------


def _one_print(lake, period, indicator="x", observation_date=date(2024, 1, 31)):
    lake.upsert_macro_indicators(
        pd.DataFrame(
            [
                {
                    "country_iso": "USA",
                    "indicator": indicator,
                    "observation_date": observation_date,
                    "period": period,
                    "country_name": "United States",
                    "value": 1.0,
                }
            ]
        )
    )


@pytest.mark.parametrize(
    ("period", "lag"), [("monthly", 15), ("quarterly", 30), ("annual", 90), (None, 0)]
)
def test_a_macro_series_takes_its_default_lag(lake, period, lag):
    _one_print(lake, period)
    df = lake.get_macro_series("USA", "x", stamped_at="period_end")
    assert df["available_date"].iloc[0] == date(2024, 1, 31) + timedelta(days=lag)
    seen = lake.get_macro_series("USA", "x", as_of=date(2024, 1, 31), stamped_at="period_end")
    assert len(seen) == (1 if lag == 0 else 0)


def test_a_named_series_has_its_own_default(lake):
    _one_print(lake, None, indicator="vix_spot")
    df = lake.get_macro_series("USA", "vix_spot", stamped_at="period_end")
    assert df["available_date"].iloc[0] == date(2024, 1, 31)


def test_a_longer_lag_is_fine_but_a_shorter_one_must_say_so(lake):
    from stonks.store.macro_lags import ShorterLagError

    _one_print(lake, "monthly")
    longer = lake.get_macro_series("USA", "x", publication_lag_days=40, stamped_at="period_end")
    assert longer["available_date"].iloc[0] == date(2024, 3, 11)
    with pytest.raises(ShorterLagError, match="allow_shorter_lag"):
        lake.get_macro_series("USA", "x", publication_lag_days=0, stamped_at="period_end")
    shorter = lake.get_macro_series(
        "USA", "x", publication_lag_days=0, stamped_at="period_end", allow_shorter_lag=True
    )
    assert shorter["available_date"].iloc[0] == date(2024, 1, 31)


def test_the_point_in_time_view_uses_the_default_lag(lake):
    from stonks.store.pit import PointInTimeLake

    _one_print(lake, "monthly")
    early = PointInTimeLake(lake, date(2024, 2, 10))
    assert early.get_macro_series("USA", "x", stamped_at="period_end").empty
    late = PointInTimeLake(lake, date(2024, 2, 16))
    assert len(late.get_macro_series("USA", "x", stamped_at="period_end")) == 1
