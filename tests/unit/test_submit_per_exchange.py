"""Each live ticket uses its own exchange's submit window (REQ-LEAD-START-5)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.core.types import Order
from stonks.production.live.settings import SubmitSettings
from stonks.production.tickets import (
    due_tickets,
    expire_due,
    submit_calendar,
    submit_window,
    write_tickets,
)
from stonks.scheduling.config import SchedulerConfig
from stonks.scheduling.jobs import build_job_specs
from stonks.scheduling.triggers import SessionTrigger

#: Monday. The next session is Tuesday 2027-01-12 on both exchanges:
#: Xetra opens at 08:00 UTC, New York at 14:30 UTC (winter time).
DECIDED = date(2027, 1, 11)
SETTINGS = SubmitSettings()


def _utc(hour: int, minute: int) -> datetime:
    return datetime(2027, 1, 12, hour, minute, tzinfo=UTC)


def test_each_ticker_takes_its_own_exchange_calendar():
    assert submit_calendar(SETTINGS, "SAP.XETRA") == "XETR"
    assert submit_calendar(SETTINGS, "VUSA.LSE") == "XLON"
    assert submit_calendar(SETTINGS, "AAPL.US") == "XNYS"
    # no calendar of its own, or a market that never closes: the default
    assert submit_calendar(SETTINGS, "ODD.NOWHERE") == "XNYS"
    assert submit_calendar(SETTINGS, "BTC-USD.CC") == "XNYS"
    assert submit_calendar(SETTINGS, None) == "XNYS"
    off = SubmitSettings(per_exchange=False)
    assert submit_calendar(off, "SAP.XETRA") == "XNYS"


def test_a_xetra_and_a_new_york_window_on_one_day():
    xetra = submit_window(DECIDED, SETTINGS, "SAP.XETRA")
    new_york = submit_window(DECIDED, SETTINGS, "AAPL.US")
    assert (xetra.submit_after, xetra.expires_at) == (_utc(7, 40), _utc(7, 58))
    assert (new_york.submit_after, new_york.expires_at) == (_utc(14, 10), _utc(14, 28))


@pytest.fixture
def tickets(state):
    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
        " VALUES ('pf_mix', 'usr_owner', 'Mixed', 'broker', '2026-01-01')"
    )
    orders = [
        Order(client_id="c_sap", ticker="SAP.XETRA", side="buy", quantity=3),
        Order(client_id="c_aapl", ticker="AAPL.US", side="buy", quantity=2),
    ]
    written = write_tickets(
        state,
        orders,
        portfolio_id="pf_mix",
        tick_id=None,
        as_of=DECIDED,
        window=lambda o: submit_window(DECIDED, SETTINGS, o.ticker),
        hold=lambda _o: None,
        now=datetime(2027, 1, 11, 22, 0, tzinfo=UTC),
    )
    return {t.ticker: t for t in written}


def test_each_ticket_goes_out_before_its_own_open_and_never_after_its_deadline(state, tickets):
    # before the Xetra open only the Xetra ticket is due
    assert [t.ticker for t in due_tickets(state, _utc(7, 45))] == ["SAP.XETRA"]
    # unsent, it expires at its own deadline, long before New York opens
    assert expire_due(state, _utc(7, 58)) == [tickets["SAP.XETRA"].id]
    # before the New York open only the New York ticket is due
    assert [t.ticker for t in due_tickets(state, _utc(14, 15))] == ["AAPL.US"]
    assert due_tickets(state, _utc(14, 28)) == []


def test_a_submit_run_fires_before_the_european_open():
    specs = {s.name: s for s in build_job_specs(SchedulerConfig(), env={})}
    for name, minutes in (("live_submit_europe", -20), ("live_submit_europe_last_check", -5)):
        job = specs[name]
        assert job.action == "live_submit" and job.catch_up == "none"
        assert job.trigger == SessionTrigger("XETR", "open", timedelta(minutes=minutes))
