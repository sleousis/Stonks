"""Every line of an ownership report is one stored trade, and an amendment
takes the place of the lines it gives again (SEC Form 4, general
instruction 9: an amendment holds only the lines it adds or corrects)."""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from datetime import date, datetime

import pandas as pd
import pytest

from stonks.factors.registry import get_factor
from stonks.ingest.filing_schemas import CorporateFilingRow
from stonks.ingest.pipeline import _rows_to_df
from stonks.ingest.sources.edgar import parse_form4
from stonks.store import lake as lake_mod
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PointInTimeLake

TICKER = "A.US"
TRADED = date(2026, 3, 2)
#: code, shares, price, shares held after it
Line = tuple[str, float, float | None, float | None]


def _value(tag: str, value: object) -> str:
    return "" if value is None else f"<{tag}><value>{value}</value></{tag}>"


def report(
    number: int,
    accepted: datetime,
    lines: Sequence[Line],
    *,
    form: str = "4",
    owner: str = "Ann",
    ticker: str = TICKER,
    traded: date = TRADED,
):
    """The parsed trades of one ownership report."""
    accession = f"0000000001-26-{number:06d}"
    url = f"https://www.sec.gov/Archives/edgar/data/1/{accession.replace('-', '')}/form4.xml"
    body = "".join(
        "<nonDerivativeTransaction>"
        f"{_value('transactionDate', traded)}"
        f"<transactionCoding><transactionCode>{code}</transactionCode></transactionCoding>"
        "<transactionAmounts>"
        f"{_value('transactionShares', shares)}{_value('transactionPricePerShare', price)}"
        f"{_value('transactionAcquiredDisposedCode', 'A' if code == 'P' else 'D')}"
        "</transactionAmounts><postTransactionAmounts>"
        f"{_value('sharesOwnedFollowingTransaction', after)}</postTransactionAmounts>"
        "</nonDerivativeTransaction>"
        for code, shares, price, after in lines
    )
    xml = (
        f"<ownershipDocument><documentType>{form}</documentType><reportingOwner>"
        f"<reportingOwnerId><rptOwnerCik>{owner}-cik</rptOwnerCik>"
        f"<rptOwnerName>{owner}</rptOwnerName></reportingOwnerId></reportingOwner>"
        f"<nonDerivativeTable>{body}</nonDerivativeTable></ownershipDocument>"
    )
    filing = CorporateFilingRow(
        accession_number=accession,
        ticker=ticker,
        issuer_cik="0000000001",
        form=form,
        filing_date=accepted.date(),
        known_at=accepted,
        url=url,
    )
    return parse_form4(xml, ticker=ticker, filing=filing, url=url)


def store(lake: DuckDBLake, *reports) -> None:
    for rows in reports:
        lake.upsert_insider_transactions(_rows_to_df(rows))


def shown(lake, *cols: str) -> list[tuple]:
    frame = lake.get_insider_transactions(TICKER)
    return sorted(tuple(r) for r in frame[list(cols)].itertuples(index=False, name=None))


SALES: list[Line] = [
    ("S", 1000, 10.00, 9000),
    ("S", 1000, 10.01, 8000),
    ("S", 1000, 10.02, 7000),
    ("S", 1000, 10.03, 6000),
]
FIRST = datetime(2026, 3, 3, 21)
LATER = datetime(2026, 3, 6, 21)


def test_equal_lots_of_one_report_are_all_kept(lake):
    store(lake, report(1, FIRST, SALES))
    assert shown(lake, "price") == [(10.00,), (10.01,), (10.02,), (10.03,)]
    # reading the same report again adds nothing
    store(lake, report(1, FIRST, SALES))
    assert lake.count_rows("insider_transactions") == 4


def test_net_buying_counts_every_lot_and_an_amended_purchase_once(lake):
    store(
        lake,
        report(1, FIRST, [*SALES, ("P", 1000, 10.00, 7000)]),
        report(2, LATER, [("P", 1000, 10.00, 7000)], form="4/A"),
    )
    got = get_factor("insider_net_buying").values_at(lake, [TICKER], datetime(2026, 3, 10))
    assert got[TICKER] == pytest.approx((10_000 - 40_060) / 50_060)


def test_two_identical_lots_of_one_report_are_two_trades(lake):
    twice: list[Line] = [("S", 500, 10.0, 4000), ("S", 500, 10.0, 4000)]
    store(lake, report(1, FIRST, twice))
    assert len(shown(lake, "shares")) == 2
    # and the same report filed again is the same two trades
    store(lake, report(2, LATER, twice))
    assert len(shown(lake, "shares")) == 2


