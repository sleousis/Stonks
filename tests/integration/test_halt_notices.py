"""What people are told about a halt: who hears it ended and why
(REQ-NOTIF-TRADE-9, REQ-PORT-HALT-28), and that a trip names its scope, kind
and reason without an amount of money (REQ-PORT-UX-15)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.production.halt_notices import notify_cleared
from stonks.production.halts import (
    Halt,
    clear_halt,
    notify_trip,
    sync_operational_halt,
    trip_halt,
)
from stonks.production.health import HealthCheck, HealthReport
from stonks.store.state import SqliteState

OWNER = "usr_owner"


@pytest.fixture
def trader(state) -> dict[str, str]:
    """A second person with a paper portfolio and a live one."""
    users = UserRepository(state)
    user = users.create(display_name="Tess", role=Role.TRADER, actor="t")
    scope = Scope.for_user(user)
    books = PortfolioRepository(state)
    paper = books.create(scope, name="Tess paper").id
    live = books.create(scope, name="Tess live").id
    return {"id": user.id, "paper": paper, "live": live}


@pytest.fixture(autouse=True)
def _live_books(monkeypatch, state):
    def live(db: SqliteState, portfolio_id: str) -> bool:
        rows = db.sql("SELECT name FROM portfolios WHERE id = ?", [portfolio_id])
        return bool(rows) and "live" in str(rows[0]["name"])

    monkeypatch.setattr("stonks.notify.router.portfolio_is_real_money", live)


def _sent(state) -> list[dict]:
    rows = state.sql(
        "SELECT user_id, category, urgency, level, title, body, deep_link, dedupe_key"
        " FROM notification_outbox ORDER BY id"
    )
    return [dict(r) for r in rows]


def _cleared(state, kind="drawdown", *, actor="user:usr_owner", reason="reviewed", **kw) -> Halt:
    halt, _ = trip_halt(state, kind, reason="why", actor="system", **kw)
    return clear_halt(state, halt.id, actor=actor, reason=reason)


# ---- a person ends a halt (REQ-NOTIF-TRADE-9) --------------------------------------------


@pytest.mark.parametrize(
    ("book", "stamp", "urgency"),
    # real money can trade again: the router sends that one as urgent
    [("paper", "PAPER", "normal"), ("live", "LIVE", "high")],
)
def test_the_owner_hears_who_cleared_it_why_and_paper_or_live(state, trader, book, stamp, urgency):
    UserRepository(state)
    state.execute("UPDATE users SET display_name = 'Olive' WHERE id = ?", [OWNER])
    halt = _cleared(state, portfolio_id=trader[book], reason="checked the trades")
    notify_cleared(state, halt)
    [row] = _sent(state)
    assert row["user_id"] == trader["id"]
    assert (row["category"], row["level"], row["urgency"]) == ("risk", "info", urgency)
    assert row["title"] == f"{stamp} · Halt cleared: drawdown"
    assert row["body"] == (
        f"New buys can go out again for Tess {book}. Ended by Olive. Checked the trades."
    )
    assert row["deep_link"] == f"/ops/halts?halt={halt.id}"


def test_a_resume_of_your_own_stop_says_you(state, trader):
    halt = _cleared(
        state,
        "kill",
        scope="user",
        user_id=trader["id"],
        halt="all",
        actor=f"user:{trader['id']}",
        reason="Resumed by me",
    )
    notify_cleared(state, halt)
    [row] = _sent(state)
    # a stop over a live portfolio too is about real money
    assert row["title"] == "LIVE · Trading resumed"
    assert row["body"] == (
        "New orders can go out again for all your portfolios. Ended by you. Resumed by me."
    )


def test_a_global_resume_tells_the_admins_the_trip_told(state, trader):
    halt, _ = trip_halt(state, "kill", reason="k", actor="a", scope="global", halt="all")
    notify_trip(state, halt)
    told = {r["user_id"] for r in _sent(state)}
    notify_cleared(state, clear_halt(state, halt.id, actor="service:cli", reason="calm"))
    rows = _sent(state)[len(told) :]
    assert {r["user_id"] for r in rows} == told == {OWNER}
    assert "the operator on the command line" in rows[0]["body"]


def test_it_sends_once_per_halt(state, trader):
    halt = _cleared(state, portfolio_id=trader["paper"])
    notify_cleared(state, halt)
    notify_cleared(state, halt)
    assert len(_sent(state)) == 1


def test_it_never_says_resumed_while_another_halt_holds(state, trader):
    trip_halt(state, "kill", reason="k", actor="a", scope="global", halt="all")
    halt = _cleared(state, "kill", portfolio_id=trader["paper"], halt="all")
    notify_cleared(state, halt)
    [row] = _sent(state)
    assert "resumed" not in row["title"].lower()
    assert row["body"].startswith("Another halt still blocks new orders for Tess paper.")


def test_the_admins_hear_a_runaway_ended_without_whose_it_is(state, trader):
    halt = _cleared(state, "runaway", portfolio_id=trader["paper"], reason="my bug")
    notify_cleared(state, halt)
    rows = {r["user_id"]: r for r in _sent(state)}
    assert set(rows) == {OWNER, trader["id"]}
    assert "Tess" not in rows[OWNER]["body"] and "my bug" not in rows[OWNER]["body"]


def test_a_failed_send_never_raises(state, trader):
    def boom(_event):
        raise RuntimeError("down")

    notify_cleared(state, _cleared(state, portfolio_id=trader["paper"]), publish=boom)


# ---- the operational halt closes by itself (REQ-PORT-HALT-28) ------------------------------


def _report(*failing: str) -> HealthReport:
    checks = [HealthCheck(name, False, "x") for name in failing] or [
        HealthCheck("freshness:UP.US", True, "ok")
    ]
    return HealthReport(checks=checks, checked_at=datetime.now(UTC))


def test_each_owner_hears_once_that_buying_resumed_and_why(state, trader):
    sync_operational_halt(state, _report("freshness:UP.US"))
    assert _sent(state) == []
    sync_operational_halt(state, _report())
    sync_operational_halt(state, _report())
    rows = {r["user_id"]: r for r in _sent(state)}
    assert len(_sent(state)) == 2 and set(rows) == {OWNER, trader["id"]}
    assert rows[trader["id"]]["title"] == "LIVE · Buying resumed"
    assert rows[OWNER]["title"] == "PAPER · Buying resumed"
    assert rows[trader["id"]]["body"] == (
        "Stonks had paused new buys because prices were out of date. The checks pass again."
        " New buys can go out again."
    )


def test_an_owner_whose_trading_is_still_stopped_is_not_told_buying_resumed(state, trader):
    trip_halt(state, "kill", reason="k", actor="a", scope="user", user_id=trader["id"], halt="all")
    sync_operational_halt(state, _report("stuck_ticks"))
    sync_operational_halt(state, _report())
    rows = {r["user_id"]: r for r in _sent(state)}
    assert "resumed" not in rows[trader["id"]]["title"].lower()
    assert "Another halt still holds your orders." in rows[trader["id"]]["body"]
    assert rows[OWNER]["title"] == "PAPER · Buying resumed"


# ---- a trip on a lock screen (REQ-PORT-UX-15) ----------------------------------------------


@pytest.mark.parametrize(
    ("kind", "reason", "keeps", "hides"),
    [
        (
            "month_loss",
            "month loss 6.10% from 10234.56 reached the 6.00% limit",
            "6.10%",
            "10234.56",
        ),
        ("day_loss", "day loss 3.20% from 9800.10 reached the 3.00% limit", "3.20%", "9800.10"),
        (
            "intraday_loss",
            "intraday loss 2.00% within 5 min (from 10,400.00 to 10,192.00, hard limit)",
            "2.00%",
            "10,4",
        ),
        ("kill", "I lost $1,250 today", "I lost", "1,250"),
    ],
)
def test_a_trip_names_scope_kind_and_reason_and_no_amount(
    state, trader, kind, reason, keeps, hides
):
    """Every channel (push, Telegram, email, webhook) sends the outbox row."""
    halt, _ = trip_halt(state, kind, reason=reason, actor="s", portfolio_id=trader["live"])
    notify_trip(state, halt)
    [row] = _sent(state)
    text = f"{row['title']} {row['body']}"
    assert "LIVE · Trading stopped" in row["title"]
    if kind != "kill":
        assert kind.replace("_", " ") in row["title"]
    assert "Tess live" in row["body"] and keeps in text
    assert hides not in text
    # its runbook section, whose first button opens this halt (REQ-EXEC-OPS-6)
    assert row["deep_link"] == f"/help/runbooks?halt={halt.id}#stop-trading"
