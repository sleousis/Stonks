"""The ``power`` health check (REQ-QUAL-PORT-7)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from stonks.config import HealthConfig, load_settings
from stonks.ops.power import PowerStatus, read_power
from stonks.production.ops_checks import power_check


def test_running_on_the_battery_warns():
    check = power_check(HealthConfig(), lambda: PowerStatus(True, False, 62))
    assert check is not None and not check.ok and check.warning
    assert "62% left" in check.detail


def test_on_mains_with_a_ups_is_fine():
    check = power_check(HealthConfig(), lambda: PowerStatus(True, True, 100))
    assert check is not None and check.ok


@pytest.mark.parametrize("status", [None, PowerStatus(backup=False, on_mains=True)])
def test_no_ups_is_only_a_warning_where_one_is_expected(status):
    assert power_check(HealthConfig(), lambda: status) is None
    check = power_check(HealthConfig(expect_power_backup=True), lambda: status)
    assert check is not None and not check.ok and check.warning and "UPS" in check.detail


def test_the_env_switch_turns_the_expectation_on(monkeypatch):
    monkeypatch.setenv("STONKS_EXPECT_POWER_BACKUP", "true")
    assert load_settings().production.health.expect_power_backup is True


@pytest.mark.parametrize(
    ("battery", "expected"),
    [
        (None, PowerStatus(False, True)),
        (SimpleNamespace(percent=49.6, power_plugged=False), PowerStatus(True, False, 50)),
        (SimpleNamespace(percent=100, power_plugged=None), PowerStatus(True, True, 100)),
    ],
)
def test_what_the_system_says(monkeypatch, battery, expected):
    monkeypatch.setattr("psutil.sensors_battery", lambda: battery, raising=False)
    assert read_power() == expected
