"""Order drafts (roadmap 20.4 safety): the server checks and prices every
draft, the envelope caps it, a retry key never makes two, and Stop
trading holds pending ones until it is resumed (REQ-UX-SAFE-4)."""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta

import pytest

from stonks.production.halts import clear_halt, trip_halt
from stonks.production.order_drafts import (
    DraftNotFound,
    DraftRefused,
    DraftRequest,
    Envelope,
    claim_draft,
    create_draft,
    get_draft,
    holding_halts,
    list_drafts,
    release_held_drafts,
)
from tests.unit import test_manual_orders as _shared

NOW = _shared.NOW
# The tmp lake, state, trader and portfolio fixtures of the manual order tests.
lake = _shared.lake
state = _shared.state
owner = _shared.owner
portfolio_id = _shared.portfolio_id


def _req(owner: str, pid: str, **kw) -> DraftRequest:
    base = {
        "owner_id": owner,
        "portfolio_id": pid,
        "source": "assistant",
        "retry_key": "k1",
        "ticker": "UP.US",
        "side": "buy",
        "quantity": 10.0,
        "reason": "the model's idea",
    }
    return DraftRequest(**(base | kw))


def test_the_server_prices_the_draft(state, lake, owner, portfolio_id):
    draft, created = create_draft(state, lake, _req(owner, portfolio_id), Envelope(), now=NOW)
    assert created and draft.status == "pending"
    assert draft.reference_price == 100.0 and draft.notional == 1000.0
    assert draft.expires_at == (NOW + timedelta(hours=24)).isoformat(timespec="seconds")


def test_the_same_retry_key_returns_the_same_draft(state, lake, owner, portfolio_id):
    first, _ = create_draft(state, lake, _req(owner, portfolio_id), Envelope(), now=NOW)
    again, created = create_draft(
        state, lake, _req(owner, portfolio_id, ticker=" up.us", reason="again"), Envelope(), now=NOW
    )
    assert not created and again.id == first.id and again.quantity == 10.0


@pytest.mark.parametrize(
    "other",
    [
        {"ticker": "FLAT.US"},
        {"side": "sell"},
        {"quantity": 99.0},
        {"portfolio_id": "pf_other"},
        {"order_type": "limit", "limit_price": 98.0},
    ],
)
def test_a_used_retry_key_never_stands_for_another_order(state, lake, owner, portfolio_id, other):
    create_draft(state, lake, _req(owner, portfolio_id), Envelope(), now=NOW)
    with pytest.raises(DraftRefused, match="different order"):
        create_draft(state, lake, _req(owner, portfolio_id, **other), Envelope(), now=NOW)
    assert state.sql("SELECT COUNT(*) AS n FROM order_drafts")[0]["n"] == 1


@pytest.mark.parametrize(
    ("kw", "envelope", "match"),
    [
        ({"ticker": "NOPE.US"}, Envelope(), "no recent close"),
        ({}, Envelope(allowed_tickers=frozenset({"FLAT.US"})), "allowed list"),
        ({}, Envelope(max_order_notional=500.0), "per-order cap"),
        ({"order_type": "limit", "limit_price": 120.0}, Envelope(), "outside the 5% band"),
        ({"order_type": "limit"}, Envelope(), "positive limit"),
        ({"limit_price": 100.0}, Envelope(), "market order takes no limit"),
        ({"reason": "x"}, Envelope(), "say why"),
    ],
)
def test_checks_refuse_and_create_nothing(state, lake, owner, portfolio_id, kw, envelope, match):
    with pytest.raises(DraftRefused, match=match):
        create_draft(state, lake, _req(owner, portfolio_id, **kw), envelope, now=NOW)
    assert state.sql("SELECT COUNT(*) AS n FROM order_drafts")[0]["n"] == 0


def test_a_limit_inside_the_band_is_fine(state, lake, owner, portfolio_id):
    draft, _ = create_draft(
        state,
        lake,
        _req(owner, portfolio_id, order_type="limit", limit_price=98.0),
        Envelope(),
        now=NOW,
    )
    assert draft.limit_price == 98.0


