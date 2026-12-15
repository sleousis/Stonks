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
    [check] = _service(tmp_path, mode="open").signup_checks(email_available=False)
    assert not check.ok and check.warning
    assert "can't send email" in check.detail and "captcha" not in check.detail
