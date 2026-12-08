"""stonks-monitor settings: two-sided alert levels, loopback only, and the
token read from the environment or one key of the env file."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from stonks.platform_monitor.rules import Level, RuleState, worst
from stonks.platform_monitor.settings import (
    BRIDGE_TOKEN_ENV,
    TOKEN_ENV,
    MetricRule,
    MonitorSettings,
    Threshold,
    Thresholds,
    load_settings,
    read_token,
)

TOKEN = "t" * 32


def test_every_default_rule_has_a_trigger_and_a_clear_level():
    """No one-sided threshold: each level has both, on the right sides."""
    thresholds = Thresholds()
    for name in Thresholds.model_fields:
        rule: MetricRule = getattr(thresholds, name)
        assert rule.degraded is not None, name
        for level in (rule.degraded, rule.down):
            if level is None:
                continue
            if rule.direction == "above":
                assert level.clear < level.trigger, name
            else:
                assert level.clear > level.trigger, name


@pytest.mark.parametrize(
    ("direction", "trigger", "clear"),
    [("above", 90, 95), ("above", 90, 90), ("below", 10, 5), ("below", 10, 10)],
)
def test_a_clear_level_on_the_wrong_side_is_refused(direction, trigger, clear):
    with pytest.raises(ValidationError):
        MetricRule(direction=direction, degraded=Threshold(trigger=trigger, clear=clear))


def test_the_down_trigger_must_be_past_the_degraded_one():
    with pytest.raises(ValidationError):
        MetricRule(
            direction="below",
            degraded=Threshold(trigger=10, clear=12),
            down=Threshold(trigger=15, clear=17),
        )


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.5", "example.org", "::"])
def test_the_monitor_binds_loopback_only(host):
    with pytest.raises(ValidationError):
        MonitorSettings(bind_host=host)


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost"])
def test_loopback_hosts_are_accepted(host):
    assert MonitorSettings(bind_host=host).bind_host == host


def test_container_mode_may_bind_its_own_interface():
    assert MonitorSettings(bind_host="0.0.0.0", container_mode=True).container_mode


def test_the_history_lives_under_the_monitor_home_never_the_data_folder(tmp_path):
    settings = MonitorSettings(home=tmp_path / "StonksMonitor")
    assert settings.history_path == tmp_path / "StonksMonitor" / "data" / "history.sqlite"


def test_settings_load_from_toml_and_unknown_keys_fail(tmp_path):
    path = tmp_path / "monitor.toml"
    path.write_text(
        'port = 8099\ngpu = "off"\n[thresholds.cpu_pct]\ndirection = "above"\n'
        "[thresholds.cpu_pct.degraded]\ntrigger = 80\nclear = 70\nhold_seconds = 60\n",
        encoding="utf-8",
    )
    settings = load_settings(path)
    assert settings.port == 8099
    assert settings.gpu == "off"
    assert settings.thresholds.cpu_pct.degraded == Threshold(trigger=80, clear=70, hold_seconds=60)
    path.write_text("token = 'x'\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        load_settings(path)


def test_a_missing_settings_file_gives_defaults(tmp_path):
    assert load_settings(tmp_path / "nope.toml") == MonitorSettings()
    assert load_settings(None) == MonitorSettings()


def test_the_token_comes_from_the_environment_first(tmp_path):
    settings = MonitorSettings(env_file=tmp_path / ".env")
    (tmp_path / ".env").write_text(f"{TOKEN_ENV}={'f' * 30}\n", encoding="utf-8")
    assert read_token(settings, {TOKEN_ENV: TOKEN}) == TOKEN


def test_the_token_falls_back_to_its_one_key_in_the_env_file(tmp_path):
    env = tmp_path / ".env"
    env.write_text(
        "# comment\nSTONKS_EODHD_API_KEY=vendor-secret\n"
        f'export {TOKEN_ENV}="{TOKEN}"\n{BRIDGE_TOKEN_ENV}={"b" * 30}\n',
        encoding="utf-8",
    )
    settings = MonitorSettings(env_file=env)
    assert read_token(settings, {}) == TOKEN
    assert read_token(settings, {}, name=BRIDGE_TOKEN_ENV) == "b" * 30


def test_a_short_or_missing_token_means_no_token(tmp_path):
    settings = MonitorSettings(env_file=tmp_path / "missing.env")
    assert read_token(settings, {TOKEN_ENV: "short"}) is None
    assert read_token(settings, {}) is None


# ---- hysteresis ---------------------------------------------------------------------


def test_a_level_turns_on_only_after_its_hold_time():
    level = Level(Threshold(trigger=90, clear=80, hold_seconds=60), above=True)
    assert level.update(95, 0) is False
    assert level.update(95, 59) is False
    assert level.update(95, 60) is True


def test_a_spike_shorter_than_the_hold_never_turns_on():
    level = Level(Threshold(trigger=90, clear=80, hold_seconds=60), above=True)
    level.update(95, 0)
    level.update(50, 30)
    assert level.update(95, 70) is False


def test_an_active_level_clears_only_past_the_clear_level():
    level = Level(Threshold(trigger=10, clear=15, hold_seconds=0), above=False)
    assert level.update(5, 0) is True
    assert level.update(12, 10) is True  # back over the trigger, not over the clear
    assert level.update(15, 20) is False


def test_no_value_keeps_the_state():
    level = Level(Threshold(trigger=10, clear=15), above=False)
    level.update(5, 0)
    assert level.update(None, 10) is True


def test_a_rule_reports_its_worst_active_level():
    rule = MetricRule(
        direction="below",
        degraded=Threshold(trigger=15, clear=17),
        down=Threshold(trigger=10, clear=12),
    )
    state = RuleState(rule)
    assert state.update(50, 0) == "up"
    assert state.update(14, 1) == "degraded"
    assert state.update(9, 2) == "down"
    assert state.update(13, 3) == "degraded"
    assert state.update(20, 4) == "up"


def test_worst_ranks_down_over_degraded_over_unknown_over_up_over_off():
    assert worst("up", "off") == "up"
    assert worst("off") == "off"
    assert worst("up", "unknown") == "unknown"
    assert worst("unknown", "degraded") == "degraded"
    assert worst("degraded", "down", "up") == "down"


def test_settings_paths_are_plain_paths(tmp_path):
    settings = MonitorSettings(deploy_state_path=tmp_path / "state.json")
    assert isinstance(settings.deploy_state_path, Path)
