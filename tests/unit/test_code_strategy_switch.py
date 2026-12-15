"""The code strategies switch is a console setting (REQ-STRAT-CODE-2): an
admin with a fresh second factor turns it on with a reason, without a
TOML edit, and the Studio reads it on the next request."""

from __future__ import annotations

import pytest
from pydantic import SecretStr

from stonks.config import DEFAULT_CONFIG_PATH, Settings, load_settings
from stonks.config_overrides import apply_override, find_setting

KEY = "api.allow_code_strategies"


@pytest.fixture
def base() -> Settings:
    return load_settings(DEFAULT_CONFIG_PATH)


def test_the_shipped_default_is_off(base):
    assert base.api.allow_code_strategies is False


def test_the_switch_is_an_editable_studio_setting(base):
    entry = find_setting(base, KEY)
    assert entry is not None
    assert entry.group == "studio"
    assert "sandbox" in entry.help


def test_the_override_turns_code_strategies_on(base):
    out = apply_override(base, KEY, True)
    assert out.api.allow_code_strategies is True
    assert base.api.allow_code_strategies is False


def test_the_override_keeps_the_api_token(base):
    with_token = base.model_copy(
        update={"api": base.api.model_copy(update={"token": SecretStr("tok")})}
    )
    out = apply_override(with_token, KEY, True)
    assert out.api.token is not None and out.api.token.get_secret_value() == "tok"


def test_no_other_api_key_becomes_editable(base):
    for key in ("api.token", "api.host", "api.ui_dist", "api.allowed_hosts"):
        assert find_setting(base, key) is None


def test_turning_the_switch_logs_a_config_intervention_with_the_reason(tmp_path):
    """REQ-STRAT-CODE-8: on, off and back to the default each write a
    ``config`` row in the intervention log, with who and why."""
    from stonks.config_overrides import OverrideStore
    from stonks.store.state import SqliteState

    with SqliteState(tmp_path / "state.sqlite") as state:
        state.migrate()
        store = OverrideStore(state)
        store.set(KEY, True, actor="user:ada", reason="our quants need it")
        store.set(KEY, False, actor="user:ada", reason="audit next week")
        store.reset(KEY, actor="user:ada", reason="use the file")
        store.set("lab.max_trials", 10, actor="user:ada", reason="not a switch")
        rows = state.sql("SELECT kind, actor, reason, strategy_id FROM status_changes ORDER BY id")
    assert [dict(r) for r in rows] == [
        {
            "kind": "config",
            "actor": "user:ada",
            "reason": "Python strategies turned on: our quants need it",
            "strategy_id": None,
        },
        {
            "kind": "config",
            "actor": "user:ada",
            "reason": "Python strategies turned off: audit next week",
            "strategy_id": None,
        },
        {
            "kind": "config",
            "actor": "user:ada",
            "reason": "Python strategies back to the default: use the file",
            "strategy_id": None,
        },
    ]
