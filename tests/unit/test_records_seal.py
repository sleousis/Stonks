"""Declared and sealed records (REQ-LEAD-SEAL-1, -2, -3, -5, -8)."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from functools import partial

import pytest

from stonks.core.clock import FixedClock
from stonks.records import (
    RecordError,
    add_correction,
    declare_record,
    list_entries,
    seal_due,
    seal_session,
    verify_record,
)
from stonks.records.seal import canonical, private_hash, sha256

PF = "pf_record"
DECLARED = FixedClock(datetime(2027, 1, 4, 18, 0, tzinfo=UTC))
LATER = FixedClock(datetime(2027, 1, 12, 22, 0, tzinfo=UTC))


@pytest.fixture(autouse=True)
def _book(state):
    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
        " VALUES (?, 'usr_owner', 'Record book', 'simulated', '2026-01-01')",
        [PF],
    )


def _snapshot(state, day: str, value: float, *, taken_at: str | None = None, positions=None):
    state.execute(
        "INSERT INTO portfolio_snapshots (tick_id, as_of, taken_at, cash, positions_json,"
        " total_value, portfolio_id, source) VALUES (NULL, ?, ?, ?, ?, ?, ?, 'tick')",
        [
            day,
            taken_at or f"{day}T21:00:00Z",
            value,
            json.dumps(positions or {}),
            value,
            PF,
        ],
    )


_orders = 0


def _fill(state, day: str, ticker: str, quantity: float, price: float, fee: float):
    global _orders
    _orders += 1
    cid = f"ord_{_orders}"
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, portfolio_id,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, 'market', 'filled', ?, ?, ?)",
        [cid, ticker, "buy" if quantity > 0 else "sell", abs(quantity), PF, day, day],
    )
    state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [cid, ticker, quantity, price, fee, f"{day}T14:31:00Z", PF],
    )


def _declare(state, start=date(2027, 1, 5)):
    return declare_record(
        state,
        portfolio_id=PF,
        name="Momentum on US stocks",
        benchmark="SPY.US",
        start_date=start,
        versions={"momentum": "v3"},
        rules={"max_positions": 10},
        actor="user:trader",
        clock=DECLARED,
    )


def _week(state):
    _snapshot(state, "2027-01-04", 10_000.0)  # before the record: only a base
    _snapshot(state, "2027-01-05", 10_100.0)
    _fill(state, "2027-01-05", "AAPL.US", 10, 190.0, 1.0)
    _snapshot(state, "2027-01-06", 10_302.0)
    _snapshot(state, "2027-01-07", 10_199.0)


# ---- REQ-LEAD-SEAL-1: declared before the first session --------------------------------


def test_a_record_needs_a_known_portfolio(state):
    with pytest.raises(RecordError, match="no portfolio"):
        declare_record(
            state,
            portfolio_id="pf_missing",
            name="x",
            benchmark="SPY.US",
            start_date=date(2027, 1, 5),
            versions={"momentum": "v3"},
            rules={},
            actor="user:trader",
            clock=DECLARED,
        )


def test_a_record_starts_only_after_the_day_it_is_declared(state):
    with pytest.raises(RecordError, match="starts after"):
        _declare(state, start=date(2027, 1, 4))
    with pytest.raises(RecordError, match="starts after"):
        _declare(state, start=date(2027, 1, 1))


def test_no_session_from_before_the_declaration_can_be_sealed(state):
    record = _declare(state)
    _week(state)
    with pytest.raises(RecordError, match="before the record starts"):
        seal_session(state, record.id, date(2027, 1, 4), clock=LATER)
    # nor by writing the row by hand: the database refuses it
    with pytest.raises(sqlite3.IntegrityError, match="before its declaration"):
        state.execute(
            "INSERT INTO record_private (record_id, seq, kind, session, payload_json, salt,"
            " private_hash, created_at) VALUES (?, 9, 'session', '2027-01-04', '{}', 's', 'h', 'x')",
            [record.id],
        )


def test_the_declaration_is_entry_zero_with_what_was_declared(state):
    record = _declare(state)
    [entry] = list_entries(state, record.id)
    assert entry.seq == 0 and entry.kind == "declare"
    assert entry.private["versions"] == {"momentum": "v3"}
    assert entry.private["rules"]["max_positions"] == 10
    assert entry.private["benchmark"] == "SPY.US"
    assert entry.public["start_date"] == "2027-01-05"
    assert "benchmark" not in entry.public  # a ticker is never public (REQ-LEAD-PUB-2)
    assert "versions" not in entry.public and "rules" not in entry.public


def test_a_record_declared_before_the_index_left_the_public_layer_still_verifies(
    state, monkeypatch
):
    from stonks.records import seal

    monkeypatch.setattr(seal, "public_payload", partial(seal.public_payload, version=1))
    record = _declare(state)
    monkeypatch.undo()
    assert list_entries(state, record.id)[0].public["benchmark"] == "SPY.US"
    _week(state)
    seal_due(state, record.id, date(2027, 1, 7), clock=LATER)
    assert verify_record(state, record.id).ok


# ---- REQ-LEAD-SEAL-2: two layers per session ----------------------------------------------


def test_each_session_gets_a_private_and_a_public_layer(state):
    record = _declare(state)
    _week(state)
    sealed = seal_due(state, record.id, date(2027, 1, 7), clock=LATER)
    assert [e.session for e in sealed] == ["2027-01-05", "2027-01-06", "2027-01-07"]
    first = sealed[0]
    assert first.private["value"] == 10_100.0
    assert first.private["fills"] == [
        {"ticker": "AAPL.US", "quantity": 10.0, "price": 190.0, "fee": 1.0}
    ]
    assert first.private["fees"] == 1.0
    assert first.private["stage"] == "sim_paper"
    assert first.private["versions"] == {"momentum": "v3"}
    assert first.public["return_pct"] == pytest.approx(1.0)
    assert first.public["fills"] == 1 and first.public["stage"] == "sim_paper"
    # the public layer never carries an amount or a ticker
    text = canonical(first.public)
    assert "10100" not in text and "AAPL" not in text
    # the private hash is salted, the public one chains
    assert first.private_hash == private_hash(first.salt, first.private)
    assert first.private_hash != sha256(canonical(first.private))
    assert first.public["private_hash"] == first.private_hash
    assert sealed[1].prev_hash == first.public_hash
    assert sealed[1].public["return_pct"] == pytest.approx(2.0)


def test_sealing_twice_or_out_of_order_is_refused(state):
    record = _declare(state)
    _week(state)
    seal_session(state, record.id, date(2027, 1, 6), clock=LATER)
    with pytest.raises(RecordError, match="not after"):
        seal_session(state, record.id, date(2027, 1, 5), clock=LATER)
    with pytest.raises(RecordError, match="not after"):
        seal_session(state, record.id, date(2027, 1, 6), clock=LATER)


@pytest.mark.parametrize("table", ["records", "record_private", "record_public"])
def test_the_database_refuses_to_change_or_delete_an_entry(state, table):
    record = _declare(state)
    _week(state)
    seal_due(state, record.id, date(2027, 1, 7), clock=LATER)
    column = "name" if table == "records" else "created_at"
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        state.execute(f"UPDATE {table} SET {column} = 'x'")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        state.execute(f"DELETE FROM {table}")


def test_a_deposit_is_not_a_return(state):
    """10,000 up 20%, then 50,000 added: the deposit day returns 0%."""
    record = _declare(state)
    _snapshot(state, "2027-01-04", 10_000.0)
    _snapshot(state, "2027-01-05", 12_000.0)
    _snapshot(state, "2027-01-06", 62_000.0)
    state.execute(
        "INSERT INTO portfolio_cash_flows (portfolio_id, flow_date, kind, amount, created_at,"
        " created_by) VALUES (?, '2027-01-06', 'deposit', 50000, 'x', 'y')",
        [PF],
    )
    sealed = seal_due(state, record.id, date(2027, 1, 6), clock=LATER)
    assert sealed[0].public["return_pct"] == pytest.approx(20.0)
    assert sealed[1].public["return_pct"] == pytest.approx(0.0)
    assert sealed[1].public["cash_flows"] == 1


# ---- REQ-LEAD-SEAL-3: verify ------------------------------------------------------------


def test_an_untouched_record_verifies(state):
    record = _declare(state)
    _week(state)
    seal_due(state, record.id, date(2027, 1, 7), clock=LATER)
    result = verify_record(state, record.id)
    assert result.ok, result.problems
    assert result.entries == 4 and result.sessions == 3


def _drop_guards(state):
    for (name,) in state.sql(
        "SELECT name FROM sqlite_master WHERE type = 'trigger' AND (tbl_name LIKE 'record%')"
    ):
        state.execute(f'DROP TRIGGER "{name}"')


def _sealed_week(state):
    record = _declare(state)
    _week(state)
    seal_due(state, record.id, date(2027, 1, 7), clock=LATER)
    _drop_guards(state)
    return record


def _tamper_payload(state, table, record_id, seq, key, value):
    row = state.sql(
        f"SELECT payload_json FROM {table} WHERE record_id = ? AND seq = ?", [record_id, seq]
    )[0]
    payload = json.loads(row["payload_json"])
    payload[key] = value
    state.execute(
        f"UPDATE {table} SET payload_json = ? WHERE record_id = ? AND seq = ?",
        [canonical(payload), record_id, seq],
    )


_PRIVATE_FIELDS = {
    "value": 10_400.0,
    "base_value": 10_000.0,
    "cash_flows": [{"amount": 5.0, "currency": "USD"}],
    "fills": [{"ticker": "X.US", "quantity": 1.0, "price": 1.0, "fee": 0.0}],
    "fees": 0.5,
    "stage": "live_small",
    "versions": {"momentum": "v4"},
    "session": "2027-01-08",
}
_PUBLIC_FIELDS = {
    "return_pct": 9.9,
    "stage": "live_small",
    "fills": 7,
    "cash_flows": 3,
    "private_hash": "0" * 64,
    "prev_hash": "1" * 64,
    "session": "2027-01-08",
    "seq": 5,
    "record": "rec_other",
    "kind": "correction",
    "v": 3,
}


@pytest.mark.parametrize(("key", "value"), sorted(_PRIVATE_FIELDS.items()))
def test_each_private_field_changed_is_caught(state, key, value):
    record = _sealed_week(state)
    _tamper_payload(state, "record_private", record.id, 2, key, value)
    result = verify_record(state, record.id)
    assert not result.ok
    assert result.first is not None and result.first.session in ("2027-01-06", "2027-01-08")
    assert any(p.seq == 2 for p in result.problems)


@pytest.mark.parametrize(("key", "value"), sorted(_PUBLIC_FIELDS.items()))
def test_each_public_field_changed_is_caught(state, key, value):
    record = _sealed_week(state)
    _tamper_payload(state, "record_public", record.id, 2, key, value)
    result = verify_record(state, record.id)
    assert not result.ok
    assert any(p.seq == 2 and p.kind == "changed" for p in result.problems)


@pytest.mark.parametrize(
    ("table", "column", "value"),
    [
        ("record_private", "salt", "00"),
        ("record_private", "private_hash", "a" * 64),
        ("record_private", "kind", "correction"),
        ("record_private", "session", "2027-01-08"),
        ("record_public", "public_hash", "b" * 64),
        ("record_public", "prev_hash", "c" * 64),
        ("record_public", "kind", "correction"),
        ("record_public", "session", "2027-01-08"),
    ],
)
def test_each_sealed_column_changed_is_caught(state, table, column, value):
    record = _sealed_week(state)
    state.execute(
        f"UPDATE {table} SET {column} = ? WHERE record_id = ? AND seq = 2", [value, record.id]
    )
    result = verify_record(state, record.id)
    assert not result.ok
    assert result.first is not None and result.first.session == "2027-01-06"


def test_a_removed_session_is_named(state):
    record = _sealed_week(state)
    state.execute("DELETE FROM record_private WHERE record_id = ? AND seq = 2", [record.id])
    state.execute("DELETE FROM record_public WHERE record_id = ? AND seq = 2", [record.id])
    result = verify_record(state, record.id)
    assert result.first is not None
    assert result.first.session == "2027-01-06" and result.first.kind == "removed"


def test_a_removed_session_renumbered_and_rehashed_is_still_named(state):
    """The owner deletes a bad day and rebuilds the chain: the ledger still
    holds the session, so verify names it."""
    record = _declare(state)
    _week(state)
    seal_session(state, record.id, date(2027, 1, 5), clock=LATER)
    seal_session(state, record.id, date(2027, 1, 7), clock=LATER)
    result = verify_record(state, record.id)
    assert result.first is not None
    assert (result.first.session, result.first.kind) == ("2027-01-06", "removed")


def test_an_added_session_is_named(state):
    record = _sealed_week(state)
    rows = state.sql("SELECT * FROM record_private WHERE record_id = ? AND seq = 3", [record.id])
    pub = state.sql("SELECT * FROM record_public WHERE record_id = ? AND seq = 3", [record.id])
    for table, row in (("record_private", rows[0]), ("record_public", pub[0])):
        cols = row.keys()
        values = [4 if c == "seq" else row[c] for c in cols]
        state.execute(
            f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            values,
        )
    result = verify_record(state, record.id)
    assert result.first is not None and result.first.session == "2027-01-07"
    assert any(p.kind == "added" for p in result.problems)


def test_reordered_sessions_are_named(state):
    record = _sealed_week(state)
    for table in ("record_private", "record_public"):
        state.execute(f"UPDATE {table} SET seq = 99 WHERE record_id = ? AND seq = 1", [record.id])
        state.execute(f"UPDATE {table} SET seq = 1 WHERE record_id = ? AND seq = 2", [record.id])
        state.execute(f"UPDATE {table} SET seq = 2 WHERE record_id = ? AND seq = 99", [record.id])
    result = verify_record(state, record.id)
    assert any(p.kind == "reordered" for p in result.problems)
    assert result.first is not None and result.first.session == "2027-01-05"


def test_a_changed_ledger_without_a_correction_is_named(state):
    record = _declare(state)
    _week(state)
    seal_due(state, record.id, date(2027, 1, 7), clock=LATER)
    state.execute(
        "UPDATE fills SET price = 189.0 WHERE portfolio_id = ? AND ticker = 'AAPL.US'", [PF]
    )
    result = verify_record(state, record.id)
    assert result.first is not None
    assert (result.first.session, result.first.kind) == ("2027-01-05", "changed")


def test_the_declaration_changed_is_caught(state):
    record = _sealed_week(state)
    state.execute("UPDATE records SET benchmark = 'QQQ.US' WHERE id = ?", [record.id])
    result = verify_record(state, record.id)
    assert any(p.seq == 0 for p in result.problems)


# ---- REQ-LEAD-SEAL-5: corrections ---------------------------------------------------------


def test_a_late_fill_adds_a_correction_with_old_new_and_reason(state):
    record = _declare(state)
    _week(state)
    seal_due(state, record.id, date(2027, 1, 7), clock=LATER)
    # a fill of the 6th the broker reported late, and the 6th's value with it
    _fill(state, "2027-01-06", "MSFT.US", 2, 400.0, 1.0)
    _snapshot(state, "2027-01-06", 10_301.0, taken_at="2027-01-08T09:00:00Z")
    fixed = seal_due(state, record.id, date(2027, 1, 7), clock=LATER)
    assert [(e.kind, e.session) for e in fixed] == [
        ("correction", "2027-01-06"),
        ("correction", "2027-01-07"),  # its base moved with it
    ]
    first = fixed[0]
    assert first.private["old"]["value"] == 10_302.0
    assert first.private["new"]["value"] == 10_301.0
    assert len(first.private["new"]["fills"]) == 1
    assert "late or corrected fill" in first.private["reason"]
    assert "session before it" in fixed[1].private["reason"]
    assert first.public["return_pct_old"] == pytest.approx(2.0)
    assert first.public["return_pct_new"] == pytest.approx(1.990099, abs=1e-6)
    # the session entry stays, the correction sits beside it
    entries = list_entries(state, record.id)
    assert [e.kind for e in entries].count("session") == 3
    assert verify_record(state, record.id).ok


def test_a_correction_with_a_written_reason(state):
    record = _declare(state)
    _week(state)
    seal_due(state, record.id, date(2027, 1, 7), clock=LATER)
    _snapshot(state, "2027-01-07", 10_250.0, taken_at="2027-01-09T09:00:00Z")
    with pytest.raises(RecordError, match="reason"):
        add_correction(state, record.id, date(2027, 1, 7), reason="  ", clock=LATER)
    entry = add_correction(
        state, record.id, date(2027, 1, 7), reason="broker restated the close", clock=LATER
    )
    assert entry is not None and entry.private["reason"] == "broker restated the close"
    assert add_correction(state, record.id, date(2027, 1, 7), clock=LATER) is None
    assert verify_record(state, record.id).ok


def test_a_correction_whose_old_figures_were_edited_is_caught(state):
    record = _declare(state)
    _week(state)
    seal_due(state, record.id, date(2027, 1, 7), clock=LATER)
    _snapshot(state, "2027-01-07", 10_250.0, taken_at="2027-01-09T09:00:00Z")
    entry = add_correction(state, record.id, date(2027, 1, 7), reason="restated", clock=LATER)
    assert entry is not None
    _drop_guards(state)
    payload = dict(entry.private)
    payload["old"] = {**payload["old"], "value": 10_250.0}
    state.execute(
        "UPDATE record_private SET payload_json = ?, private_hash = ? WHERE record_id = ?"
        " AND seq = ?",
        [canonical(payload), private_hash(entry.salt, payload), record.id, entry.seq],
    )
    result = verify_record(state, record.id)
    assert any(p.seq == entry.seq for p in result.problems)


# ---- REQ-LEAD-SEAL-8: splits and a corrected dividend -------------------------------------


def test_a_split_a_reverse_split_and_a_corrected_dividend(state):
    """A split scales the holdings and the price, never the value, so it
    changes no sealed entry and no return. A dividend the broker corrects
    later adds one correction entry."""
    record = _declare(state)
    _snapshot(state, "2027-01-04", 10_000.0, positions={"AAPL.US": 10})
    _snapshot(state, "2027-01-05", 10_100.0, positions={"AAPL.US": 10})
    # 4-for-1 split: 40 shares at a quarter of the price
    _snapshot(state, "2027-01-06", 10_100.0, positions={"AAPL.US": 40})
    # 1-for-8 reverse split: 5 shares at eight times the price
    _snapshot(state, "2027-01-07", 10_100.0, positions={"AAPL.US": 5})
    # a dividend of 20 booked on the 8th
    _snapshot(state, "2027-01-08", 10_120.0, positions={"AAPL.US": 5})
    sealed = seal_due(state, record.id, date(2027, 1, 8), clock=LATER)
    assert [e.public["return_pct"] for e in sealed][1:3] == [0.0, 0.0]
    before = [(e.seq, e.public_hash) for e in list_entries(state, record.id)]

    # the broker corrects the dividend to 15
    _snapshot(state, "2027-01-08", 10_115.0, taken_at="2027-01-10T09:00:00Z")
    fixed = seal_due(state, record.id, date(2027, 1, 8), clock=LATER)
    assert [(e.kind, e.session) for e in fixed] == [("correction", "2027-01-08")]
    assert "corrected value" in fixed[0].private["reason"]
    after = [(e.seq, e.public_hash) for e in list_entries(state, record.id)]
    assert after[: len(before)] == before  # no sealed entry changed
    assert verify_record(state, record.id).ok


# ---- the trading run seals ----------------------------------------------------------------


def _tick(state, day: date, dry_run: bool = False):
    from stonks.production.hooks import TickHookContext

    return TickHookContext(
        state=state,
        lake=None,  # type: ignore[arg-type]
        tick_id="t1",
        as_of=day,
        dry_run=dry_run,
        signals=None,
        portfolios={},
    )


def test_the_trading_run_seals_and_corrects_each_record(state):
    from stonks.production.hooks import registered_hooks

    [hook] = [h for h in registered_hooks("tick") if h.name == "record_seal"]
    record = _declare(state)
    _week(state)
    assert hook.run(_tick(state, date(2027, 1, 6), dry_run=True)) is None
    assert hook.run(_tick(state, date(2027, 1, 6))) == {
        "records_sealed": 2,
        "records_corrected": 0,
    }
    assert hook.run(_tick(state, date(2027, 1, 6))) is None
    _snapshot(state, "2027-01-06", 10_300.0, taken_at="2027-01-07T09:00:00Z")
    out = hook.run(_tick(state, date(2027, 1, 7)))
    assert out == {"records_sealed": 1, "records_corrected": 1}
    assert verify_record(state, record.id).ok


def test_a_record_that_fails_never_stops_the_run(state, monkeypatch):
    from stonks.production.hooks import record_seal

    _declare(state)
    _week(state)

    def boom(*_a, **_k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(record_seal, "seal_due", boom)
    out = record_seal.RecordSealHook().run(_tick(state, date(2027, 1, 7)))
    assert out is not None and len(out["records_failed"]) == 1


# ---- stonks record ------------------------------------------------------------------------


@pytest.fixture
def cli(state, monkeypatch):
    from contextlib import contextmanager

    from typer.testing import CliRunner

    from stonks import cli_records

    @contextmanager
    def same_state():
        yield state

    monkeypatch.setattr(cli_records, "_state", same_state)
    runner = CliRunner()
    return lambda *args: runner.invoke(cli_records.app, list(args))


def test_the_cli_seals_shows_and_verifies(state, cli):
    record = _declare(state)
    _week(state)
    assert cli("seal", record.id, "--through", "2027-01-07").exit_code == 0
    shown = cli("show", record.id, "--public")
    lines = [json.loads(line) for line in shown.output.splitlines()]
    assert [line["seq"] for line in lines] == [0, 1, 2, 3]
    ok = cli("verify", record.id)
    assert ok.exit_code == 0 and "check out" in ok.output
    _drop_guards(state)
    state.execute("DELETE FROM record_public WHERE record_id = ? AND seq = 3", [record.id])
    bad = cli("verify", record.id, "--json")
    assert bad.exit_code == 1
    assert json.loads(bad.output)["first"]["session"] == "2027-01-07"


def test_the_cli_shows_each_month_against_the_brokers_statement(state, cli):
    """REQ-LEAD-SEAL-7: from the record's first month on."""
    record = _declare(state)
    for month, status, n in (("2020-01", "checked", 0), ("2027-01", "differs", 2)):
        items = [
            {"kind": "fee", "key": str(i), "ours": 1.0, "broker": 2.0, "detail": "x"}
            for i in range(n)
        ]
        state.execute(
            "INSERT INTO broker_month_checks (portfolio_id, month, status, differences,"
            " items_json, checked_at) VALUES (?, ?, ?, ?, ?, 'x')",
            [PF, month, status, n, json.dumps(items)],
        )
    out = cli("show", record.id).output
    assert "2027-01: 2 items differ from the broker's statement" in out, out
    assert "2020-01" not in out


