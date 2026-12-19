"""The data plan's end date and licence (REQ-DATA-LOSS-5, REQ-DATA-GOV-4).

An admin records the day each source's plan ends in the console; the
``data_plan_reminders`` job tells every admin 30, 7 and 1 days before it,
each once. The licence class of each source is recorded next to it, and
the Settings page warns when sign-up is open to people outside the family
install while a source is on a personal licence."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.config import DEFAULT_CONFIG_PATH, Settings, load_settings
from stonks.config_overrides import apply_override, find_setting
from stonks.ingest.data_plan import (
    licence_warning,
    plan_reminders,
    reachable_from_internet,
    send_plan_reminders,
)
from stonks.store.state import SqliteState

END = date(2027, 3, 31)


@pytest.fixture
def base() -> Settings:
    return load_settings(DEFAULT_CONFIG_PATH)


@pytest.fixture
def state(tmp_path):
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    yield state
    state.close()


# ---- the settings ---------------------------------------------------------------------


def test_the_shipped_defaults_record_no_end_and_a_personal_licence(base):
    assert base.ensure.plan_ends == {"eodhd": None}
    assert base.ensure.licences == {"eodhd": "personal"}


def test_an_admin_records_the_end_date_in_the_console(base):
    entry = find_setting(base, "ensure.plan_ends.eodhd")
    assert entry is not None and entry.group == "data"
    out = apply_override(base, "ensure.plan_ends.eodhd", "2027-03-31")
    assert out.ensure.plan_ends["eodhd"] == END
    # blank clears it
    assert apply_override(out, "ensure.plan_ends.eodhd", "").ensure.plan_ends["eodhd"] is None


def test_the_licence_is_a_console_setting_with_two_choices(base):
    entry = find_setting(base, "ensure.licences.eodhd")
    assert entry is not None and entry.group == "data"
    out = apply_override(base, "ensure.licences.eodhd", "commercial")
    assert out.ensure.licences["eodhd"] == "commercial"
    with pytest.raises(ValueError):
        apply_override(base, "ensure.licences.eodhd", "family")


# ---- reminders ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("days_left", "mark"),
    [(45, None), (31, None), (30, 30), (12, 30), (7, 7), (2, 7), (1, 1), (0, 1), (-1, None)],
)
def test_the_reminder_mark_for_each_day(days_left, mark):
    reminders = plan_reminders({"eodhd": END}, END - timedelta(days=days_left))
    assert [r.mark for r in reminders] == ([mark] if mark else [])


def test_no_end_date_no_reminder():
    assert plan_reminders({"eodhd": None}, date(2027, 1, 1)) == []


def test_each_mark_reminds_the_admins_once(state):
    sent: list = []
    for day in (END - timedelta(days=30), END - timedelta(days=29), END - timedelta(days=7)):
        send_plan_reminders(state, {"eodhd": END}, day, publish=sent.append)
    keys = [e.dedupe_key for e in sent]
    # the router drops a repeated key; the job sends one event per mark
    assert keys == [
        "data_plan_end:eodhd:2027-03-31:30",
        "data_plan_end:eodhd:2027-03-31:30",
        "data_plan_end:eodhd:2027-03-31:7",
    ]
    first = sent[0]
    assert first.audience.kind == "admins"
    assert "30 days" in first.title
    assert "2027-03-31" in first.body


def test_a_failed_send_never_raises(state):
    def boom(event):
        raise RuntimeError("down")

    assert send_plan_reminders(state, {"eodhd": END}, END - timedelta(days=1), publish=boom) == 0


# ---- the licence warning --------------------------------------------------------------


def _session(state: SqliteState, ip: str, created: datetime) -> None:
    state.execute(
        "INSERT INTO users (id, email, display_name, role, status, created_at)"
        " VALUES ('u1', 'a@example.test', 'A', 'admin', 'active', ?)"
        " ON CONFLICT(id) DO NOTHING",
        [created.isoformat()],
    )
    state.execute(
        "INSERT INTO sessions (id_hash, user_id, csrf_hash, created_at, last_seen_at,"
        " expires_at, ip) VALUES (?, 'u1', 'c', ?, ?, ?, ?)",
        [f"h-{ip}-{created.isoformat()}", created.isoformat(), created.isoformat(),
         (created + timedelta(days=1)).isoformat(), ip],
    )  # fmt: skip


NOW = datetime(2026, 12, 15, 12, tzinfo=UTC)


def test_reachable_only_when_a_recent_session_came_from_the_internet(state):
    _session(state, "100.101.2.3", NOW - timedelta(days=1))  # tailnet
    _session(state, "192.168.1.4", NOW - timedelta(days=1))  # home network
    _session(state, "9.9.9.9", NOW - timedelta(days=60))  # too old
    assert not reachable_from_internet(state, NOW)
    _session(state, "9.9.9.9", NOW - timedelta(days=2))
    assert reachable_from_internet(state, NOW)


def test_the_request_itself_from_the_internet_counts(state):
    assert reachable_from_internet(state, NOW, request_ip="8.8.4.4")
    assert not reachable_from_internet(state, NOW, request_ip="100.64.0.9")


def test_the_warning_needs_open_signup_a_personal_licence_and_outside_reach():
    personal = {"eodhd": "personal"}
    assert licence_warning("open", personal, reachable=True) is not None
    assert licence_warning(None, personal, reachable=True) is not None  # unset is not closed
    assert licence_warning("approval", personal, reachable=True) is not None
    assert licence_warning("closed", personal, reachable=True) is None
    assert licence_warning("open", {"eodhd": "commercial"}, reachable=True) is None
    assert licence_warning("open", personal, reachable=False) is None
    text = licence_warning("open", personal, reachable=True) or ""
    assert "EODHD" in text and "personal" in text
