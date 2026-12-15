"""What happened while you were away (CHAT-FAIL-25): one line each for an
answer that finished or failed, a suggested order that expired or was
approved or rejected elsewhere, a lab run that finished or failed, and a
halt that opened, all after the moment you last saw the chat."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from stonks.app.assistant_away import while_away
from stonks.assistant.chat_store import ChatStore

from .chat_support import OTHER, OWNER, make_state

SEEN = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
NOW = SEEN + timedelta(hours=3)


def _iso(at: datetime) -> str:
    return at.isoformat()


def _setup(tmp_path):
    factory = make_state(tmp_path)
    store = ChatStore(factory)
    conv = store.create(OWNER)
    with factory() as s:
        for pid, owner in (("pf_a", OWNER), ("pf_b", OTHER)):
            s.execute(
                "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
                " VALUES (?, ?, ?, 'simulated', ?)",
                [pid, owner, f"Book {pid}", _iso(SEEN)],
            )
    return factory, store, conv.id


def _away(factory, store, cid, seen_at=SEEN):
    conv = store.conversation(cid)
    assert conv is not None
    return while_away(
        factory,
        conversation_id=cid,
        owner_id=OWNER,
        seen_seq=conv.seen_seq,
        seen_at=_iso(seen_at) if seen_at else None,
        path=store.path(cid, conv.active_leaf_id),
        all_messages=store.all_messages(cid),
        now=NOW,
    )


def _turn(factory, cid, tid, status, finished):
    with factory() as s:
        s.execute(
            "INSERT INTO assistant_turns (id, conversation_id, owner_id, model, prompt_version,"
            " status, started_at, finished_at) VALUES (?, ?, ?, 'm', 'p', ?, ?, ?)",
            [tid, cid, OWNER, status, _iso(finished - timedelta(seconds=5)), _iso(finished)],
        )


def _draft(factory, cid, did, status, *, decided=None, expires=NOW + timedelta(days=1)):
    with factory() as s:
        s.execute(
            "INSERT INTO order_drafts (id, owner_id, portfolio_id, source, conversation_id,"
            " retry_key, ticker, side, quantity, order_type, reason, reference_price, notional,"
            " status, created_at, expires_at, decided_at) VALUES (?, ?, 'pf_a', 'assistant', ?,"
            " ?, 'AAPL.US', 'buy', 1, 'market', 'r', 100, 100, ?, ?, ?, ?)",
            [
                did,
                OWNER,
                cid,
                did,
                status,
                _iso(SEEN - timedelta(hours=1)),
                _iso(expires),
                _iso(decided) if decided else None,
            ],
        )


def test_nothing_shows_for_a_chat_never_seen(tmp_path):
    factory, store, cid = _setup(tmp_path)
    _turn(factory, cid, "trn_1", "done", SEEN + timedelta(minutes=1))
    assert _away(factory, store, cid, seen_at=None) is None


def test_nothing_shows_when_nothing_happened(tmp_path):
    factory, store, cid = _setup(tmp_path)
    _turn(factory, cid, "trn_old", "done", SEEN - timedelta(minutes=1))
    assert _away(factory, store, cid) is None


def test_answers_finished_and_failed_after_you_left(tmp_path):
    factory, store, cid = _setup(tmp_path)
    _turn(factory, cid, "trn_old", "done", SEEN - timedelta(minutes=1))
    _turn(factory, cid, "trn_1", "done", SEEN + timedelta(minutes=1))
    _turn(factory, cid, "trn_2", "failed", SEEN + timedelta(minutes=2))
    _turn(factory, cid, "trn_3", "interrupted", SEEN + timedelta(minutes=3))
    _turn(factory, cid, "trn_4", "stopped", SEEN + timedelta(minutes=4))
    away = _away(factory, store, cid)
    assert away is not None
    assert [(i.kind, i.ref) for i in away.items] == [
        ("answer_finished", "trn_1"),
        ("answer_failed", "trn_2"),
        ("answer_failed", "trn_3"),
    ]


def test_suggested_orders_expired_approved_or_rejected_elsewhere(tmp_path):
    factory, store, cid = _setup(tmp_path)
    _draft(factory, cid, "od_ok", "placed", decided=SEEN + timedelta(minutes=5))
    _draft(factory, cid, "od_no", "rejected", decided=SEEN + timedelta(minutes=6))
    _draft(factory, cid, "od_gone", "pending", expires=SEEN + timedelta(minutes=7))
    _draft(factory, cid, "od_live", "pending")  # still open: no line
    _draft(factory, cid, "od_before", "placed", decided=SEEN - timedelta(minutes=1))
    away = _away(factory, store, cid)
    assert away is not None
    assert [(i.kind, i.ref, i.label) for i in away.items] == [
        ("draft_approved", "od_ok", "AAPL.US"),
        ("draft_rejected", "od_no", "AAPL.US"),
        ("draft_expired", "od_gone", "AAPL.US"),
    ]


def test_lab_runs_this_chat_started(tmp_path):
    factory, store, cid = _setup(tmp_path)
    user = store.add_message(cid, "user", "run it", parent_id=None)
    for job in ("job_aa", "job_bb"):
        store.add_message(
            cid,
            "tool",
            json.dumps({"ok": True, "result": {"id": job, "status": "queued"}}),
            parent_id=user,
            tool_call_id=f"call_{job}",
        )
    with factory() as s:
        for run, job, verdict, error in (
            ("lab_1", "job_aa", "pass", None),
            ("lab_2", "job_bb", "error", "no data"),
            ("lab_3", "job_other", "pass", None),  # another chat's run
        ):
            s.execute(
                "INSERT INTO lab_runs (id, strategy_class, started_at, finished_at, verdict,"
                " error, job_id) VALUES (?, 'stonks.strategies:Momentum', ?, ?, ?, ?, ?)",
                [run, _iso(SEEN), _iso(SEEN + timedelta(minutes=9)), verdict, error, job],
            )
    away = _away(factory, store, cid)
    assert away is not None
    assert sorted((i.kind, i.ref, i.label) for i in away.items) == [
        ("lab_failed", "lab_2", "Momentum"),
        ("lab_finished", "lab_1", "Momentum"),
    ]


def test_halts_that_cover_you(tmp_path):
    factory, store, cid = _setup(tmp_path)
    at = _iso(SEEN + timedelta(minutes=10))
    with factory() as s:
        for scope, user, pf in (
            ("global", None, None),
            ("user", OWNER, None),
            ("user", OTHER, None),  # someone else's: no line
            ("portfolio", None, "pf_a"),
            ("portfolio", None, "pf_b"),  # someone else's book: no line
        ):
            s.execute(
                "INSERT INTO risk_halts (kind, scope, user_id, portfolio_id, reason, tripped_by,"
                " tripped_at) VALUES ('kill', ?, ?, ?, 'r', 't', ?)",
                [scope, user, pf, at],
            )
    away = _away(factory, store, cid)
    assert away is not None
    assert [(i.kind, i.label) for i in away.items] == [
        ("halt_opened", "global"),
        ("halt_opened", "user"),
        ("halt_opened", "Book pf_a"),
    ]


def test_the_lines_sit_after_the_last_message_you_saw(tmp_path):
    factory, store, cid = _setup(tmp_path)
    first = store.add_message(cid, "user", "hi", parent_id=None)
    with factory() as s:
        s.execute(
            "UPDATE assistant_messages SET created_at = ? WHERE id = ?",
            [_iso(SEEN - timedelta(minutes=1)), first],
        )
    later = store.add_message(cid, "assistant", "hello", parent_id=first)
    with factory() as s:
        s.execute(
            "UPDATE assistant_messages SET created_at = ? WHERE id = ?",
            [_iso(SEEN + timedelta(minutes=1)), later],
        )
    store.update(cid, active_leaf_id=later)
    _turn(factory, cid, "trn_1", "done", SEEN + timedelta(minutes=1))
    away = _away(factory, store, cid)
    assert away is not None and away.after_message_id == first


def test_mark_seen_records_the_moment(tmp_path):
    factory, store, cid = _setup(tmp_path)
    assert store.seen_at(cid) is None
    store.mark_seen(cid, 0)
    seen = store.seen_at(cid)
    assert seen is not None
    assert abs(datetime.fromisoformat(seen) - datetime.now(UTC)) < timedelta(minutes=1)