def test_the_cli_refuses_a_start_before_tomorrow(state, cli):
    result = cli(
        "declare", "--portfolio", PF, "--name", "x", "--benchmark", "SPY.US",
        "--start", "2020-01-01", "--version", "momentum=v1",
    )  # fmt: skip
    assert result.exit_code == 2
    assert "starts after" in result.output


# ---- REQ-LEAD-SEAL-6: after a restore from a backup ------------------------------------


def _restore(state, at: datetime):
    from stonks.records.restores import note_restore

    return note_restore(state, backup_id="b1", now=at)


def test_a_session_a_restore_lost_shows_as_a_gap_and_the_next_entry_names_it(state):
    """The backup held Tuesday. Wednesday and Thursday were lost, and the
    restore ran on Friday before the market closed."""
    record = _declare(state)
    _snapshot(state, "2027-01-04", 10_000.0)
    _snapshot(state, "2027-01-05", 10_100.0)
    seal_due(state, record.id, date(2027, 1, 5), clock=LATER)
    assert _restore(state, datetime(2027, 1, 8, 9, 0, tzinfo=UTC)) == 1
    _snapshot(state, "2027-01-08", 10_300.0)
    [friday] = seal_due(state, record.id, date(2027, 1, 8), clock=LATER)
    assert friday.public["missing_before"] == ["2027-01-06", "2027-01-07"]
    assert "rebuilt_on" not in friday.public  # Friday closed after the restore
    assert verify_record(state, record.id).ok


