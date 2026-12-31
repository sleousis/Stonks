"""No decision reaches a broker as two orders (REQ-LEAD-BRK-3).

At least 1,000 generated runs per adapter mix sends with timeouts, lost
replies, crashes (a fresh adapter that remembers nothing) and broker
restarts at any point. Each run then counts the orders the fake broker
holds: never more than one per client id, and never more in all than there
were decisions, so an adapter that retried under a new id fails too
(:func:`test_the_count_sees_a_retry_under_a_new_id`). These are fakes: 0 in 1,000 only
shows a rate below about 0.3% with 95% confidence. The live count is
REQ-LEAD-BRK-13.
"""

from __future__ import annotations

import contextlib
from dataclasses import replace

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from tests.fakes.broker_harnesses import Harness, harnesses

RUNS = 1_000
CIDS = ("2026-09-28:s1:AAPL.US:buy", "2026-09-28:s2:AAPL.US:buy", "2026-09-28:s3:AAPL.US:buy")

events = st.lists(
    st.one_of(
        st.tuples(st.just("send"), st.sampled_from(CIDS)),
        st.tuples(st.sampled_from(["lose_reply", "time_out", "crash"]), st.none()),
    ),
    min_size=1,
    max_size=12,
)

FAULTY = sorted(name for name in harnesses() if name != "simulated")


def play(h: Harness, script: list[tuple[str, str | None]]) -> None:
    for kind, cid in script:
        if kind == "send":
            assert cid is not None
            with contextlib.suppress(Exception):
                h.broker.place_order(h.order(cid))
        elif kind == "lose_reply":
            h.lose_next_reply()
        elif kind == "time_out":
            h.time_out_next()
        else:
            h.restart()
    for cid in CIDS:
        assert h.sent(cid) <= 1, f"{h.name} sent {cid} {h.sent(cid)} times"
    decided = {cid for kind, cid in script if kind == "send"}
    assert h.held() <= len(decided), f"{h.name} holds {h.held()} orders for {len(decided)}"


@pytest.mark.parametrize("adapter", FAULTY)
def test_no_decision_is_sent_twice_under_faults(adapter):
    @settings(
        max_examples=RUNS,
        derandomize=True,
        deadline=None,
        database=None,
        suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
    )
    @given(events)
    def run(script):
        play(harnesses()[adapter](), script)

    run()


@pytest.mark.parametrize("adapter", FAULTY)
def test_the_count_sees_a_retry_under_a_new_id(adapter):
    """The check above can fail: an adapter that sends one decision again
    under another id is caught, also at a broker that drops repeated ids."""
    h = harnesses()[adapter]()
    place = h.broker.place_order

    def again_under_a_new_id(order):
        place(order)
        return place(replace(order, client_id=f"{order.client_id}:again"))

    h.broker.place_order = again_under_a_new_id  # type: ignore[method-assign]
    with pytest.raises(AssertionError, match="holds 2 orders for 1"):
        play(h, [("send", CIDS[0])])


def test_the_simulated_broker_never_fills_one_decision_twice():
    """The simulated broker has no network to fault: a repeat of a client
    id returns the first fill and adds nothing."""
    h = harnesses()["simulated"]()
    for _ in range(3):
        for cid in CIDS:
            h.broker.place_order(h.order(cid))
    assert all(h.sent(cid) == 1 for cid in CIDS)
