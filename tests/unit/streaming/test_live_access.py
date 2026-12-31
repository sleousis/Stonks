"""Whose live prices these are (REQ-LEAD-LIVE-9, owner decision LEAD7)."""

from __future__ import annotations

import sqlite3
from datetime import date

import pytest

from stonks.accounts import Role
from stonks.accounts.models import DEFAULT_OWNER_ID
from stonks.streaming.access import (
    latest_answer,
    may_use_live,
    people_with_live,
    record_answer,
)
from stonks.streaming.symbols import pick_symbols
from tests.unit.streaming.test_symbols import NOW, order, person, state, watch  # noqa: F401

DAY = date(2026, 9, 20)


def say(state, answer="agreed", **kw):  # noqa: F811
    body = {
        "source": "eodhd",
        "answered_on": DAY,
        "note": "mail of 20 September, in the data folder",
        "actor": f"user:{DEFAULT_OWNER_ID}",
        "now": NOW,
    }
    return record_answer(state, answer=answer, **(body | kw))


def test_without_an_answer_only_the_key_holder_sees_them(state):  # noqa: F811
    bob, _ = person(state, "bob", Role.TRADER)
    eve, _ = person(state, "eve", Role.ADMIN)
    assert people_with_live(state) == [DEFAULT_OWNER_ID]
    assert not may_use_live(state, bob) and not may_use_live(state, eve)


def test_the_agreement_opens_them_and_a_refusal_closes_them_again(state):  # noqa: F811
    bob, _ = person(state, "bob", Role.TRADER)
    say(state)
    assert may_use_live(state, bob) and people_with_live(state) == [DEFAULT_OWNER_ID, bob]
    say(state, "refused")
    assert not may_use_live(state, bob) and may_use_live(state, DEFAULT_OWNER_ID)
    kept = latest_answer(state)
    assert kept is not None and (kept.answer, kept.answered_on) == ("refused", DAY)


def test_a_disabled_account_never_sees_them(state):  # noqa: F811
    bob, _ = person(state, "bob", Role.TRADER)
    say(state)
    state.execute("UPDATE users SET status = 'disabled' WHERE id = ?", [bob])
    assert not may_use_live(state, bob) and bob not in people_with_live(state)
    assert not may_use_live(state, "nobody") and not may_use_live(state, None)


def test_the_agreement_never_covers_a_broker_s_prices(state):  # noqa: F811
    bob, _ = person(state, "bob", Role.TRADER)
    say(state)
    assert not may_use_live(state, bob, "ibkr")
    assert may_use_live(state, DEFAULT_OWNER_ID, "ibkr")
    with pytest.raises(ValueError, match="ibkr"):
        say(state, source="ibkr")


@pytest.mark.parametrize(
    "bad", [{"answered_on": date(2026, 9, 29)}, {"note": "  "}, {"source": "other"}]
)
def test_an_answer_needs_a_past_date_and_a_place(state, bad):  # noqa: F811
    with pytest.raises(ValueError):
        say(state, **bad)
    assert latest_answer(state) is None


def test_every_answer_stays_on_record(state):  # noqa: F811
    say(state)
    for sql in (
        "UPDATE live_price_agreements SET answer = 'refused'",
        "DELETE FROM live_price_agreements",
    ):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            state.execute(sql)


def test_the_symbols_are_everyone_s_once_agreed_the_key_holder_first(state):  # noqa: F811
    bob, book = person(state, "bob", Role.TRADER)
    order(state, book, "BOBS.US")
    watch(state, bob, ["BOB.US"])
    watch(state, DEFAULT_OWNER_ID, ["ADA.US"])
    looking = {bob: ["LOOK.US"], DEFAULT_OWNER_ID: ["MINE.US"]}

    def picked(**kw):
        return pick_symbols(state, now=NOW, limit=50, looking=looking, **kw)

    assert picked() == ["ADA.US", "MINE.US"]
    say(state)
    assert picked() == ["BOBS.US", "ADA.US", "BOB.US", "MINE.US", "LOOK.US"]
    # a ticker with quotes takes two places
    assert pick_symbols(state, now=NOW, limit=5, slots=lambda _t: 2) == ["BOBS.US", "ADA.US"]
