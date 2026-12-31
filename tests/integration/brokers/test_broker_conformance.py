"""The broker conformance suite (REQ-LEAD-BRK-1, -2 and -5).

Every adapter that can place orders goes through the same cases, against
its fake, through the ledger code production uses: the order is recorded
``pending`` before the send, a refusal becomes ``rejected``, a send with no
clear answer becomes ``unknown``, cancels go through the kill switch's
``cancel_working_orders`` and reconciliation books what the broker says.
Each case must end in the same ledger state at every broker that supports
it. A registered adapter with no harness fails the suite.
"""

from __future__ import annotations

import contextlib

import pytest

from stonks.execution.brokers.base import OrderRejectedError
from stonks.execution.brokers.conformance import (
    CASES,
    RECORD_PATH,
    load_record,
    registered_adapters,
    source_hash,
)
from stonks.execution.cancel import cancel_working_orders
from stonks.execution.order_state import mark_unknown, write_state
from stonks.execution.reconcile import reconcile_orders
from stonks.production.tick import _record_order
from tests.fakes.broker_harnesses import Harness, harnesses

PF = "pf_default"

#: (ledger state, booked quantity) each case ends in. ``None``: the
#: quantity the broker filled.
EXPECTED: dict[str, tuple[str, float | None]] = {
    "full_fill": ("filled", None),
    "partial_fill": ("partially_filled", None),
    "rejection": ("rejected", 0.0),
    "cancel": ("cancelled", 0.0),
    "cancel_races_fill": ("filled", None),
    "login_error": ("rejected", 0.0),
    "rate_limit": ("filled", None),
    "restart_with_open_orders": ("filled", None),
}


def send(state, h: Harness, cid: str) -> str:
    """The send as production makes it (``production.submit._send``)."""
    order = h.order(cid)
    with state.transaction():
        _record_order(state, order, status="pending", portfolio_id=PF)
    try:
        h.broker.place_order(order)
    except OrderRejectedError as exc:
        write_state(state, cid, "rejected", reason=str(exc)[:500])
        return "rejected"
    except Exception as exc:
        mark_unknown(state, cid, f"submit outcome unknown: {exc}"[:500])
        return "unknown"
    write_state(state, cid, "submitted")
    return "sent"


def sync(state, h: Harness) -> None:
    reconcile_orders(h.broker, state, now=h.now, portfolio_id=PF)


def ledger(state, cid: str) -> tuple[str, float, float | None]:
    row = state.sql("SELECT state FROM orders WHERE client_id = ?", [cid])[0]
    fills = state.sql(
        "SELECT COALESCE(SUM(quantity), 0) AS q, SUM(quantity * price) AS n FROM fills"
        " WHERE order_client_id = ?",
        [cid],
    )[0]
    qty = float(fills["q"])
    return row["state"], qty, (float(fills["n"]) / qty if qty else None)


def run_case(state, h: Harness, case: str) -> tuple[float, float | None]:
    """Play one case. Returns the quantity and price the broker filled."""
    cid = f"2026-09-28:conformance:{case}"
    filled: tuple[float, float | None] = (0.0, None)
    h.before_place(case)
    if case == "full_fill":
        assert send(state, h, cid) == "sent"
        filled = h.fill(cid)
    elif case == "partial_fill":
        assert send(state, h, cid) == "sent"
        filled = h.partial_fill(cid)
    elif case == "rejection":
        h.reject_next()
        assert send(state, h, cid) in ("sent", "rejected", "unknown")
    elif case == "cancel":
        assert send(state, h, cid) == "sent"
        sync(state, h)
        summary = cancel_working_orders(h.broker, state, portfolio_id=PF, now=h.now)
        assert summary.cancelled == (cid,)
    elif case == "cancel_races_fill":
        assert send(state, h, cid) == "sent"
        filled = h.fill(cid)  # the fill reaches the broker before the cancel
        summary = cancel_working_orders(h.broker, state, portfolio_id=PF, now=h.now)
        assert cid not in summary.cancelled
    elif case == "login_error":
        h.break_login()
        assert send(state, h, cid) in ("unknown", "rejected")
        h.heal_login()
        h.restart()
        assert h.sent(cid) == 0
    elif case == "rate_limit":
        h.rate_limit_next()
        if case in h.differs:
            # the broker took no order, and the adapter sent none again
            assert send(state, h, cid) in ("rejected", "unknown")
            assert h.held() == 0
        else:
            assert send(state, h, cid) == "sent"
            filled = h.fill(cid)
    elif case == "restart_with_open_orders":
        assert send(state, h, cid) == "sent"
        sync(state, h)
        h.restart()
        # a rerun after the crash sends the same decision again: nothing new goes out
        with contextlib.suppress(Exception):
            h.broker.place_order(h.order(cid))
        filled = h.fill(cid)
    else:  # pragma: no cover - a case without a script
        raise AssertionError(f"no script for {case}")
    sync(state, h)
    assert h.sent(cid) <= 1, f"{h.name} sent {case} twice"
    return filled


ADAPTERS = sorted(harnesses())


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("adapter", ADAPTERS)
def test_every_case_ends_in_the_same_ledger_state(state, adapter, case):
    h = harnesses()[adapter]()
    if case in h.unsupported:
        pytest.skip(f"{adapter}: {h.unsupported[case]}")
    cid = f"2026-09-28:conformance:{case}"
    quantity, price = run_case(state, h, case)
    want_state, want_qty = EXPECTED[case]
    if case in h.differs:
        want_state = h.differs[case][0]
    got_state, got_qty, got_price = ledger(state, cid)
    assert got_state == want_state, f"{adapter} {case}"
    assert got_qty == pytest.approx(quantity if want_qty is None else want_qty)
    if got_qty:
        assert got_price == pytest.approx(price)


def test_every_registered_adapter_is_in_the_suite():
    """REQ-LEAD-BRK-1: an adapter that can place orders and has no harness
    fails here, so a new route cannot skip the suite."""
    missing = [a for a in registered_adapters() if a not in harnesses()]
    assert not missing, f"adapters with no conformance harness: {missing}"


def test_every_unsupported_case_says_why():
    for adapter, make in harnesses().items():
        h = make()
        for case, why in {**h.unsupported, **{c: d[1] for c, d in h.differs.items()}}.items():
            assert case in CASES, f"{adapter}: unknown case {case}"
            assert len(why) > 20, f"{adapter} {case}: say why in a sentence"
        # most of the suite must apply: a harness that skips everything proves nothing
        assert "full_fill" not in h.unsupported


def test_the_record_matches_the_installed_adapters():
    """REQ-LEAD-BRK-5: the record of passed adapters names this code. After
    an adapter changes, run ``uv run python -m tools.broker_conformance``,
    which runs this suite and rewrites the record only when it passes."""
    record = load_record()
    assert tuple(record.cases) == CASES, f"{RECORD_PATH.name} lists other cases"
    stale = [
        name
        for name in harnesses()
        if name not in record.adapters or record.adapters[name].source_hash != source_hash(name)
    ]
    assert not stale, (
        f"{stale} changed since the suite last passed: run `uv run python -m "
        "tools.broker_conformance` to run it and update the record"
    )
