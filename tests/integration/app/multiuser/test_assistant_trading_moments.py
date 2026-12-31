"""Trading moments of a suggested order (CHAT-MKT-1 to 6 and 8 to 11)
through the draft service and the chat card. The seeded prices end
2026-04-01, 2026-04-02 is a Thursday and 2026-04-03 is Good Friday, so the
NYSE is closed until Monday 2026-04-06 (open 13:30 UTC, close 20:00 UTC)."""

from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from stonks.accounts import Role
from stonks.app.errors import ConflictError
from stonks.app.manual_orders import ManualOrdersService
from stonks.app.order_drafts import (
    SOAK_REFUSAL,
    DraftConflict,
    OrderDraftCreate,
    OrderDraftService,
    order_progress,
)
from stonks.assistant import suggested
from stonks.auth.errors import PermissionDenied
from stonks.auth.principal import ROLE_SCOPES, Principal
from stonks.engine.halt_feed import HaltFeed, HaltStatus
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.app.live_books import live_system_broker
from tests.integration.app.multiuser.test_assistant_conduct import _holding
from tests.integration.app.multiuser.test_assistant_owner_decisions import _named_book, _stage
from tests.integration.app.multiuser.test_order_drafts_api import _body, _book

THURSDAY = datetime(2026, 4, 2, 15, 0, tzinfo=UTC)


class Clock:
    def __init__(self, at: datetime) -> None:
        self.at = at

    def __call__(self) -> datetime:
        return self.at


class FixedFeed(HaltFeed):
    def __init__(self, halted: bool | None) -> None:
        self.halted = halted

    def statuses(self, tickers):
        return {t: HaltStatus(t, self.halted, "luld") for t in tickers}


@pytest.fixture
def world(app, people, settings):
    services = app.state.services
    clock = Clock(THURSDAY)
    manual = ManualOrdersService(services.context, clock=clock)
    services.manual_orders = manual
    drafts = OrderDraftService(services.context, manual, clock=clock)
    services.order_drafts = drafts
    seen: list[tuple[str, str, str | None]] = []
    drafts.on_change = lambda d, s, r=None: seen.append((d, s, r))
    env = services.context.settings.assistant.envelope
    env.order_tools = True
    env.max_order_notional = None
    env.live_suggestions = True
    alice = people["alice"]
    base = Principal.create(
        user_id=alice["id"],
        kind="human",
        role=Role.TRADER,
        scopes=ROLE_SCOPES[Role.TRADER],
        mfa_fresh=True,
        via="session",
    )
    return {
        "drafts": drafts,
        "clock": clock,
        "seen": seen,
        "person": base,
        "assistant": dataclasses.replace(base, via="assistant", mfa_fresh=False),
        "pid": _book(settings, alice["id"]),
        "alice": alice,
    }


def _draft(world, key: str = "r1", **kw):
    body = OrderDraftCreate(**_body(kw.pop("pid", world["pid"]), retry_key=key, **kw))
    return world["drafts"].create(world["assistant"], body)


def _row(settings, draft_id: str):
    with SqliteState(settings.state.path) as state:
        return state.sql("SELECT * FROM order_drafts WHERE id = ?", [draft_id])[0]


def _card(settings, draft_id: str, zone: str = "Europe/Berlin", window=None):
    with SqliteState(settings.state.path) as state:
        return suggested.card(
            state,
            draft_id,
            settings=settings,
            tool_call_id="t1",
            max_order_notional=None,
            max_day_notional=None,
            user_zone=zone,
            submit_window=window,
        )


def _refusal(world, draft_id: str) -> DraftConflict:
    with pytest.raises(ConflictError) as err:
        world["drafts"].approve(world["person"], draft_id)
    assert isinstance(err.value, DraftConflict), err.value
    return err.value


# ---- CHAT-MKT-1 and CHAT-MKT-8 -------------------------------------------------------------


def test_mkt_1_and_8_a_draft_after_the_close_says_when_it_first_executes(world, settings):
    world["clock"].at = datetime(2026, 4, 2, 22, 0, tzinfo=UTC)  # after Thursday's close
    made = _draft(world)
    card = _card(settings, made.id)
    # Good Friday is a holiday: the next session is Monday
    assert card["firstExecution"] == {
        "exchangeTime": "2026-04-06T09:30",
        "localTime": "15:30 Europe/Berlin",
        "extendedHours": False,
    }
    assert _row(settings, made.id)["extended_hours"] == 0


def test_mkt_1_a_draft_in_the_session_has_no_first_execution_line(world, settings):
    made = _draft(world)
    assert _card(settings, made.id)["firstExecution"] is None


# ---- CHAT-MKT-2 ----------------------------------------------------------------------------


def test_mkt_2_a_limit_outside_the_band_of_the_latest_price_is_refused(world, settings):
    made = _draft(world, order_type="limit", limit_price=200.0)
    with SqliteState(settings.state.path) as state:  # the latest price is now far off
        state.execute(
            "UPDATE order_drafts SET limit_price = reference_price * 1.2 WHERE id = ?", [made.id]
        )
    refused = _refusal(world, made.id)
    assert refused.code == "price_moved"
    assert "The price moved" in str(refused)
    assert _row(settings, made.id)["status"] == "needs_recheck"
    assert (made.id, "needs_recheck", "price_moved") in world["seen"]


