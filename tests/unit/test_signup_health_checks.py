"""``signup_email`` health warnings (REQ-ACCT-SIGNUP-13). The owner turned
the captcha off by default (decisions S7), so no captcha is not a warning."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from stonks.app.operations import OperationsService
from stonks.signup.settings import SignupSettings
from stonks.store.state import SqliteState


@pytest.fixture(autouse=True)
def _no_proxy_seen(monkeypatch):
    """The proxy watch is the process's own: another test may have filled it."""
    from stonks.signup import limits

    monkeypatch.setattr(limits, "PROXY_WATCH", limits.ProxyWatch())


def _service(tmp_path, **signup) -> OperationsService:
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as s:
        s.migrate()

    @contextmanager
    def state():
        with SqliteState(path) as s:
            yield s

    settings = SimpleNamespace(accounts=SimpleNamespace(signup=SignupSettings(**signup)))
    return OperationsService(SimpleNamespace(settings=settings, state=state))  # type: ignore[arg-type]


@pytest.mark.parametrize("mode", ["open", "approval"])
def test_no_captcha_is_not_a_warning(tmp_path, mode):
    [check] = _service(tmp_path, mode=mode, captcha="none").signup_checks(email_available=True)
    assert check.ok and check.detail == "ok"


def test_missing_email_is_still_a_warning(tmp_path):
    [check] = _service(tmp_path, mode="approval").signup_checks(email_available=False)
    assert not check.ok and check.warning
    assert "can't send email" in check.detail and "captcha" not in check.detail


def test_open_sign_up_without_email_fails_health(tmp_path):
    """REQ-OPS-DEP-24: sign-up set to Open but no verification mail can go
    out is a failure, not a warning, so ``stonks health`` exits 1."""
    [check] = _service(tmp_path, mode="open").signup_checks(email_available=False)
    assert not check.ok and not check.warning
    assert "verification" in check.detail


@pytest.mark.parametrize("mode", [None, "approval"])
def test_without_open_sign_up_missing_email_only_warns(tmp_path, mode):
    """Unset or Approval: an admin approves new accounts, so no mail is a
    warning (REQ-ACCT-SIGNUP-13)."""
    [check] = _service(tmp_path, mode=mode).signup_checks(email_available=False)
    assert not check.ok and check.warning


def test_waiting_approvals_stay_a_warning_beside_a_mail_failure(tmp_path):
    svc = _service(tmp_path, mode="open")
    with svc._ctx.state() as s:
        s.execute(
            "INSERT INTO users (id, email, display_name, role, approval, created_at)"
            " VALUES ('usr_a', 'a@example.org', 'A', 'trader', 'pending',"
            " '2020-01-01T00:00:00+00:00')"
        )
    checks = {c.name: c for c in svc.signup_checks(email_available=False)}
    assert not checks["signup_email"].warning
    assert checks["signup_waiting"].warning and "48 hours" in checks["signup_waiting"].detail


def test_a_failed_extra_check_makes_the_report_unhealthy(tmp_path):
    """The view's ``healthy`` counts a failing non-warning extra check, so
    the CLI through the app exits 1 too."""
    from datetime import UTC, datetime

    from stonks.app.operations import HealthCheckView, HealthReportView, with_extra_checks
    from stonks.production.health import HealthConfig

    base = HealthReportView(
        healthy=True, checked_at=datetime.now(UTC), checks=[], thresholds=HealthConfig()
    )
    warn = HealthCheckView(name="w", ok=False, detail="x", warning=True)
    fail = HealthCheckView(name="f", ok=False, detail="x")
    assert with_extra_checks(base, [warn]).healthy
    assert not with_extra_checks(base, [warn, fail]).healthy
