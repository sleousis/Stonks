"""The streaming, engine and live options switches are console settings
(owner decision ADV11, REQ-ADV-XC-2): only an admin with a fresh second
factor changes them, and every change lands in ``audit_log`` with who,
the old value, the new value and the reason."""

from __future__ import annotations

import json

import pytest

from stonks.auth.errors import PermissionDenied
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.config import DEFAULT_CONFIG_PATH, Settings, load_settings
from stonks.config_overrides import OverrideStore, apply_override, find_setting
from stonks.store.state import SqliteState

SWITCHES = ("streaming.enabled", "engine.enabled", "production.options.live")


@pytest.fixture
def base() -> Settings:
    return load_settings(DEFAULT_CONFIG_PATH)


@pytest.mark.parametrize("key", SWITCHES)
def test_each_switch_is_an_editable_intraday_setting(base, key):
    entry = find_setting(base, key)
    assert entry is not None and entry.group == "intraday"
    assert apply_override(base, key, True) is not base


def test_live_trading_kinds_are_on_and_an_admin_turns_them_off(base):
    """LEAD7 and LEAD23: nobody needs an admin to start, the admin keeps the
    switch. Each portfolio still starts with no options level."""
    assert base.streaming.enabled and base.streaming.run_in_app and base.engine.enabled
    assert not base.engine.books and base.production.options.live
    out = base
    for key in SWITCHES:
        out = apply_override(out, key, False)
    assert not out.streaming.enabled and not out.engine.enabled
    assert not out.production.options.live


def _principal(role: str, *, fresh: bool) -> Principal:
    return Principal.create(
        user_id="u1",
        kind="human",
        role=role,  # type: ignore[arg-type]
        scopes=["read", "paper", "trade", "lab", "admin"],
        mfa_fresh=fresh,
        via="session",
    )


def test_only_an_admin_with_a_fresh_code_may_change_them():
    with pytest.raises(PermissionDenied):
        require(_principal("trader", fresh=True), Permission.SETTINGS_MANAGE)
    with pytest.raises(PermissionDenied):
        require(_principal("admin", fresh=False), Permission.SETTINGS_MANAGE)
    require(_principal("admin", fresh=True), Permission.SETTINGS_MANAGE)


def test_the_audit_row_names_the_old_and_the_new_value(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as state:
        state.migrate()
        store = OverrideStore(state)
        store.set("production.options.live", True, actor="user:ada", reason="go", before=False)
        store.set("production.options.live", False, actor="user:ada", reason="stop")
        rows = state.sql(
            "SELECT actor, action, target_id, details_json, created_at FROM audit_log"
            " WHERE target_id = 'production.options.live' ORDER BY id"
        )
    first, second = (json.loads(r["details_json"]) for r in rows)
    assert first == {"from": False, "to": True, "reason": "go"}
    assert second == {"from": True, "to": False, "reason": "stop"}
    assert all(r["actor"] == "user:ada" and r["created_at"] for r in rows)


def test_the_live_options_gate_reads_the_console_override(tmp_path, monkeypatch):
    from stonks.options.live.gate import configured_live

    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").mkdir()
    state_path = tmp_path / "state.sqlite"
    (tmp_path / "config" / "default.toml").write_text(
        f'[state]\npath = "{state_path.as_posix()}"\n'
        f'[lake]\npath = "{(tmp_path / "lake.duckdb").as_posix()}"\n'
    )
    assert configured_live() is True  # on for everyone until an admin turns it off (LEAD23)
    with SqliteState(state_path) as state:
        state.migrate()
        OverrideStore(state).set("production.options.live", False, actor="user:ada", reason="stop")
    assert configured_live() is False