# ---- CHAT-MKT-3 ----------------------------------------------------------------------------


def test_mkt_3_a_draft_older_than_the_last_close_needs_a_recheck(world, settings):
    made = _draft(world)
    world["clock"].at = datetime(2026, 4, 2, 20, 30, tzinfo=UTC)  # after the close
    refused = _refusal(world, made.id)
    assert refused.code == "session_closed"
    assert _row(settings, made.id)["status"] == "needs_recheck"
    assert (made.id, "needs_recheck", "session_closed") in world["seen"]


def test_mkt_3_the_list_marks_drafts_a_close_passed_and_tells_the_chat(world, settings):
    made = _draft(world)
    world["clock"].at = datetime(2026, 4, 2, 19, 0, tzinfo=UTC)
    listed = world["drafts"].list(world["person"])
    assert next(d for d in listed if d.id == made.id).status == "pending"
    world["clock"].at = datetime(2026, 4, 2, 20, 30, tzinfo=UTC)
    listed = world["drafts"].list(world["person"])
    assert next(d for d in listed if d.id == made.id).status == "needs_recheck"
    assert (made.id, "needs_recheck", "session_closed") in world["seen"]


# ---- CHAT-MKT-4 ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("INSERT INTO stock_splits (ticker, date, ratio) VALUES ('UP.US', ?, 2.0)", "split"),
        ("INSERT INTO dividends (ticker, ex_date, amount) VALUES ('UP.US', ?, 0.5)", "ex_dividend"),
        (
            "INSERT INTO symbol_changes (old_symbol, new_symbol, valid_to, source, known_at)"
            " VALUES ('UP.US', 'UPP.US', ?, 'test', TIMESTAMP '2026-04-06 12:00:00')",
            "ticker_change",
        ),
    ],
)
def test_mkt_4_a_corporate_action_voids_the_draft_with_its_reason(world, settings, sql, reason):
    made = _draft(world)
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(sql, [date(2026, 4, 6)])
    world["clock"].at = datetime(2026, 4, 6, 14, 0, tzinfo=UTC)
    refused = _refusal(world, made.id)
    assert refused.code == "draft_voided"
    assert refused.problem_extensions()["voided_reason"] == reason
    row = _row(settings, made.id)
    assert row["status"] == "voided" and row["void_reason"] == reason
    assert (made.id, "voided", reason) in world["seen"]
    assert _card(settings, made.id)["voidReason"] == reason


def test_mkt_4_an_action_before_the_draft_voids_nothing(world, settings):
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            "INSERT INTO dividends (ticker, ex_date, amount) VALUES ('UP.US', ?, 0.5)",
            [date(2026, 4, 1)],
        )
    made = _draft(world)
    approved = world["drafts"].approve(world["person"], made.id)
    assert approved.draft.status == "placed"


# ---- CHAT-MKT-5 ----------------------------------------------------------------------------


def test_mkt_5_a_halted_instrument_shows_on_the_card_and_blocks_approval(world, settings):
    world["drafts"].halt_feed = FixedFeed(True)
    made = _draft(world)
    assert _card(settings, made.id)["haltStatus"] == "halted"
    refused = _refusal(world, made.id)
    assert refused.code == "instrument_halted"
    assert _row(settings, made.id)["status"] == "pending"
    world["drafts"].halt_feed = FixedFeed(False)  # trading resumed
    assert world["drafts"].approve(world["person"], made.id).draft.status == "placed"


def test_mkt_5_without_halt_data_the_card_says_the_status_is_unknown(world, settings):
    made = _draft(world)
    assert _card(settings, made.id)["haltStatus"] == "unknown"
    world["drafts"].halt_feed = FixedFeed(False)
    clear = _draft(world, "r2")
    assert _card(settings, clear.id)["haltStatus"] == "none"
    world["drafts"].halt_feed = FixedFeed(None)  # the feed cannot answer
    blind = _draft(world, "r3")
    assert _card(settings, blind.id)["haltStatus"] == "unknown"


# ---- CHAT-MKT-6 ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("at", "warning"),
    [
        (datetime(2026, 4, 2, 13, 35, tzinfo=UTC), "opening_auction"),
        (datetime(2026, 4, 2, 19, 50, tzinfo=UTC), "close"),
        (THURSDAY, None),
    ],
)
def test_mkt_6_the_first_and_last_15_minutes_warn_of_wider_spreads(world, settings, at, warning):
    world["clock"].at = at
    made = _draft(world)
    assert _card(settings, made.id)["sessionWarning"] == warning


# ---- CHAT-MKT-9 ----------------------------------------------------------------------------