def test_a_lost_session_comes_back_only_marked_rebuilt(state):
    record = _declare(state)
    _snapshot(state, "2027-01-04", 10_000.0)
    _snapshot(state, "2027-01-05", 10_100.0)
    seal_due(state, record.id, date(2027, 1, 5), clock=LATER)
    _restore(state, datetime(2027, 1, 8, 9, 0, tzinfo=UTC))
    _snapshot(state, "2027-01-08", 10_300.0)
    seal_due(state, record.id, date(2027, 1, 8), clock=LATER)
    _snapshot(state, "2027-01-07", 10_200.0)  # rebuilt by hand, after Friday was sealed
    added = seal_due(state, record.id, date(2027, 1, 8), clock=LATER)
    rebuilt = next(e for e in added if e.kind == "session")
    assert rebuilt.session == "2027-01-07"
    assert rebuilt.public["rebuilt_on"] == "2027-01-12"
    seal_due(state, record.id, date(2027, 1, 8), clock=LATER)  # Friday's base moved
    assert verify_record(state, record.id).ok


def test_without_a_restore_a_late_session_is_never_sealed(state):
    record = _declare(state)
    _snapshot(state, "2027-01-04", 10_000.0)
    _snapshot(state, "2027-01-05", 10_100.0)
    _snapshot(state, "2027-01-07", 10_200.0)
    seal_due(state, record.id, date(2027, 1, 7), clock=LATER)
    _snapshot(state, "2027-01-06", 10_150.0)
    assert all(
        e.kind == "correction" for e in seal_due(state, record.id, date(2027, 1, 7), clock=LATER)
    )
    first = verify_record(state, record.id).first
    assert first is not None and first.session == "2027-01-06"
    with pytest.raises(RecordError, match="not after the last sealed session"):
        seal_session(state, record.id, date(2027, 1, 6), clock=LATER)


