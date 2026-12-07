"""Earnings, catalysts and session events of the ``investments_swing``
playbook engine (design section 4.3; R-1768-1, R-3460-1, R-3763-1,
R-4004-9, R-2045-1, R-320-1, R-4032-1, R-1636-1)."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from stonks.strategies.examples._swing_events import (
    blackout,
    catalyst_gate,
    catalysts,
    early_closes,
    event_arrays,
)
from tests.unit._swing_lake import (
    AS_OF,
    DATES,
    insert_reports,
    lake_factory,
    report,
    trend,
    view,
)


@pytest.fixture
def make_lake(tmp_path):
    yield from lake_factory(tmp_path)


STAMPS = DATES.to_numpy()


def test_reaction_session_for_before_and_after_reports(make_lake):
    lake = make_lake({})
    insert_reports(
        lake,
        [
            report("B.US", date(2025, 6, 10), "before", actual=1.0),
            report("A.US", date(2025, 6, 10), "after", actual=1.0),
        ],
    )
    to_b, on_b = event_arrays(lake, "B.US", STAMPS, AS_OF)
    to_a, on_a = event_arrays(lake, "A.US", STAMPS, AS_OF)
    i = int(np.where(pd.Timestamp("2025-06-10") == DATES)[0][0])
    assert on_b[i] and not on_b[i + 1]
    assert on_a[i + 1] and not on_a[i]  # after the close: the next session reacts
    assert to_b[i] == 0 and to_b[i - 2] == 2
    assert to_a[i] == 1 and to_a[i - 1] == 2
    assert np.isinf(to_a[-1])  # nothing after it


def test_upcoming_report_counts_weekdays_past_the_last_bar(make_lake):
    lake = make_lake({})
    insert_reports(lake, [report("A.US", date(2025, 7, 2), "after")])
    to, on = event_arrays(lake, "A.US", STAMPS, AS_OF)
    # reaction on Thursday July 3: three weekdays after Monday June 30
    assert to[-1] == 3
    assert not on.any()


def test_far_schedule_is_not_seen(make_lake):
    lake = make_lake({})
    insert_reports(lake, [report("A.US", date(2025, 9, 1), "after")])
    to, _ = event_arrays(lake, "A.US", STAMPS, AS_OF)
    assert np.isinf(to[-1])


def test_event_arrays_fail_soft(make_lake):
    to, on = event_arrays(object(), "A.US", STAMPS, AS_OF)
    assert np.isinf(to).all() and not on.any()
    to, on = event_arrays(make_lake({}), "A.US", STAMPS, AS_OF)
    assert np.isinf(to).all()


def test_blackout_wraps_the_classic_rule(make_lake):
    lake = make_lake({})
    insert_reports(lake, [report("A.US", date(2025, 7, 1))])
    assert blackout(lake, ["A.US", "B.US"], AS_OF, {}) == {"A.US"}
    assert blackout(lake, ["A.US"], AS_OF, {"earnings_blackout_days": 0}) == set()


def _closes_with_gap(up: bool) -> np.ndarray:
    c = trend(0.0005)
    i = int(np.where(pd.Timestamp("2025-06-10") == DATES)[0][0])
    c[i:] *= 1.1 if up else 0.9
    return c


def test_catalyst_status_recently_triggered_and_priced_in(make_lake):
    lake = make_lake({"UP.US": _closes_with_gap(True), "DN.US": _closes_with_gap(False)})
    insert_reports(
        lake,
        [
            report("UP.US", date(2025, 6, 10), "before", actual=1.5, estimate=1.0),
            report("DN.US", date(2025, 6, 10), "before", actual=1.5, estimate=1.0),
            report("MISS.US", date(2025, 6, 10), "before", actual=0.5, estimate=1.0),
            report("OLD.US", date(2025, 1, 10), "before", actual=1.5, estimate=1.0),
        ],
    )
    got = catalysts(lake, ["UP.US", "DN.US", "OLD.US", "NONE.US"], AS_OF, {})
    assert got == {
        "UP.US": "recently_triggered",
        "DN.US": "priced_in",
        "OLD.US": "none",
        "NONE.US": "unavailable",
    }


def test_catalyst_reads_a_report_only_after_it_came_out(make_lake):
    """P12: before the report is out its numbers are invisible."""
    lake = make_lake({"UP.US": _closes_with_gap(True)})
    insert_reports(lake, [report("UP.US", date(2025, 6, 10), "after", actual=1.5)])
    before = catalysts(lake, ["UP.US"], date(2025, 6, 9), {})
    assert before["UP.US"] == "unavailable"
    v = view(lake, AS_OF)
    assert catalysts(v, ["UP.US"], AS_OF, {})["UP.US"] in ("recently_triggered", "priced_in")


def test_index_addition_is_upcoming_within_a_week(make_lake):
    lake = make_lake({})
    lake.con.execute(
        "INSERT INTO index_constituent_changes VALUES "
        "('sp500', 'ADD.US', DATE '2025-07-03', 'add', 't'), "
        "('sp500', 'LATE.US', DATE '2025-08-01', 'add', 't')"
    )
    got = catalysts(lake, ["ADD.US", "LATE.US"], AS_OF, {})
    assert got["ADD.US"] == "upcoming"
    assert got["LATE.US"] == "unavailable"


def test_catalyst_gate_is_an_option():
    assert catalyst_gate("none", {}).state == "n/a"  # rank mode, the default
    gate = {"catalyst_mode": "gate"}
    assert catalyst_gate("recently_triggered", gate).state == "pass"
    assert catalyst_gate("none", gate).state == "fail"
    assert catalyst_gate("unavailable", gate).state == "unavailable"


def test_early_closes_on_the_new_york_calendar():
    stamps = pd.to_datetime(["2024-11-29", "2024-12-02", "2024-12-24", "2024-07-03"]).to_numpy()
    assert early_closes(stamps, "US").tolist() == [True, False, True, True]
    assert early_closes(stamps, None).tolist() == [False] * 4
    assert early_closes(stamps, "NOWHERE").tolist() == [False] * 4
