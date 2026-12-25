"""Python strategies can be turned on only where the operating system keeps
their worker apart (REQ-STRAT-CODE-10): on Linux. Elsewhere the switch stays
off whatever the config, the environment or a stored setting says."""

from __future__ import annotations

import pytest

from stonks.accounts import Scope
from stonks.app.context import AppContext
from stonks.app.errors import ValidationError
from stonks.app.services import Services
from stonks.app.studio import CodeStrategiesDisabledError, DraftCreate
from stonks.app.system_settings import SystemSettingChange, SystemSettingsService
from stonks.config import DEFAULT_CONFIG_PATH, load_settings
from stonks.config_overrides import OverrideStore, apply_override, apply_overrides
from stonks.sandbox import boundary
from stonks.sandbox.boundary import NOT_HERE, code_strategies_blocked, code_strategies_on

KEY = "api.allow_code_strategies"
CODE = "class S:\n    pass\n"


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(boundary, "PLATFORM", "win32")


@pytest.fixture
def base():
    return load_settings(DEFAULT_CONFIG_PATH)


@pytest.fixture
def services(settings):
    svc = Services.create(AppContext(settings))
    svc.start()
    yield svc
    svc.shutdown()


@pytest.mark.parametrize(
    ("platform", "allowed"), [("linux", True), ("win32", False), ("darwin", False)]
)
def test_only_linux_allows_them(monkeypatch, base, platform, allowed):
    monkeypatch.setattr(boundary, "PLATFORM", platform)
    assert code_strategies_on(base) is False  # off by default everywhere
    base.api.allow_code_strategies = True  # as the config or the environment may say
    assert code_strategies_on(base) is allowed
    assert (code_strategies_blocked() is None) is allowed


def test_the_console_refuses_the_switch_with_a_plain_reason(windows, services):
    shell = Scope.service("cli")
    change = SystemSettingChange(value=True, reason="try it")
    with pytest.raises(ValidationError) as refused:
        SystemSettingsService(services.context).change(shell, KEY, change)
    assert NOT_HERE in str(refused.value)
    assert SystemSettingsService(services.context).get(shell, KEY).value is False
    off = SystemSettingChange(value=False, reason="keep it off")
    assert SystemSettingsService(services.context).change(shell, KEY, off).value is False


def test_a_stored_switch_from_another_machine_is_skipped_with_the_reason(windows, base):
    out, problems = apply_overrides(base, {KEY: True})
    assert out.api.allow_code_strategies is False and problems == {KEY: NOT_HERE}
    assert apply_override(base, KEY, "false").api.allow_code_strategies is False


def test_the_app_starts_and_keeps_them_off(settings, windows, services):
    """A config that says on never stops the app from starting (P49)."""
    settings.api.allow_code_strategies = True
    with services.context.state() as state:
        OverrideStore(state).set(KEY, True, actor="user:admin", reason="set on another machine")
    services.context.invalidate_settings()
    assert services.studio.capabilities().code_strategies is False
    with pytest.raises(CodeStrategiesDisabledError) as refused:
        services.studio.create_draft(DraftCreate(name="c", kind="code", source_code=CODE))
    assert str(refused.value) == NOT_HERE
    finder = services._user_finder
    assert finder is not None and finder.find_spec("stonks_user_strategies", None) is None


def test_no_reader_skips_the_platform_rule():
    """Everything in the app asks ``code_strategies_on``, not the setting."""
    import re
    from pathlib import Path

    import stonks

    root = Path(stonks.__file__).parent
    allowed = {"config.py", "sandbox/boundary.py", "app/studio.py", "app/services.py"}
    readers = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if re.search(r"\.api\.allow_code_strategies\b(?!`)", path.read_text(encoding="utf-8"))
    }
    assert readers <= allowed