@pytest.mark.parametrize(
    ("amended", "expected"),
    [
        # the price of one lot was wrong: only that lot is given again
        (
            [("S", 1000, 10.51, 8000)],
            [(1000, 10.00), (1000, 10.02), (1000, 10.03), (1000, 10.51)],
        ),
        # the size of one lot was wrong, so its holding after it moved too
        (
            [("S", 1500, 10.03, 5500)],
            [(1000, 10.00), (1000, 10.01), (1000, 10.02), (1500, 10.03)],
        ),
        # a lot of the same size was left out
        (
            [("S", 1000, 10.04, 5000)],
            [(1000, 10.00), (1000, 10.01), (1000, 10.02), (1000, 10.03), (1000, 10.04)],
        ),
        # a lot of another size at the same price was left out: it starts at
        # the holding the last lot ended with
        (
            [("S", 400, 10.03, 5600)],
            [(400, 10.03), (1000, 10.00), (1000, 10.01), (1000, 10.02), (1000, 10.03)],
        ),
        # only the holding was wrong: the trade itself is the same one
        (
            [("S", 1000, 10.03, 5000)],
            [(1000, 10.00), (1000, 10.01), (1000, 10.02), (1000, 10.03)],
        ),
        # the whole report again, with one price corrected
        (
            [*SALES[:3], ("S", 1000, 10.53, 6000)],
            [(1000, 10.00), (1000, 10.01), (1000, 10.02), (1000, 10.53)],
        ),
        # the whole report again, the first size corrected: every holding moved
        (
            [("S", 900, 10.00, 9100), *[(c, s, p, (a or 0) + 100) for c, s, p, a in SALES[1:]]],
            [(900, 10.00), (1000, 10.01), (1000, 10.02), (1000, 10.03)],
        ),
        # one lot carried the wrong code
        (
            [("F", 1000, 10.03, 6000)],
            [(1000, 10.00), (1000, 10.01), (1000, 10.02), (1000, 10.03)],
        ),
    ],
)
def test_an_amendment_replaces_only_the_lines_it_gives_again(lake, amended, expected):
    store(lake, report(1, FIRST, SALES), report(2, LATER, amended, form="4/A"))
    assert shown(lake, "shares", "price") == sorted(expected)


def test_an_amended_trade_day_replaces_the_first_one(lake):
    line: list[Line] = [("P", 300, 20.0, 1300)]
    store(
        lake,
        report(1, FIRST, line),
        report(2, LATER, line, form="4/A", traded=date(2026, 3, 1)),
    )
    assert shown(lake, "transaction_date") == [(date(2026, 3, 1),)]


def test_a_second_amendment_replaces_the_first(lake):
    store(
        lake,
        report(1, FIRST, [("P", 300, 20.0, 1300)]),
        report(2, LATER, [("P", 300, 21.0, 1300)], form="4/A"),
        report(3, datetime(2026, 3, 9, 21), [("P", 300, 22.0, 1300)], form="4/A"),
    )
    assert shown(lake, "price") == [(22.0,)]


def test_an_amendment_never_touches_another_persons_trade(lake):
    line: list[Line] = [("P", 300, 20.0, 1300)]
    store(lake, report(1, FIRST, line), report(2, LATER, line, form="4/A", owner="Bob"))
    assert shown(lake, "owner_name") == [("Ann",), ("Bob",)]


def test_a_new_report_of_an_equal_trade_is_a_second_trade(lake):
    # not an amendment, and the holding moved on: the person sold twice
    store(
        lake,
        report(1, FIRST, [("S", 1000, 10.0, 9000)]),
        report(2, LATER, [("S", 1000, 10.0, 8000)]),
    )
    assert len(shown(lake, "shares")) == 2


def test_the_first_report_counts_until_its_amendment_is_accepted(lake):
    store(
        lake,
        report(1, FIRST, SALES),
        report(2, LATER, [("S", 1000, 10.51, 8000)], form="4/A"),
    )

    def seen(day: datetime) -> list[float]:
        view = PointInTimeLake(lake, day)
        frame = view.get_insider_transactions(TICKER)
        assert "replaced_by" not in frame.columns
        return sorted(frame["price"])

    assert seen(datetime(2026, 3, 2)) == []
    assert seen(datetime(2026, 3, 5)) == [10.00, 10.01, 10.02, 10.03]
    assert seen(datetime(2026, 3, 6)) == [10.00, 10.02, 10.03, 10.51]


def test_the_order_the_reports_are_stored_in_does_not_matter(lake):
    store(
        lake,
        report(2, LATER, [("S", 1000, 10.51, 8000)], form="4/A"),
        report(1, FIRST, SALES),
    )
    assert shown(lake, "price") == [(10.00,), (10.02,), (10.03,), (10.51,)]


# ---- a source without line numbers, and rows stored before they existed --------------


def unnumbered(rows) -> pd.DataFrame:
    """The lines as a source without line numbers gives them."""
    return _rows_to_df(rows).drop(columns=["accession_number", "line", "form"])


def test_equal_lots_without_line_numbers_are_kept(lake):
    lots = unnumbered(report(1, FIRST, SALES))
    lake.upsert_insider_transactions(lots)
    lake.upsert_insider_transactions(lots)
    assert lake.count_rows("insider_transactions") == 4