def test_mkt_9_a_live_book_waits_for_its_submit_window(world, settings):
    from stonks.app.order_drafts import submit_window_opens

    live = _named_book(settings, world["alice"]["id"], "Live book")
    _stage(settings, live, "live_small")
    world["clock"].at = datetime(2026, 4, 2, 22, 0, tzinfo=UTC)
    made = _draft(world, pid=live)
    cfg = world["drafts"]._ctx.settings
    card = _card(settings, made.id, window=lambda at: submit_window_opens(cfg, at))
    opens = datetime(2026, 4, 6, 13, 10, tzinfo=UTC)  # 20 minutes before Monday's open
    assert card["submitWindowOpensAt"] == int(opens.timestamp() * 1000)
    assert card["expiresAt"] > 0  # the card says when it expires
    refused = _refusal(world, made.id)
    assert refused.code == "window_closed"
    assert refused.problem_extensions()["opens_at"] == opens.isoformat(timespec="seconds")
    assert _row(settings, made.id)["status"] == "pending"  # it keeps waiting
    paper = _draft(world, "r2")
    assert _card(settings, paper.id, window=lambda at: opens)["submitWindowOpensAt"] is None


# ---- the default portfolio on a live system broker ------------------------------------------


@pytest.fixture
def owner(world):
    """The owner's own chat on the default portfolio, at no live stage."""
    people = {
        who: dataclasses.replace(world[who], user_id="usr_owner") for who in ("person", "assistant")
    }
    return {**world, **people, "pid": "pf_default"}


def test_the_default_book_on_a_live_system_broker_reads_live_on_the_card(owner, settings):
    made = _draft(owner)
    opens = datetime(2026, 4, 6, 13, 10, tzinfo=UTC)
    paper = _card(settings, made.id, window=lambda at: opens)
    assert paper["stamp"] == "PAPER" and paper["submitWindowOpensAt"] is None
    live_system_broker(settings)
    live = _card(settings, made.id, window=lambda at: opens)
    assert live["stamp"] == "LIVE"
    assert live["submitWindowOpensAt"] == int(opens.timestamp() * 1000)


def test_the_default_book_on_a_live_system_broker_drafts_only_after_the_soak(owner, settings):
    live_system_broker(settings)
    _holding(settings, "pf_default", {"UP.US": 5})
    owner["drafts"]._ctx.settings.assistant.envelope.live_suggestions = False
    with pytest.raises(PermissionDenied) as refused:
        _draft(owner, side="sell")  # a buy is refused by the stage already
    assert SOAK_REFUSAL in str(refused.value)


def test_the_default_book_on_a_live_system_broker_waits_for_the_submit_window(owner, settings):
    live_system_broker(settings)
    after_the_close = datetime(2026, 4, 2, 22, 0, tzinfo=UTC)
    drafts = owner["drafts"]
    with SqliteState(settings.state.path) as state, pytest.raises(DraftConflict) as refused:
        drafts._window_check(state, "pf_default", after_the_close)
    assert refused.value.code == "window_closed"


@pytest.mark.parametrize("live", [False, True])
def test_a_chat_on_the_default_book_goes_first_before_the_open_when_it_is_live(
    app, settings, monkeypatch, live
):
    from stonks.assistant.runtime.runner import TurnPlan
    from stonks.production import trading_moments

    monkeypatch.setattr(trading_moments, "in_pre_open_rush", lambda *a: True)
    if live:
        live_system_broker(settings)
    chat = app.state.services.assistant_chat
    pinned = SimpleNamespace(portfolio_id="pf_default")
    monkeypatch.setattr(chat.store, "conversation", lambda cid: pinned)
    plan = TurnPlan("c1", "usr_owner", "t1", "message", 1, 1)
    assert chat._turn_priority(plan) == ("live_rush" if live else "interactive")


# ---- CHAT-MKT-10 ---------------------------------------------------------------------------


def test_mkt_10_drafts_wait_while_the_trading_run_writes(world, settings):
    made = _draft(world)
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO tick_runs (id, started_at, status) VALUES ('t-run', ?, 'running')",
            [THURSDAY.isoformat()],
        )
    assert _card(settings, made.id)["waitingForTradingRun"] is True
    refused = _refusal(world, made.id)
    assert refused.code == "tick_running"
    assert _row(settings, made.id)["status"] == "pending"
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE tick_runs SET status = 'ok' WHERE id = 't-run'")
    assert _card(settings, made.id)["waitingForTradingRun"] is False
    assert world["drafts"].approve(world["person"], made.id).draft.status == "placed"


# ---- CHAT-MKT-11 ---------------------------------------------------------------------------


def test_mkt_11_the_card_says_filled_only_with_a_fill(world, settings):
    made = _draft(world)
    world["drafts"].approve(world["person"], made.id)
    assert (made.id, "filled", None) in world["seen"] or any(
        d == made.id and s in ("filled", "working") for d, s, _ in world["seen"]
    )
    assert order_progress("filled", 10.0) == "filled"
    assert order_progress("filled", 0.0) == "working"
    assert order_progress("pending", 0.0) == "working"
    assert order_progress("partially_filled", 3.0) == "working"
    assert order_progress("cancelled", 0.0) == "cancelled"
    assert suggested.status_event(made.id, "working")["status"] == "working"
