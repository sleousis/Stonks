"""Sign-up matches the owner's decisions of 2026-12-06 (docs/requirements/decisions.md):
S1 traders at once, S5 the starting mode, S6 no per-person quotas, S7 no
sign-up rate limits, captcha or disposable-email block by default."""

from __future__ import annotations

from contextlib import contextmanager

import pytest

from stonks.quotas.settings import QUOTA_KINDS, QuotaSettings
from stonks.signup.service import SignupService
from stonks.signup.settings import SignupSettings, effective_mode
from stonks.store.state import SqliteState
from tests.fakes.signup import FakeCaptcha, FakeMailer
from tests.integration.auth.helpers import PASSWORD, Clock, make_service


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return path


@pytest.fixture
def mailer():
    return FakeMailer()


@pytest.fixture
def cfg():
    return SignupSettings()


@pytest.fixture
def svc(db, cfg, mailer):
    clock = Clock()

    @contextmanager
    def factory():
        with SqliteState(db) as state:
            yield state

    return SignupService(
        factory,
        auth=make_service(db, clock=clock),
        settings=lambda: cfg,
        mailer=mailer,
        captcha=lambda s: FakeCaptcha(),
        publish=lambda state, event: None,
        clock=clock,
    )


def _sign_up(svc, email, ip="10.0.0.1"):
    return svc.sign_up(
        email=email,
        display_name="Ada Lovelace",
        password=PASSWORD,
        accept_terms=True,
        accept_risk=True,
        ip=ip,
    )


def _roles(db):
    with SqliteState(db) as state:
        return [r["role"] for r in state.sql("SELECT role FROM users WHERE origin = 'self'")]


def test_a_new_account_is_a_trader_at_once(svc, db):
    """REQ-ACCT-REG-4, REQ-QUAL-OPEN-5, REQ-UNIV-OPEN-1 (Owner S1)."""
    assert SignupSettings().default_role == "trader"
    assert _sign_up(svc, "ada@example.com") == "check_email"
    assert _roles(db) == ["trader"]


def test_sign_up_has_no_rate_limits_captcha_or_disposable_block_by_default(svc, db):
    """REQ-ACCT-REG-11, REQ-ACCT-REG-12, REQ-QUAL-OPEN-8 to -10 (Owner S7)."""
    s = SignupSettings()
    assert s.captcha == "none"
    assert s.disposable_email == "allow"
    assert s.per_ip_per_hour is None and s.per_ip_per_day is None
    assert s.emails_per_address_per_hour is None and s.emails_per_address_per_day is None
    assert s.max_new_accounts_per_day is None
    # Thirty sign-ups from one address in a minute: all go through.
    for n in range(30):
        assert _sign_up(svc, f"p{n}@example.com") == "check_email"
    # A disposable-email domain is accepted.
    assert _sign_up(svc, "someone@mailinator.com") == "check_email"
    # Resend to one address many times is never refused.
    for _ in range(15):
        svc.resend("p1@example.com", ip="10.0.0.1")


def test_the_limits_stay_settings_an_admin_can_turn_on(svc, cfg):
    """The settings stay (S6, S7): an admin can still set a limit."""
    from stonks.app.errors import RateLimitedError

    cfg.per_ip_per_hour = 1
    _sign_up(svc, "a1@example.com")
    with pytest.raises(RateLimitedError):
        _sign_up(svc, "a2@example.com")


def test_there_are_no_per_person_quotas_by_default():
    """REQ-ACCT-REG-16, REQ-QUAL-OPEN-19 (Owner S6): every quota is unlimited."""
    q = QuotaSettings()
    assert all(q.limit(kind) is None for kind in QUOTA_KINDS)


@pytest.mark.parametrize(
    ("mode", "https", "email", "expected"),
    [
        (None, True, True, "open"),
        (None, False, True, "approval"),
        (None, True, False, "approval"),
        ("open", False, True, "approval"),
        ("open", True, True, "open"),
        ("approval", True, True, "approval"),
        ("closed", True, True, "closed"),
        ("closed", False, False, "closed"),
    ],
)
def test_the_mode_starts_open_only_when_https_and_email_work(mode, https, email, expected):
    """REQ-ACCT-REG-13, REQ-QUAL-OPEN-21 (Owner S5)."""
    assert effective_mode(mode, https=https, email=email) == expected


def test_an_unset_mode_is_open_over_https_with_email(svc, cfg, mailer):
    assert cfg.mode is None
    assert svc.config().mode == "open"


def test_an_unset_mode_is_approval_without_https(svc, db, cfg, mailer, monkeypatch):
    monkeypatch.setattr(type(mailer), "base_url", property(lambda self: "http://stonks.test"))
    assert svc.config().mode == "approval"
    assert _sign_up(svc, "ada@example.com") == "check_email"
    token = mailer.last("verify").token()
    assert svc.confirm_email(token) == "awaiting_approval"


def test_open_without_https_still_waits_for_an_admin(svc, cfg, mailer, monkeypatch):
    cfg.mode = "open"
    monkeypatch.setattr(type(mailer), "base_url", property(lambda self: "http://stonks.test"))
    assert svc.config().mode == "approval"
