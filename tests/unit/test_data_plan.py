"""The data plan's end date and licence (REQ-DATA-LOSS-5, REQ-DATA-GOV-4).

An admin records the day each source's plan ends in the console. The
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
    active_people,
    licence_warning,
    plan_licences,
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
    assert plan_licences(base) == {"eodhd": "personal"}


def test_an_admin_records_the_end_date_in_the_console(base):
    entry = find_setting(base, "ensure.plan_ends.eodhd")
    assert entry is not None and entry.group == "data"
    out = apply_override(base, "ensure.plan_ends.eodhd", "2027-03-31")
    assert out.ensure.plan_ends["eodhd"] == END
    # blank clears it
    assert apply_override(out, "ensure.plan_ends.eodhd", "").ensure.plan_ends["eodhd"] is None


def test_the_licence_is_a_console_setting_with_two_choices(base):
    entry = find_setting(base, "sources.eodhd.licence")
    assert entry is not None and entry.group == "data"
    out = apply_override(base, "sources.eodhd.licence", "commercial")
    assert out.sources.eodhd.licence == "commercial"
    assert plan_licences(out) == {"eodhd": "commercial"}
    with pytest.raises(ValueError):
        apply_override(base, "sources.eodhd.licence", "family")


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
    # the router drops a repeated key, the job sends one event per mark
    assert keys == [
        "data_plan_end:eodhd:2027-03-31:30",
        "data_plan_end:eodhd:2027-03-31:30",
        "data_plan_end:eodhd:2027-03-31:7",
    ]
    first = sent[0]
    assert first.audience.kind == "admins"
    assert "30 days" in first.title
    assert "2027-03-31" in first.body


def test_a_reminder_after_a_missed_day_names_the_days_really_left(state):
    """The PC was off at 30 and at 7 days: each late reminder still says the truth."""
    sent: list = []
    for left in (25, 5, 1, 0):
        send_plan_reminders(state, {"eodhd": END}, END - timedelta(days=left), publish=sent.append)
    assert [e.title for e in sent] == [
        "Your EODHD data plan ends in 25 days",
        "Your EODHD data plan ends in 5 days",
        "Your EODHD data plan ends tomorrow",
        "Your EODHD data plan ends today",
    ]
    assert "(1 day left)" in sent[2].body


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
    assert licence_warning("open", personal, reachable=True) == ["EODHD"]
    assert licence_warning(None, personal, reachable=True) == ["EODHD"]  # unset is not closed
    assert licence_warning("approval", personal, reachable=True) == ["EODHD"]
    assert licence_warning("closed", personal, reachable=True) == []
    assert licence_warning("open", {"eodhd": "commercial"}, reachable=True) == []
    assert licence_warning("open", {"eodhd": None}, reachable=True) == []
    assert licence_warning("open", personal, reachable=False) == []


def test_a_personal_plan_covers_one_person_so_a_second_account_warns(state):
    """LEAD25: it does not matter that sign-up is closed and nobody comes from outside."""
    personal = {"eodhd": "personal"}
    assert licence_warning("closed", personal, reachable=False, people=1) == []
    assert licence_warning("closed", personal, reachable=False, people=2) == ["EODHD"]
    assert licence_warning("closed", {"eodhd": "commercial"}, reachable=False, people=2) == []
    before = active_people(state)
    for uid, status in (("u8", "active"), ("u9", "disabled")):
        state.execute(
            "INSERT INTO users (id, email, display_name, role, status, created_at)"
            " VALUES (?, ?, 'B', 'trader', ?, ?)",
            [uid, f"{uid}@example.test", status, NOW.isoformat()],
        )
    assert active_people(state) == before + 1


def test_the_reminder_says_who_may_use_stored_data_after_the_plan(state):
    """REQ-DATA-LOSS-8."""
    sent = []
    send_plan_reminders(state, {"eodhd": END}, END - timedelta(days=30), publish=sent.append)
    assert sent[0].body.endswith("only its holder may use the stored data, privately.")


# ---- the scheduled job ----------------------------------------------------------------


class _Quiet:
    def send(self, *args, **kwargs) -> None:
        pass


def _job_ctx(settings: Settings, day: date):
    from stonks.scheduling.jobs import JobSpec, RunContext
    from stonks.scheduling.triggers import DailyTrigger, Fire

    at = datetime(day.year, day.month, day.day, 8, 20, tzinfo=UTC)
    return RunContext(
        spec=JobSpec("data_plan_reminders", "data_plan_reminders", DailyTrigger(at.time())),
        fire=Fire(at, day, day.isoformat()),
        run_id="srun_plan",
        now=at,
        settings=settings,
        notifier=_Quiet(),  # type: ignore[arg-type]
    )


@pytest.mark.parametrize("registry", ["local", "in_process", "api"])
def test_the_job_is_registered_on_every_backend(registry):
    from stonks.scheduling.api_backend import API_ACTIONS
    from stonks.scheduling.in_process import IN_PROCESS_ACTIONS
    from stonks.scheduling.local import LOCAL_ACTIONS

    actions = {"local": LOCAL_ACTIONS, "in_process": IN_PROCESS_ACTIONS, "api": API_ACTIONS}
    assert "data_plan_reminders" in actions[registry].names()


def test_the_job_skips_without_an_end_date(base, state, tmp_path):
    from stonks.scheduling.local import data_plan_reminders_action

    base.state.path = tmp_path / "state.sqlite"
    assert data_plan_reminders_action(_job_ctx(base, END)).status == "skipped"


def test_the_job_reminds_the_admins_at_a_mark(base, state, tmp_path):
    from stonks.scheduling.local import data_plan_reminders_action

    _session(state, "127.0.0.1", NOW)  # an admin to tell
    base.state.path = tmp_path / "state.sqlite"
    base.ensure.plan_ends = {"eodhd": END}
    outcome = data_plan_reminders_action(_job_ctx(base, END - timedelta(days=7)))
    assert outcome.status == "succeeded"
    assert outcome.detail == {"reminded": 1}
