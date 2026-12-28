"""An options backtest is evidence only with enough real quote days
(REQ-ADV-OPTDATA-12)."""

from __future__ import annotations

from datetime import date, timedelta

from stonks.options.data.evidence import check_evidence, real_quote_days
from stonks.options.ingest import ingest_option_quotes
from stonks.options.synthetic import SyntheticChainSpec, SyntheticOptionSource

DAYS = [date(2026, 1, 5) + timedelta(days=i) for i in range(10)]


class _Real(SyntheticOptionSource):
    source_id = "eodhd"


def _seed(lake) -> None:
    spec = SyntheticChainSpec(horizon_days=40, strikes_each_side=1)
    real = _Real({"A.US": dict.fromkeys(DAYS[:4], 100.0)}, spec)
    fake = SyntheticOptionSource({"A.US": dict.fromkeys(DAYS, 100.0)}, spec)
    ingest_option_quotes(real, lake, ["A.US"], iv_history=False)
    ingest_option_quotes(fake, lake, ["A.US"], iv_history=False)


def test_generated_days_do_not_count(lake):
    _seed(lake)
    assert real_quote_days(lake, ["A.US", "B.US"], DAYS[0], DAYS[-1]) == {"A.US": 4, "B.US": 0}
    assert real_quote_days(lake, ["A.US"], DAYS[2], DAYS[-1]) == {"A.US": 2}


def test_too_few_real_days_is_not_evidence(lake):
    _seed(lake)
    check = check_evidence(lake, ["A.US"], DAYS[0], DAYS[-1], minimum=5)
    assert not check.evidence and check.real_days == 4
    assert check.note == (
        "Not evidence yet: A.US has only 4 days of real option quotes in this window, "
        "and a result needs 5."
    )
    ok = check_evidence(lake, ["A.US"], DAYS[0], DAYS[-1], minimum=4)
    assert ok.evidence and ok.note is None


def test_the_underlying_with_fewest_days_decides(lake):
    _seed(lake)
    check = check_evidence(lake, ["A.US", "B.US"], DAYS[0], DAYS[-1], minimum=1)
    assert check.real_days == 0 and not check.evidence
    assert check.note is not None and check.note.startswith("Not evidence yet: B.US has only 0")
