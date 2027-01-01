"""System settings an admin edits in the console (complexity audit F61):
a catalog of safe, non-secret keys, applied as validated overrides on top of
the TOML settings and stored in the state DB with an audit row."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from pydantic import ValidationError

from stonks.app.context import AppContext
from stonks.config import DEFAULT_CONFIG_PATH, LakeConfig, Settings, StateConfig, load_settings
from stonks.config_overrides import (
    NotEditable,
    OverrideStore,
    apply_override,
    apply_overrides,
    editable_settings,
    find_setting,
    read_value,
    with_overrides,
)
from stonks.store.state import SqliteState, StateLockTimeout


@pytest.fixture
def base() -> Settings:
    return load_settings(DEFAULT_CONFIG_PATH)


def test_the_catalog_covers_risk_schedule_and_notification_defaults(base):
    keys = {s.key for s in editable_settings(base)}
    assert "production.risk.max_weight_per_ticker" in keys
    assert "production.risk.rules.circuit_breaker.max_month_loss" in keys
    assert "production.risk.rules.drawdown_scaling.schedule" in keys
    assert "production.universe" in keys
    assert "production.model_books" in keys
    assert "notify.min_level" in keys
    assert "scheduler.jobs.tick.enabled" in keys
    assert {"accounts.signup.mode", "accounts.quotas.lab_jobs_per_day"} <= keys
    groups = {s.group for s in editable_settings(base)}
    assert groups == {
        "risk",
        "trading",
        "notifications",
        "schedule",
        "accounts",
        "assistant",
        "studio",
        "intraday",
        "data",
    }
    assert {"assistant.thinking_default", "assistant.lock_to_default"} <= keys


def test_no_secret_or_store_path_is_editable(base):
    for key in (
        "sources.eodhd.api_key",
        "notify.webhook.url",
        "brokers.alpaca.secret_key",
        "api.token",
        "state.path",
        "lake.path",
        "auth.session_hours",
        "scheduler.jobs.tick.ping_url",
        "scheduler.api_url",
    ):
        assert find_setting(base, key) is None, key
        with pytest.raises(NotEditable):
            apply_override(base, key, "x")


def test_the_contact_address_is_a_setting_and_never_ships(base):
    """REQ-QUAL-COMP-7, owner decision QUAL9."""
    key = "accounts.signup.contact_email"
    assert find_setting(base, key) is not None
    assert read_value(base, key) is None  # config/default.toml names none
    assert read_value(apply_override(base, key, " help@example.com "), key) == "help@example.com"
    assert read_value(apply_override(base, key, "  "), key) is None
    with pytest.raises(ValidationError):
        apply_override(base, key, "not an address")


def test_an_override_changes_only_its_key(base):
    out = apply_override(base, "production.risk.max_weight_per_ticker", 0.1)
    assert out.production.risk.max_weight_per_ticker == 0.1
    assert base.production.risk.max_weight_per_ticker == 0.25  # base untouched
    assert out.production.risk.rules == base.production.risk.rules
    assert out.lake == base.lake


def test_nested_rule_and_schedule_job_keys(base):
    out = apply_override(base, "production.risk.rules.circuit_breaker.max_month_loss", 0.05)
    assert out.production.risk.rules.circuit_breaker.max_month_loss == 0.05
    out = apply_override(base, "scheduler.jobs.tick.enabled", False)
    tick = next(j for j in out.scheduler.jobs if j.name == "tick")
    assert tick.enabled is False
    assert read_value(out, "scheduler.jobs.tick.enabled") is False


def test_invalid_values_are_refused(base):
    with pytest.raises(ValidationError):
        apply_override(base, "production.risk.max_weight_per_ticker", 1.5)
    with pytest.raises(ValidationError):
        apply_override(
            base, "production.risk.rules.drawdown_scaling.schedule", [[0.2, 0.5], [0.1, 0.0]]
        )
    with pytest.raises(ValidationError):
        apply_override(base, "notify.min_level", "loud")


def test_a_bad_stored_override_is_skipped_not_fatal(base):
    out, problems = apply_overrides(
        base,
        {"production.risk.max_weight_per_ticker": 7, "production.model_books": "shadow"},
    )
    assert out.production.risk.max_weight_per_ticker == 0.25
    assert out.production.model_books == "shadow"
    assert list(problems) == ["production.risk.max_weight_per_ticker"]


def test_the_store_keeps_overrides_and_audits_each_change(tmp_path):
    settings = Settings(
        lake=LakeConfig(path=tmp_path / "lake.duckdb"),
        state=StateConfig(path=tmp_path / "state.sqlite"),
    )
    with SqliteState(settings.state.path) as state:
        state.migrate()
        store = OverrideStore(state)
        store.set("production.model_books", "shadow", actor="user:ada", reason="save time")
        store.set("production.model_books", "all", actor="user:ada", reason="show records")
        assert store.values() == {"production.model_books": "all"}
        assert store.reset("production.model_books", actor="user:ada", reason="back to TOML")
        assert not store.reset("production.model_books", actor="user:ada", reason="again")
        assert store.values() == {}
        audit = state.sql(
            "SELECT action, target_id, details_json FROM audit_log"
            " WHERE target_kind = 'setting' ORDER BY id"
        )
    assert [r["action"] for r in audit] == [
        "settings.override",
        "settings.override",
        "settings.reset",
    ]
    assert all(r["target_id"] == "production.model_books" for r in audit)
    assert '"reason": "show records"' in audit[1]["details_json"]


def test_the_store_reads_nothing_before_the_table_exists(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as state:
        assert OverrideStore(state).values() == {}


@pytest.mark.parametrize(
    "error", ["database is locked", "disk I/O error", "database or disk is full"]
)
def test_a_failed_read_is_never_an_empty_answer(tmp_path, monkeypatch, error):
    """Empty means "nobody set anything": the file's looser limits would
    apply. Only a database from before the table reads as empty."""
    with SqliteState(tmp_path / "state.sqlite") as state:
        state.migrate()

        def fail(*_args, **_kwargs):
            raise sqlite3.OperationalError(error)

        monkeypatch.setattr(state, "sql", fail)
        with pytest.raises(sqlite3.OperationalError, match=error):
            OverrideStore(state).values()


def _locked_overrides(monkeypatch) -> None:
    real = SqliteState.sql

    def sql(self, query, *args, **kwargs):
        if "FROM settings_overrides" in query:
            raise StateLockTimeout("database is locked", statement=query)
        return real(self, query, *args, **kwargs)

    monkeypatch.setattr(SqliteState, "sql", sql)


def test_the_app_keeps_the_last_overrides_while_the_state_file_cannot_be_read(
    base, tmp_path, monkeypatch
):
    path = tmp_path / "state.sqlite"
    key = "production.risk.max_weight_per_ticker"
    with SqliteState(path) as state:
        state.migrate()
        OverrideStore(state).set(key, 0.03, actor="user:a", reason="tighter")
    context = AppContext(base.model_copy(update={"state": StateConfig(path=path)}))
    assert read_value(context.settings, key) == 0.03

    _locked_overrides(monkeypatch)
    for _ in range(2):
        context.invalidate_settings()  # read again, as after a change or 2 seconds
        assert read_value(context.settings, key) == 0.03


def test_a_run_from_the_shell_does_not_start_on_overrides_it_cannot_read(
    base, tmp_path, monkeypatch
):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    _locked_overrides(monkeypatch)
    with pytest.raises(StateLockTimeout):
        with_overrides(base.model_copy(update={"state": StateConfig(path=path)}))


def test_risk_labels_match_the_traders_own_limits(base):
    """One name per limit everywhere (the trader's Risk limits tab)."""
    labels = {s.key: s.label for s in editable_settings(base)}
    assert labels["production.risk.max_weight_per_ticker"] == "Largest holding"
    assert labels["production.risk.max_open_positions"] == "Open positions"
    assert labels["production.risk.cash_buffer_fraction"] == "Cash to keep"
    assert labels["production.risk.min_order_notional"] == "Smallest order"
    helps = " ".join(s.help for s in editable_settings(base))
    for raw in ("rest_of_month", "0.25 = 25%", "outbox", "shadow only"):
        assert raw not in helps


def test_a_session_job_says_which_edge_its_minutes_count_from(base):
    labels = {s.key: s.label for s in editable_settings(base)}
    assert labels["scheduler.jobs.tick.trigger.offset_minutes"] == "tick: minutes after the close"
    assert labels["scheduler.jobs.live_submit.trigger.offset_minutes"] == (
        "live_submit: minutes after the open"
    )


PCT = "production.health.min_free_disk_pct"
GB = "production.health.min_free_disk_gb"


@pytest.mark.parametrize(("key", "value"), [(PCT, 1), (PCT, 5), (PCT, 50), (GB, 5), (GB, 400)])
def test_the_free_disk_floor_is_a_setting(base, key, value):
    """REQ-OPS-HLT-9, REQ-DATA-BF-15: an admin lowers the floor at runtime."""
    entry = find_setting(base, key)
    assert entry is not None and (entry.group, entry.applies) == ("data", "next_run")
    assert read_value(apply_override(base, key, value), key) == value


@pytest.mark.parametrize(
    ("key", "value", "why"),
    [
        (PCT, 0, "from 1 to 50"),
        (PCT, 51, "from 1 to 50"),
        (PCT, float("nan"), "less than"),
        (GB, 4.9, "5 GB or more"),
        (GB, float("inf"), "5 GB or more"),
        (PCT, None, "number"),
        (GB, None, "number"),
    ],
)
def test_a_free_disk_floor_out_of_bounds_is_refused(base, key, value, why):
    with pytest.raises(ValueError, match=why):
        apply_override(base, key, value)


def test_the_free_disk_floor_has_greek_text(base):
    root = Path(__file__).resolve().parents[2]
    greek = json.loads((root / "web/src/app/core/i18n/el.json").read_text(encoding="utf-8"))
    for key in (PCT, GB):
        entry = find_setting(base, key)
        assert entry is not None
        assert greek.get(entry.label) and greek.get(entry.help), key
