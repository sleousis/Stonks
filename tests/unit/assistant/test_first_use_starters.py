"""First-use starters (CHAT-STATE-2): a person with no portfolios,
holdings, watchlists or alerts, or a viewer, gets starters that need no
account data of their own, so the first question never lands on an empty
read."""

from __future__ import annotations

from stonks.app.assistant_starters import GENERIC, NUDGE, build_starters
from stonks.store.state import SqliteState

#: Starter ids that read the person's own account data.
ACCOUNT_IDS = {"halt", "alert", "portfolio", "coverage", "strategies", "halts"}


def test_a_new_trader_gets_four_starters_that_need_no_account_data(state: SqliteState) -> None:
    found = build_starters(state, "u_new", can_approve=True)
    assert len(found) == 4
    assert not {s.id for s in found} & ACCOUNT_IDS
    texts = " ".join(s.text for s in found).lower()
    # explain a metric, look up an instrument, how the lab works, approvals
    assert "sharpe" in texts
    assert "look up" in texts
    assert "tested before it trades" in texts
    assert "approval" in texts


def test_a_new_viewer_gets_no_approvals_and_still_four_reads(state: SqliteState) -> None:
    found = build_starters(state, "u_viewer", can_approve=False)
    assert len(found) == 4
    assert not {s.id for s in found} & ACCOUNT_IDS
    assert not any("approv" in s.text.lower() for s in found)


def test_the_generic_starters_never_read_account_data_or_nudge() -> None:
    for sid, text, _kind in GENERIC:
        assert sid not in ACCOUNT_IDS
        assert "my " not in text.lower()
        assert not NUDGE.search(text)


def test_a_person_with_a_portfolio_still_gets_three_or_four(state: SqliteState) -> None:
    state.execute(
        "INSERT INTO users (id, display_name, role, created_at)"
        " VALUES ('u_pf', 'P', 'trader', '2026-12-01T00:00:00+00:00')"
    )
    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
        " VALUES ('pf_1', 'u_pf', 'Growth', 'simulated', '2026-12-01T00:00:00+00:00')"
    )
    found = build_starters(state, "u_pf", can_approve=True)
    assert 3 <= len(found) <= 4
    assert found[0].text == "How is Growth doing this month?"