def test_the_daily_cap_counts_todays_drafts(state, lake, owner, portfolio_id):
    env = Envelope(max_day_notional=1500.0)
    create_draft(state, lake, _req(owner, portfolio_id), env, now=NOW)
    with pytest.raises(DraftRefused, match="daily cap"):
        create_draft(state, lake, _req(owner, portfolio_id, retry_key="k2"), env, now=NOW)
    # a rejected draft frees its share of the cap
    first = list_drafts(state, owner, now=NOW)[0]
    claim_draft(state, owner, first.id, "rejected", actor="user:x", now=NOW)
    create_draft(state, lake, _req(owner, portfolio_id, retry_key="k3"), env, now=NOW)


def test_claim_happens_once_and_expired_drafts_cannot_be_claimed(state, lake, owner, portfolio_id):
    env = Envelope(ttl=timedelta(minutes=5))
    draft, _ = create_draft(state, lake, _req(owner, portfolio_id), env, now=NOW)
    later = NOW + timedelta(minutes=10)
    with pytest.raises(DraftRefused, match="expired"):
        claim_draft(state, owner, draft.id, "placed", actor="user:x", now=later)
    other, _ = create_draft(state, lake, _req(owner, portfolio_id, retry_key="k2"), env, now=NOW)
    claim_draft(state, owner, other.id, "placed", actor="user:x", now=NOW)
    with pytest.raises(DraftRefused, match="placed"):
        claim_draft(state, owner, other.id, "rejected", actor="user:x", now=NOW)


def test_drafts_are_private(state, lake, owner, portfolio_id):
    draft, _ = create_draft(state, lake, _req(owner, portfolio_id), Envelope(), now=NOW)
    with pytest.raises(DraftNotFound):
        get_draft(state, "usr_someone_else", draft.id)
    assert list_drafts(state, "usr_someone_else", now=NOW) == []


def _kill(state, owner, portfolio_id, scope, when):
    return trip_halt(
        state,
        "kill",
        reason="stop",
        actor=f"user:{owner}",
        scope=scope,
        user_id=owner if scope == "user" else None,
        portfolio_id=portfolio_id if scope == "portfolio" else None,
        halt="all",
        on=when.date(),
    )[0]


@pytest.mark.parametrize("scope", ["global", "user", "portfolio"])
def test_stop_trading_holds_pending_drafts_it_covers(state, lake, owner, portfolio_id, scope):
    draft, _ = create_draft(state, lake, _req(owner, portfolio_id), Envelope(), now=NOW)
    halt = _kill(state, owner, portfolio_id, scope, NOW)
    assert holding_halts(state, [portfolio_id], now=NOW) == {portfolio_id: halt.id}
    with pytest.raises(DraftRefused, match="held by Stop trading"):
        claim_draft(state, owner, draft.id, "placed", actor="user:x", now=NOW)
    # still pending, and it does not expire while held
    later = NOW + timedelta(hours=30)
    assert [d.status for d in list_drafts(state, owner, now=later)] == ["pending"]
    # rejecting a held draft is fine
    other, _ = create_draft(
        state, lake, _req(owner, portfolio_id, retry_key="k2"), Envelope(), now=NOW
    )
    claim_draft(state, owner, other.id, "rejected", actor="user:x", now=NOW)


def test_a_kill_on_another_portfolio_holds_nothing(state, lake, owner, portfolio_id):
    create_draft(state, lake, _req(owner, portfolio_id), Envelope(), now=NOW)
    trip_halt(state, "kill", reason="x", actor="user:y", scope="portfolio", portfolio_id="pf_x")
    trip_halt(
        state,
        "drawdown",
        reason="x",
        actor="service:risk",
        scope="portfolio",
        portfolio_id=portfolio_id,
    )
    assert holding_halts(state, [portfolio_id], now=NOW) == {}