def test_a_rebuilt_mark_without_a_restore_is_found(state):
    from stonks.records.ledger import session_facts
    from stonks.records.seal import _append

    record = _declare(state)
    _week(state)
    facts = session_facts(state, PF, date(2027, 1, 5), {"momentum": "v3"})
    _append(state, record.id, {"kind": "session", "rebuilt_on": "2027-01-12", **(facts or {})},
            "2027-01-05", LATER)  # fmt: skip
    first = verify_record(state, record.id).first
    assert first is not None and first.kind == "added" and "no restore lost" in first.detail


def test_a_restore_note_is_kept_for_good_and_covers_a_record_with_no_session(state):
    from stonks.records.restores import lost_sessions, was_lost

    record = _declare(state)
    _restore(state, datetime(2027, 1, 7, 23, 0, tzinfo=UTC))
    assert was_lost(state, record, date(2027, 1, 7))  # closed two hours before
    assert not was_lost(state, record, date(2027, 1, 4))  # before the record starts
    assert [d.isoformat() for d in lost_sessions(state, record)] == [
        "2027-01-05", "2027-01-06", "2027-01-07",
    ]  # fmt: skip
    for sql in ("UPDATE record_restores SET backup_id = 'x'", "DELETE FROM record_restores"):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            state.execute(sql)


