"""One key per client network in every sign-in limit (IPv6 by its /64)."""

from __future__ import annotations

import pytest

from stonks.auth import InvalidCredentials, TooManyAttempts, lockout
from stonks.auth.client_key import rate_key
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import PASSWORD
from tests.integration.auth.test_admin_help import (  # noqa: F401 - fixtures
    PAT,
    clock,
    db,
    pat,
    sent,
    svc,
)

NET = "2001:db8:1:2::/64"


@pytest.mark.parametrize(
    ("ip", "key"),
    [
        ("203.0.113.9", "203.0.113.9"),
        ("2001:db8:1:2:3:4:5:6", NET),
        ("2001:db8:1:2::9", NET),
        (NET, NET),  # a stored key stays itself
        ("::ffff:203.0.113.9", "203.0.113.9"),
        ("testclient", "testclient"),
        ("", None),
        (None, None),
    ],
)
def test_the_key_of_an_address(ip, key):
    assert rate_key(ip) == key


def test_sign_in_limits_count_a_network(db, svc, pat):  # noqa: F811
    for n in range(svc.settings.max_failures):
        with pytest.raises(InvalidCredentials):
            svc.login(f"user{n}@example.com", "wrong password", ip=f"2001:db8:1:2::{n + 1:x}")
    with pytest.raises(TooManyAttempts):
        svc.login(PAT, PASSWORD, ip="2001:db8:1:2:ffff::1")
    assert svc.login(PAT, PASSWORD, ip="2001:db8:1:3::1").user.id == pat
    with SqliteState(db) as state:
        for table in ("login_attempts", "login_refusals"):
            stored = {r["ip"] for r in state.sql(f"SELECT ip FROM {table}")}
            assert NET in stored and not any(ip.startswith("2001:db8:1:2::1") for ip in stored)


def test_token_limits_count_a_network(db, svc, clock):  # noqa: F811
    for n in range(svc.settings.max_failures):
        svc._count_failed_token(f"2001:db8:1:2::{n + 1:x}")
    with SqliteState(db) as state:
        assert (
            lockout.token_locked_for(state, svc.settings, clock(), ip="2001:db8:1:2:9::")
            is not None
        )
        assert lockout.token_locked_for(state, svc.settings, clock(), ip="2001:db8:1:3::1") is None