def test_resume_gives_held_drafts_back_their_time(state, lake, owner, portfolio_id):
    env = Envelope(ttl=timedelta(hours=2))
    draft, _ = create_draft(state, lake, _req(owner, portfolio_id), env, now=NOW)
    stopped = NOW + timedelta(minutes=30)
    halt = _kill(state, owner, portfolio_id, "user", stopped)
    resumed = NOW + timedelta(hours=5)
    cleared = clear_halt(state, halt.id, actor=f"user:{owner}", reason="ok")
    # halt rows are append-only: say when it stopped on the copy instead
    cleared = dataclasses.replace(cleared, tripped_at=stopped.isoformat(timespec="seconds"))
    assert release_held_drafts(state, cleared, now=resumed) == 1
    back = list_drafts(state, owner, now=resumed)[0]
    assert back.status == "pending"
    # 90 minutes were left when trading stopped: they count again from resume
    assert datetime.fromisoformat(back.expires_at) == resumed + timedelta(minutes=90)
    claim_draft(state, owner, draft.id, "placed", actor="user:x", now=resumed)


def test_a_rule_that_keeps_the_whole_order_is_a_passing_line_on_the_card():
    """CHAT-GENUI-8: a price collar sets a limit and keeps the quantity, so
    the order still goes. A rule that cuts or drops it fails the check."""
    from stonks.app.order_drafts import _adjustment_check

    collar = {
        "rule": "price_band",
        "original_quantity": 5.0,
        "adjusted_quantity": 5.0,
        "reason": "limit set to 202.0000 (reference 200.0000, close)",
    }
    clipped = collar | {"rule": "max_order_notional", "adjusted_quantity": 2.0, "reason": "cap"}
    dropped = collar | {"adjusted_quantity": 0.0, "reason": "no reference price"}
    assert _adjustment_check(collar) == {
        "name": "price_band",
        "ok": True,
        "reason": "limit set to 202.0000 (reference 200.0000, close)",
    }
    assert _adjustment_check(clipped)["ok"] is False
    assert _adjustment_check(dropped)["ok"] is False
    assert _adjustment_check({"rule": "price_band", "reason": "x"})["ok"] is False


def test_a_limit_is_compared_with_the_unadjusted_close(state, lake, owner, portfolio_id):
    """CHAT-GENUI-23: after a 2-for-1 split the adjusted history halves, but a
    draft's limit is checked against the price that really traded."""
    lake.con.execute("UPDATE bars SET adj_close = close / 2 WHERE ticker = 'UP.US'")
    draft, _ = create_draft(
        state,
        lake,
        _req(owner, portfolio_id, order_type="limit", limit_price=101.0),
        Envelope(),
        now=NOW,
    )
    assert draft.reference_price == 100.0 and draft.limit_price == 101.0
    with pytest.raises(DraftRefused, match="outside the 5% band"):
        create_draft(
            state,
            lake,
            _req(owner, portfolio_id, retry_key="k2", order_type="limit", limit_price=50.0),
            Envelope(),
            now=NOW,
        )


def test_a_risk_note_that_keeps_the_size_is_a_passing_line():
    """The price band only sets a limit on a paper book (REQ-PORT-PRE-9): the
    card shows it, but the order still passes. A cut or a drop fails."""
    from stonks.app.order_drafts import _adjustment_check

    collar = {
        "rule": "price_band",
        "original_quantity": 5.0,
        "adjusted_quantity": 5.0,
        "reason": "limit set to 202.0000 (reference 200.0000, close)",
    }
    cut = {**collar, "rule": "live_share_caps", "adjusted_quantity": 2.0, "reason": "cap"}
    drop = {**collar, "adjusted_quantity": 0.0, "reason": "price outside the band"}
    assert _adjustment_check(collar) == {
        "name": "price_band",
        "ok": True,
        "reason": collar["reason"],
    }
    assert _adjustment_check(cut)["ok"] is False
    assert _adjustment_check(drop)["ok"] is False