# ---- a long record stays quick ---------------------------------------------------------


def _reads(state, work) -> int:
    seen: list[str] = []
    state.con.set_trace_callback(lambda sql: seen.append(sql) if sql.startswith("SELECT") else None)
    try:
        work()
    finally:
        state.con.set_trace_callback(None)
    return len(seen)


def test_the_reads_of_a_daily_seal_do_not_grow_with_the_record(state):
    """One run after each trading day, for as long as the record lives."""
    record = _declare(state)
    clock = FixedClock(datetime(2028, 1, 1, tzinfo=UTC))
    first = date(2027, 1, 5)
    counts = []
    for start, stop in ((0, 5), (5, 105)):
        for n in range(start, stop):
            day = (first + timedelta(days=n)).isoformat()
            _snapshot(state, day, 10_000.0 + n)
            _fill(state, day, "AAPL.US", 1, 190.0, 1.0)
        assert len(seal_due(state, record.id, through=date(2027, 12, 31), clock=clock)) == (
            stop - start
        )
        counts.append(
            _reads(
                state,
                lambda: (
                    seal_due(state, record.id, through=date(2027, 12, 31), clock=clock),
                    verify_record(state, record.id),
                ),
            )
        )
    assert counts[1] == counts[0]


def test_the_facts_of_a_day_come_from_that_day_alone(state):
    """The newest snapshot of the day counts, with the session before as
    its base, that day's fills and the stage it had then."""
    from stonks.records.ledger import SessionLedger

    _week(state)
    _snapshot(state, "2027-01-06", 10_400.0, taken_at="2027-01-06T22:00:00Z")
    _fill(state, "2027-01-06", "MSFT.US", 2, 400.0, 0.5)
    ledger = SessionLedger(state, PF)
    facts = ledger.facts(date(2027, 1, 6), {"b": "2", "a": "1"})
    assert facts is not None
    assert (facts["value"], facts["base_value"], facts["fees"]) == (10_400.0, 10_100.0, 0.5)
    assert [f["ticker"] for f in facts["fills"]] == ["MSFT.US"]
    assert list(facts["versions"]) == ["a", "b"]
    first = ledger.facts(date(2027, 1, 4), {})
    assert first is not None and first["base_value"] is None
    assert ledger.facts(date(2027, 1, 8), {}) is None
    assert ledger.sessions() == [date(2027, 1, d) for d in (4, 5, 6, 7)]