def test_one_report_from_two_sources_counts_once(lake):
    rows = report(1, FIRST, SALES)
    other = unnumbered(rows).assign(
        sec_link="http://www.sec.gov/Archives/edgar/data/1/000000000126000001/xslF345X05/form4.xml",
        known_at=pd.NaT,
    )
    lake.upsert_insider_transactions(other)
    assert len(shown(lake, "price")) == 4
    store(lake, rows)
    assert shown(lake, "price") == [(10.00,), (10.01,), (10.02,), (10.03,)]


#: The key of migration 010, as rows stored before migration 042 carry it.
_OLD_KEY = """md5(concat_ws(chr(31),
    COALESCE('v' || ticker, 'n'),
    COALESCE('v' || CAST(CAST(transaction_date AS DATE) AS VARCHAR), 'n'),
    COALESCE('v' || owner_name, 'n'),
    COALESCE('v' || transaction_code, 'n'),
    COALESCE('v' || CAST(CAST(shares AS DOUBLE) AS VARCHAR), 'n'),
    COALESCE('v' || sec_link, 'n')
))"""


def store_as_before(lake: DuckDBLake, *reports) -> None:
    """Rows as a lake held them before lines had numbers: of the lots of one
    size in a report, only the last."""
    frame = pd.concat([unnumbered(r) for r in reports])
    cols = [c for c in frame.columns if c != "form"]
    with lake._registered(frame, "_old"):
        lake.con.execute(
            f"INSERT INTO insider_transactions ({', '.join(cols)}, natural_key)"
            f" SELECT {', '.join(cols)}, {_OLD_KEY} FROM _old"
            f" QUALIFY row_number() OVER (PARTITION BY {_OLD_KEY} ORDER BY price DESC) = 1"
        )


def test_reading_a_report_again_brings_its_lots_back_and_doubles_nothing(lake):
    rows = report(1, FIRST, [*SALES, ("P", 700, 10.0, 6700)])
    store_as_before(lake, rows)
    assert shown(lake, "shares", "price") == [(700, 10.0), (1000, 10.03)]
    store(lake, rows)
    assert lake.count_rows("insider_transactions") == 5
    assert len(shown(lake, "price")) == 5
    # what was stored before is kept beside the trades
    kept = lake.sql("SELECT shares, price FROM insider_transactions_replaced ORDER BY shares")
    assert kept.values.tolist() == [[700, 10.0], [1000, 10.03]]
    store(lake, rows)
    assert lake.count_rows("insider_transactions") == 5
    assert lake.count_rows("insider_transactions_replaced") == 2


def test_an_old_row_a_new_fetch_does_not_name_stays(lake):
    store_as_before(lake, report(1, FIRST, SALES))
    lake.upsert_insider_transactions(unnumbered(report(1, FIRST, SALES[:2])))
    assert shown(lake, "price") == [(10.00,), (10.01,), (10.03,)]


def test_rows_stored_before_know_an_amendment_by_its_stored_filing(lake):
    first, second = (
        report(1, FIRST, [("P", 300, 20.0, 1300)]),
        report(2, LATER, [("P", 300, 21.0, 1300)], form="4/A"),
    )
    store_as_before(lake, first, second)
    assert shown(lake, "price") == [(20.0,), (21.0,)]
    lake.upsert_corporate_filings(
        pd.DataFrame(
            [
                {
                    "accession_number": f"0000000001-26-{n:06d}",
                    "ticker": TICKER,
                    "issuer_cik": "0000000001",
                    "form": form,
                    "filing_date": at.date(),
                    "known_at": at,
                    "source": "edgar",
                }
                for n, form, at in ((1, "4", FIRST), (2, "4/A", LATER))
            ]
        )
    )
    assert shown(lake, "price") == [(21.0,)]


def test_a_run_made_before_the_lines_had_numbers_still_verifies(lake):
    """The new columns are not part of a run's data fingerprint, the lines are."""
    from stonks.lab.manifest import _table_hash

    def fingerprint() -> str | None:
        return _table_hash(lake, "insider_transactions", [TICKER], date(2026, 4, 1))

    store_as_before(lake, report(1, FIRST, SALES))
    before = fingerprint()
    lake.con.execute(
        "UPDATE insider_transactions SET form = '4', accession_number = 'x', line = NULL"
    )
    assert fingerprint() == before
    store(lake, report(1, FIRST, SALES))
    assert fingerprint() != before


@pytest.mark.real_migrations
def test_a_lake_from_before_the_line_numbers_moves_up_with_its_rows(tmp_path, monkeypatch):
    old_dir = tmp_path / "old_migrations"
    old_dir.mkdir()
    for path in lake_mod.MIGRATIONS_DIR.glob("*.sql"):
        if int(path.stem.split("_", 1)[0]) < 42:
            shutil.copy(path, old_dir / path.name)
    with monkeypatch.context() as before:
        before.setattr(lake_mod, "MIGRATIONS_DIR", old_dir)
        lake = DuckDBLake(tmp_path / "old.duckdb")
        lake.migrate()
        store_as_before(lake, report(1, FIRST, SALES))
    try:
        lake.migrate()
        assert shown(lake, "price") == [(10.03,)]
        store(lake, report(1, FIRST, SALES))
        assert len(shown(lake, "price")) == 4
    finally:
        lake.close()
