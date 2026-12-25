"""The execution quality report of one month (REQ-EXEC-TCA-3) keeps real
money apart from paper."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stonks.app.tca import TcaService
from stonks.store.state import SqliteState
from tests.integration.test_execution_quality import PF, _go_live, _order


def test_real_money_and_paper_are_never_in_one_report(settings, seeded, services):
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE portfolios SET kind = 'broker' WHERE id = ?", [PF])
        _order(state, "before", "2026-05-04T20:00:00+00:00", price=101.0)
        _go_live(state, PF, datetime(2026, 5, 10, tzinfo=UTC))
        _order(state, "after", "2026-05-12T20:00:00+00:00", price=100.1)
    tca = TcaService(services.context)
    view = tca.quality(PF, "2026-05", today=date(2026, 5, 20))
    assert (view.series, view.other_series_orders, view.complete) == ("live", 1, False)
    [group] = view.groups
    assert group.orders == 1
    assert group.is_bps == pytest.approx(10.0)
    assert tca.quality(PF, "2026-06", today=date(2026, 6, 2)).series == "live"
