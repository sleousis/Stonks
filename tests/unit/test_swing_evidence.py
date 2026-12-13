"""Report-only event evidence of ``investments_swing`` (R-53-1, R-54-1,
R-100-1, R-140-1, R-1363-1, R-3476-1): point in time and failing soft."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from stonks.store.lake import DuckDBLake
from stonks.strategies.examples._swing_evidence import event_evidence
from stonks.strategies.examples._swing_types import Plan
from tests.unit._swing_lake import (
    AS_OF,
    DATES,
    N,
    frame,
    insert_reports,
    lake_factory,
    report,
    view,
)

REPORT_DAY = date(2025, 6, 24)
POS = [d.date() for d in DATES].index(REPORT_DAY)
SECTORS = {"AAA.US": "XLK.US", "PEER.US": "XLK.US", "OTHER.US": "XLF.US"}


@pytest.fixture
def make_lake(tmp_path):
    yield from lake_factory(tmp_path)


def _plan(family: str = "rebound") -> Plan:
    from tests.unit.test_swing_report import _plan as plan

    return plan(family=family)


def _bars(ticker: str, opened: float, closed: float) -> pd.DataFrame:
    """Flat at 100, then the report day opens at ``opened`` and closes at
    ``closed``, where it stays."""
    closes = np.full(N, 100.0)
    closes[POS:] = closed
    out = frame(ticker, closes)
    out.loc[POS, "open"] = opened
    return out


def _found(lake, day=AS_OF, family="rebound", **params):
    got = event_evidence(lake, {"AAA.US": _plan(family)}, day, SECTORS, params)
    return got.get("AAA.US")


def _seed(lake, *bars):
    lake.upsert_prices(pd.concat(bars, ignore_index=True))
    return lake


@pytest.mark.parametrize(
    ("closed", "state", "kept"), [(108.0, "held", 0.8), (102.0, "sold_off", 0.2)]
)
def test_gap_held_and_sold_off_are_told_apart(make_lake, closed, state, kept):
    lake = _seed(make_lake(), _bars("AAA.US", 110.0, closed))
    insert_reports(lake, [report("AAA.US", REPORT_DAY, "before", actual=1.5)])
    gap = _found(lake)["gap"]
    assert (gap["session"], gap["state"]) == ("2025-06-24", state)
    assert gap["gap_pct"] == pytest.approx(0.10)
    assert gap["kept_share"] == pytest.approx(kept)
    assert gap["first_intraday_trigger"] == "unknown"
    # P12: the day before the report there is no gap to see
    assert _found(view(lake, date(2025, 6, 23)), date(2025, 6, 23))["gap"] == "unavailable"


def _article(at: datetime, sentiment: float) -> pd.DataFrame:
    return pd.DataFrame(
        {"ticker": ["AAA.US"], "published_at": [at], "title": ["t"], "sentiment": [sentiment]},
        columns=list(DuckDBLake._NEWS_COLS),
    )


def test_a_drop_without_a_document_has_an_unknown_cause(make_lake):
    closes = np.full(N, 100.0)
    closes[-10:] = 80.0
    closes[-11] = 120.0
    lake = _seed(make_lake(), frame("AAA.US", closes))
    assert _found(lake)["drop_cause"] == {"cause": "unknown", "checked": []}
    lake.upsert_news(_article(datetime(2025, 6, 25, 15), 0.2))
    assert _found(lake)["drop_cause"] == {"cause": "unknown", "checked": ["news"]}
    lake.upsert_news(_article(datetime(2025, 7, 1, 15), -0.9))  # after the decision
    assert _found(lake)["drop_cause"]["cause"] == "unknown"
    lake.upsert_news(_article(datetime(2025, 6, 26, 15), -0.9))
    assert _found(lake)["drop_cause"] == {
        "cause": "documented_adverse_news",
        "source": "news",
        "day": "2025-06-26",
    }
    assert "drop_cause" not in _found(lake, family="breakout")


def test_an_earnings_miss_documents_the_drop(make_lake):
    closes = np.full(N, 100.0)
    closes[POS:] = 80.0
    lake = _seed(make_lake(), frame("AAA.US", closes))
    insert_reports(lake, [report("AAA.US", REPORT_DAY, "before", actual=0.5, estimate=1.0)])
    # the high of the window is its first flat session, before the report
    assert _found(lake)["drop_cause"]["source"] == "earnings"


def test_peers_of_the_same_sector_only(make_lake):
    lake = _seed(
        make_lake(),
        _bars("AAA.US", 100.0, 100.0),
        _bars("PEER.US", 110.0, 112.0),
        _bars("OTHER.US", 90.0, 90.0),
    )
    insert_reports(
        lake,
        [
            report("PEER.US", REPORT_DAY, "before", actual=1.5),
            report("OTHER.US", REPORT_DAY, "before", actual=0.5),
        ],
    )
    peers = _found(lake)["peers"]
    assert (peers["sector_etf"], peers["reported"]) == ("XLK.US", 1)
    assert peers["latest"][0]["ticker"] == "PEER.US"
    assert peers["latest"][0]["change"] == pytest.approx(0.12)


def _options(lake, days: int) -> None:
    for side in ("call", "put"):
        lake.con.execute(
            'INSERT INTO option_contracts (contract_id, underlying, expiry, strike, "right")'
            " VALUES (?, 'AAA.US', DATE '2025-12-19', 100, ?)",
            [side, side],
        )
    for i in range(days):
        day = AS_OF - timedelta(days=i)
        for side, volume in (("call", 100.0), ("put", 200.0 if i == 0 else 50.0)):
            lake.con.execute(
                "INSERT INTO option_quotes (contract_id, as_of, source, underlying, volume)"
                " VALUES (?, ?, 't', 'AAA.US', ?)",
                [side, day, volume],
            )


def test_put_call_ratio_against_its_own_median(make_lake):
    lake = _seed(make_lake(), _bars("AAA.US", 100.0, 100.0))
    _options(lake, 12)
    got = _found(lake)["put_call"]
    assert got["volume_ratio"] == pytest.approx(0.5 if got["day"] < "2025-06-30" else 2.0)
    assert got["own_median"] == pytest.approx(0.5)
    early = _found(lake, date(2025, 6, 20))["put_call"]
    assert early["day"] <= "2025-06-20"
    assert early["own_median"] is None  # too few days for a baseline


def test_fund_weight_changes_are_known_by_the_decision(make_lake):
    lake = _seed(make_lake(), _bars("AAA.US", 100.0, 100.0))

    def holdings(day: date, weight: float, known: datetime) -> None:
        lake.upsert_fund_holdings(
            pd.DataFrame(
                {"fund": "F.US", "holding": ["AAA.US", "B.US"], "as_of": day, "source": "t"}
            ).assign(weight=[weight, 0.1]),
            known_at=known,
        )

    holdings(date(2025, 5, 30), 0.02, datetime(2025, 6, 2))
    assert _found(lake)["funds"] == "unavailable"  # one list shows no change
    holdings(date(2025, 6, 20), 0.03, datetime(2025, 6, 24))
    holdings(date(2025, 6, 30), 0.09, datetime(2025, 7, 5))  # known after the decision
    funds = _found(lake)["funds"]
    assert (funds["basis"], funds["up"], funds["down"]) == ("weight", 1, 0)
    assert funds["largest"][0]["change"] == pytest.approx(0.01)
    assert (funds["largest"][0]["from"], funds["largest"][0]["to"]) == ("2025-05-30", "2025-06-20")


def test_missing_data_reads_unavailable_and_the_switch_turns_it_off(make_lake):
    lake = _seed(make_lake(), _bars("AAA.US", 100.0, 100.0))
    for table in ("news", "option_quotes", "fund_holdings_versions"):
        lake.con.execute(f"DROP TABLE {table}")
    found = _found(lake)
    assert found["drop_cause"] == {"cause": "unknown", "checked": []}
    assert {found[k] for k in ("gap", "peers", "put_call", "funds")} == {"unavailable"}
    assert _found(lake, event_evidence=False) is None
