"""Verify says when the code changed (REQ-LAB-REPRO-10), sees a universe
refresh under a result (REQ-UNIV-SET-19) and keeps every check so a result
can be labelled stale (REQ-LAB-STATE-3)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from stonks.lab import manifest as manifest_mod
from stonks.lab.manifest import code_change, membership_changes, universe_membership
from stonks.lab.verify import VerifyReport, VerifyTarget, verify
from stonks.lab.verify_checks import VerifyCheckStore
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from stonks.universes.base import MembershipSpan
from stonks.universes.store import UniverseStore


def _report(**over) -> VerifyReport:
    base = {
        "target": "lab_1",
        "kind": "run",
        "class_path": "m:C",
        "run_id": "lab_1",
        "objective": "sharpe",
        "tolerance": 0.05,
        "stored_score": 1.0,
        "current_score": 1.0,
    }
    return VerifyReport(**{**base, **over})


# ---- code change (REQ-LAB-REPRO-10) -----------------------------------------------


def test_code_change_names_both_shas(monkeypatch) -> None:
    monkeypatch.setattr(manifest_mod, "git_info", lambda: {"git_sha": "b" * 40})
    assert code_change({"git_sha": "a" * 40}) == (True, "a" * 12, "b" * 12)
    assert code_change({"git_sha": "b" * 40}) == (False, "b" * 12, "b" * 12)


def test_code_change_falls_back_to_the_source_hash(monkeypatch) -> None:
    monkeypatch.setattr(manifest_mod, "git_info", lambda: {"git_sha": None})
    monkeypatch.setattr(manifest_mod, "_safe_source_hash", lambda: "f" * 64)
    changed, then, now = code_change({"git_sha": None, "source_hash": "e" * 64})
    assert changed is True
    assert then == "source " + "e" * 12 and now == "source " + "f" * 12
    assert code_change({}) == (None, None, None)


def test_the_report_says_the_code_changed_first() -> None:
    report = _report(code_changed=True, code_from="aaa", code_to="bbb")
    assert report.code_note == "Code changed since this run: aaa to bbb"
    assert report.as_dict()["code_note"] == report.code_note
    assert _report(code_changed=False).code_note is None
    assert _report(code_changed=None).code_note is None


def test_verify_reports_a_code_change_and_still_reruns(monkeypatch) -> None:
    import stonks.lab.verify as verify_mod

    monkeypatch.setattr(manifest_mod, "git_info", lambda: {"git_sha": "new" + "0" * 37})
    monkeypatch.setattr(verify_mod, "_rescore", lambda *a: 1.25)
    target = VerifyTarget(
        target="lab_1",
        kind="run",
        class_path="m:C",
        params={},
        manifest={"git_sha": "old" + "0" * 37},
        run_id="lab_1",
        objective="sharpe",
        stored_score=1.0,
    )
    report = verify(target, lake=None, settings=None, tolerance=0.05)
    assert report.code_note == "Code changed since this run: old000000000 to new000000000"
    assert report.current_score == 1.25 and report.moved is True


# ---- stale (REQ-LAB-STATE-3) -------------------------------------------------------


def test_a_result_is_stale_when_it_moved_or_its_data_changed() -> None:
    assert _report().stale is False
    assert _report(current_score=2.0).stale is True
    assert _report(data_changed=True).stale is True
    assert _report(universe_changed=True).stale is True
    assert _report(code_changed=True).stale is False  # code alone is not data


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        yield s


def test_checks_are_kept_and_the_latest_one_decides(state) -> None:
    store = VerifyCheckStore(state)
    first = datetime(2026, 12, 1, tzinfo=UTC)
    second = datetime(2026, 12, 8, tzinfo=UTC)
    assert store.record([_report(data_changed=True).as_dict()], now=first) == 1
    latest = store.latest_for_runs(["lab_1", "lab_none"])
    assert set(latest) == {"lab_1"}
    assert latest["lab_1"].stale is True
    assert latest["lab_1"].checked_at.startswith("2026-12-01")
    store.record([_report().as_dict()], checked_by="u1", now=second)
    again = store.latest_for_runs(["lab_1"])["lab_1"]
    assert again.stale is False and again.checked_by == "u1"
    assert [c.checked_at[:10] for c in store.recent(target="lab_1")] == [
        "2026-12-08",
        "2026-12-01",
    ]
    assert store.record([]) == 0


def test_a_check_is_never_updated(state) -> None:
    import sqlite3

    VerifyCheckStore(state).record([_report().as_dict()])
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        state.execute("UPDATE lab_verify_checks SET stale = 1")


def test_a_score_that_is_not_finite_is_stored_as_none(state) -> None:
    store = VerifyCheckStore(state)
    store.record([_report(current_score=float("nan")).as_dict()])
    (check,) = store.recent()
    assert check.current_score is None and check.moved is False


# ---- universe spans (REQ-UNIV-SET-19) ----------------------------------------------


@pytest.fixture
def lake(tmp_path):
    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    yield lake
    lake.close()


def _dataset(lake) -> SimpleNamespace:
    return SimpleNamespace(
        lake=lake,
        universe_id="u1",
        universe=["A.US", "B.US"],
        full_window=(date(2025, 1, 1), date(2025, 12, 31)),
    )


def test_the_manifest_keeps_the_spans_in_the_window(lake) -> None:
    UniverseStore(lake).replace_membership(
        "u1",
        [
            MembershipSpan("A.US", date(2020, 1, 1), None),
            MembershipSpan("B.US", date(2025, 3, 1), date(2025, 6, 1)),
            MembershipSpan("OLD.US", date(2010, 1, 1), date(2015, 1, 1)),  # before the window
        ],
    )
    record = universe_membership(_dataset(lake))
    assert record is not None
    assert record["universe_id"] == "u1"
    assert record["spans"] == [
        ["A.US", "2020-01-01", None],
        ["B.US", "2025-03-01", "2025-06-01"],
    ]
    assert len(record["hash"]) == 64
    assert membership_changes(lake, record) == (False, [])
    assert universe_membership(SimpleNamespace(lake=lake, universe_id=None)) is None


def test_a_span_change_with_the_same_tickers_is_seen(lake) -> None:
    store = UniverseStore(lake)
    store.replace_membership(
        "u1",
        [
            MembershipSpan("A.US", date(2020, 1, 1), None),
            MembershipSpan("B.US", date(2025, 3, 1), date(2025, 6, 1)),
        ],
    )
    record = universe_membership(_dataset(lake))
    assert record is not None
    store.replace_membership(
        "u1",
        [
            MembershipSpan("A.US", date(2020, 1, 1), None),
            MembershipSpan("B.US", date(2025, 3, 1), date(2025, 9, 1)),  # left later
        ],
    )
    assert membership_changes(lake, record) == (True, ["B.US"])

    target = VerifyTarget(
        target="lab_1",
        kind="run",
        class_path="m:C",
        params={},
        manifest={"universe_membership": record},
    )
    report = verify(target, lake=lake, settings=None, tolerance=0.05)
    assert report.universe_changed is True
    assert report.universe_changed_tickers == ["B.US"]
    assert report.stale is True


def test_an_older_manifest_has_no_universe_verdict(lake) -> None:
    target = VerifyTarget(target="t", kind="run", class_path="m:C", params={}, manifest={})
    report = verify(target, lake=lake, settings=None, tolerance=0.05)
    assert report.universe_changed is None and report.universe_changed_tickers == []


# ---- when the data was read (REQ-UX-RESIL-7) ---------------------------------------


def test_the_read_time_is_found_in_a_manifest_sqlite_cannot_parse() -> None:
    import json

    from stonks.app.trial_ledger import _read_at

    text = json.dumps(
        {"costs": {"fee_bps": float("nan")}, "created_at": "2026-04-02T08:30:00+00:00"},
        sort_keys=True,
    )
    assert "NaN" in text
    assert _read_at(text) == datetime(2026, 4, 2, 8, 30, tzinfo=UTC)
    assert _read_at("{}") is None
    assert _read_at(None) is None
