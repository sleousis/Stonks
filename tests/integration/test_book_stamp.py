"""One answer for PAPER or LIVE and the follow mode of a book
(REQ-API-WRITE-5, REQ-NOTIF-ROUTE-11)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from stonks.accounts import PortfolioRepository, Role, Scope, UserRepository
from stonks.production.live.stages import change_stage
from stonks.production.live.stamp import BookStamps, book_stamp, stamp_label

NOW = "2026-01-05T15:00:00+00:00"
SIMULATED = SimpleNamespace(brokers=SimpleNamespace(kind="simulated"))


def _go_live(state, portfolio_id: str) -> None:
    for to in ("gateway_readonly", "broker_paper", "live_small"):
        change_stage(
            state, portfolio_id, to, actor="user:test", reason="test",  # type: ignore[arg-type]
            gate_report={"target": to, "passed": True},
        )  # fmt: skip


def _strategy(state, sid: str) -> None:
    state.execute(
        "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
        " VALUES (?, 'm:C', '{}', 'active', ?, ?)",
        [sid, NOW, NOW],
    )


def _follow(state, user_id, pf, sid, mode, enabled=1) -> None:
    state.execute(
        "INSERT INTO subscriptions (id, user_id, strategy_id, portfolio_id, mode, enabled,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [f"sub_{sid}_{mode}", user_id, sid, pf, mode, enabled, NOW, NOW],
    )


@pytest.fixture
def alice(state):
    return UserRepository(state).create(display_name="Alice", role=Role.TRADER, actor="t")


@pytest.fixture
def book(state, alice):
    return PortfolioRepository(state).create(Scope.for_user(alice), name="Main")


def test_a_new_book_is_paper_in_paper_mode(state, book):
    stamp = book_stamp(state, SIMULATED, book.id)
    assert (stamp.portfolio_id, stamp.mode, stamp.live, stamp.label) == (
        book.id,
        "paper",
        False,
        "PAPER",
    )


def test_a_live_stage_reads_live_and_a_book_with_no_follow_reads_auto(state, book):
    _go_live(state, book.id)
    stamp = book_stamp(state, SIMULATED, book.id)
    assert (stamp.live, stamp.label, stamp.mode) == (True, "LIVE", "auto")


def test_the_mode_is_the_strongest_enabled_follow_or_the_strategys_own(state, alice, book):
    for sid in ("a", "b", "c"):
        _strategy(state, sid)
    _follow(state, alice.id, book.id, "a", "paper")
    _follow(state, alice.id, book.id, "b", "approve")
    _follow(state, alice.id, book.id, "c", "auto", enabled=0)  # off: does not count
    stamps = BookStamps(state, SIMULATED)
    assert stamps.get(book.id).mode == "approve"
    assert stamps.get(book.id, "a").mode == "paper"
    assert stamps.get(book.id, "c").mode == "auto"  # that strategy's own follow
    assert stamps.get(book.id, "unknown").mode == "approve"


def test_the_default_book_follows_the_system_broker(state):
    live = SimpleNamespace(
        brokers=SimpleNamespace(kind="alpaca", alpaca=SimpleNamespace(paper=False, allow_live=True))
    )
    assert book_stamp(state, live, "pf_default").live is True
    assert book_stamp(state, SIMULATED, "pf_default").live is False


def test_an_unreadable_answer_reads_live(state, book):
    assert book_stamp(state, object(), "pf_default").live is True


def test_stamp_label():
    assert (stamp_label(True), stamp_label(False)) == ("LIVE", "PAPER")
