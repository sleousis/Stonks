"""Open sign-up building blocks: settings, password screens and policy,
the email policy, captcha verifiers, link tokens, the account email queue
and the captcha-aware CSP."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from stonks.api.csp import console_policy
from stonks.auth.passwords import PasswordHasher, PasswordPolicy, PasswordPolicyError
from stonks.security import KeyRing, SecretBox, generate_key
from stonks.signup import mailer as mails
from stonks.signup.captcha import (
    PROVIDER_ORIGINS,
    NoCaptcha,
    TurnstileVerifier,
    build_verifier,
)
from stonks.signup.email_policy import DefaultEmailPolicy, EmailRejected
from stonks.signup.password_screen import (
    CommonPasswordList,
    ConfiguredScreen,
    HibpRangeScreen,
    context_words,
    is_context_password,
)
from stonks.signup.settings import SignupSettings
from stonks.signup.tokens import AccountTokens, LinkInvalid, LinkUsed
from stonks.store.state import SqliteState

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


# ---- settings ---------------------------------------------------------------------


def test_sign_up_never_grants_admin():
    with pytest.raises(ValidationError):
        SignupSettings(default_role="admin")  # type: ignore[arg-type]


def test_domains_are_normalized():
    s = SignupSettings(blocked_domains=[" Example.ORG ", "@spam.test"])
    assert s.blocked_domains == ["example.org", "spam.test"]
    assert set(s.versions) == {"terms", "privacy", "risk"}


# ---- passwords ---------------------------------------------------------------------


def test_the_bundled_list_catches_common_long_passwords():
    screen = CommonPasswordList()
    assert len(screen.words) > 50_000
    assert screen.is_compromised("passwordpassword")
    assert not screen.is_compromised("correct horse battery staple")


def test_hibp_matches_the_suffix_and_never_blocks_on_failure():
    digest = hashlib.sha1(b"hunter2hunter2", usedforsecurity=False).hexdigest().upper()
    seen = []

    def get(url: str) -> str:
        seen.append(url)
        return f"{digest[5:]}:42\r\nAAAA:0"

    assert HibpRangeScreen(get).is_compromised("hunter2hunter2")
    assert seen == [HibpRangeScreen.URL + digest[:5]]  # only the prefix leaves

    def down(url: str) -> str:
        raise OSError("offline")

    assert not HibpRangeScreen(down).is_compromised("hunter2hunter2")


def test_the_online_check_follows_its_setting():
    online = {"on": False}

    class Always(HibpRangeScreen):
        def is_compromised(self, password: str) -> bool:
            return True

    screen = ConfiguredScreen(lambda: online["on"], local=CommonPasswordList([]), remote=Always())
    assert not screen.is_compromised("anything long enough")
    online["on"] = True
    assert screen.is_compromised("anything long enough")


def test_context_words():
    words = context_words("jane.doe@example.com", "Jane Doe")
    assert {"jane", "doe", "janedoe", "stonks"} <= set(words)
    assert is_context_password("JaneDoe123456", words)
    assert is_context_password("stonks2026!!!!", words)
    assert not is_context_password("jane likes long walks", words)


def test_policy_codes_and_nfkc():
    policy = PasswordPolicy(CommonPasswordList(["passwordpassword"]))
    for password, code in [
        ("short", "password_too_short"),
        ("x" * 257, "password_too_long"),
        ("PasswordPassword", "password_common"),
    ]:
        with pytest.raises(PasswordPolicyError) as exc:
            policy.check(password, email=None, name=None)
        assert exc.value.code == code
    hasher = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    stored = hasher.hash("ｆｕｌｌｗｉｄｔｈ passphrase")  # full-width letters
    assert hasher.check(stored, "fullwidth passphrase") == "ok"


# ---- email policy ---------------------------------------------------------------


def _policy(**kw) -> DefaultEmailPolicy:
    s = SignupSettings(**kw)
    return DefaultEmailPolicy(lambda: s)


def test_email_policy_normalizes_and_refuses():
    assert _policy().check("  Ada@Example.COM ") == "ada@example.com"
    with pytest.raises(EmailRejected) as exc:
        _policy().check("nope")
    assert exc.value.code == "email_invalid"
    # Owner S7: disposable addresses are allowed unless an admin turns the block on.
    assert _policy().check("x@mailinator.com") == "x@mailinator.com"
    with pytest.raises(EmailRejected) as disp:
        _policy(disposable_email="block").check("x@mailinator.com")
    assert disp.value.code == "email_domain_blocked"


def test_allowed_domains_win():
    policy = _policy(allowed_domains=["corp.example"])
    assert policy.check("a@team.corp.example") == "a@team.corp.example"
    with pytest.raises(EmailRejected):
        policy.check("a@gmail.com")


# ---- captcha -------------------------------------------------------------------------


def test_no_captcha_passes():
    assert NoCaptcha().verify(None, None)


def test_site_verify_fails_closed():
    cls = TurnstileVerifier
    calls = []

    def ok(url, data):
        calls.append((url, dict(data)))
        return {"success": True}

    def down(url, data):
        raise OSError("down")

    assert cls("secret", http_post=ok).verify("tok", "1.2.3.4")
    assert calls[0][1] == {"secret": "secret", "response": "tok", "remoteip": "1.2.3.4"}
    assert not cls("secret", http_post=ok).verify(None, None)
    assert not cls("secret", http_post=down).verify("tok", None)


def test_a_provider_without_its_secret_refuses_every_check():
    verifier = build_verifier(SignupSettings(captcha="turnstile"), environ={})
    assert not verifier.verify("tok", None)
    built = build_verifier(
        SignupSettings(captcha="turnstile"),
        environ={"STONKS_CAPTCHA_SECRET": "s"},
        http_post=lambda u, d: {"success": True},
    )
    assert isinstance(built, TurnstileVerifier) and built.verify("tok", None)


def test_no_bot_check_that_shows_a_puzzle_can_be_turned_on():
    """REQ-QUAL-A11Y-7: hCaptcha can ask people to solve a picture puzzle."""
    with pytest.raises(ValueError, match="turnstile"):
        SignupSettings.model_validate({"captcha": "hcaptcha"})


def test_csp_allows_the_captcha_provider_only_when_on():
    def directives(policy: str) -> dict[str, list[str]]:
        parts = (d.split() for d in policy.split(";") if d.strip())
        return {p[0]: p[1:] for p in parts}

    origin = "https://challenges.cloudflare.com"
    strict = directives(console_policy())
    assert "frame-src" not in strict
    assert all(origin not in sources for sources in strict.values())
    loose = directives(console_policy(PROVIDER_ORIGINS["turnstile"]))
    assert origin in loose["frame-src"]
    assert "'self'" in loose["script-src"] and origin in loose["script-src"]


# ---- tokens and the email queue ----------------------------------------------------


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as st:
        st.migrate()
        st.execute(
            "INSERT INTO users (id, kind, email, display_name, role, timezone, created_at)"
            " VALUES ('usr_a', 'human', 'a@example.com', 'A', 'viewer', 'UTC', ?)",
            [NOW.isoformat()],
        )
        yield st


def test_tokens_are_hashed_single_use_and_replaced(state):
    clock = {"now": NOW}
    tokens = AccountTokens(state, clock=lambda: clock["now"])
    first = tokens.issue("usr_a", "verify_email", timedelta(hours=1))
    stored = state.sql("SELECT token_hash FROM account_tokens")[0]["token_hash"]
    assert first not in stored
    second = tokens.issue("usr_a", "verify_email", timedelta(hours=1))
    with pytest.raises(LinkInvalid):
        tokens.spend(first, "verify_email")  # replaced by the newer one
    with pytest.raises(LinkInvalid):
        tokens.spend(second, "reset_password")  # wrong purpose
    assert tokens.spend(second, "verify_email").user_id == "usr_a"
    with pytest.raises(LinkUsed):
        tokens.spend(second, "verify_email")
    third = tokens.issue("usr_a", "verify_email", timedelta(hours=1))
    clock["now"] = NOW + timedelta(hours=2)
    with pytest.raises(LinkInvalid):
        tokens.spend(third, "verify_email")


class _Result:
    def __init__(self, outcome: str, error: str | None = None) -> None:
        self.outcome = outcome
        self.error = error


class _Sender:
    def __init__(self, outcomes: list[str]) -> None:
        self.outcomes = outcomes
        self.sent: list[tuple[str, str, str]] = []

    def send_account_email(self, to: str, subject: str, body: str) -> _Result:
        self.sent.append((to, subject, body))
        return _Result(self.outcomes.pop(0), "boom")


def test_queued_emails_are_sealed_sent_and_scrubbed(state):
    box = SecretBox(KeyRing.parse(f"k1:{generate_key()}"))
    mailer = mails.QueuedMailer(
        smtp_configured=lambda: True,
        base_url=lambda: "https://stonks.example/",
        box=lambda: box,
        clock=lambda: NOW,
    )
    assert mailer.available and mailer.link("/login") == "https://stonks.example/login"
    email = mails.verify_email("Ada", mailer.link("/signup/verify#t=SECRET"), 48)
    mailer.queue(state, user_id="usr_a", to="a@example.com", email=email)
    row = state.sql("SELECT * FROM account_emails")[0]
    assert "SECRET" not in row["body_sealed"]

    sender = _Sender(["retry", "sent"])
    assert mails.deliver_account_emails(state, sender, box, now=NOW) == 1
    row = state.sql("SELECT * FROM account_emails")[0]
    assert row["status"] == "failed" and row["attempts"] == 1
    assert mails.deliver_account_emails(state, sender, box, now=NOW) == 0  # backing off
    later = NOW + timedelta(hours=1)
    assert mails.deliver_account_emails(state, sender, box, now=later) == 1
    row = state.sql("SELECT * FROM account_emails")[0]
    assert row["status"] == "sent" and row["to_address"] is None and row["body_sealed"] is None
    assert "SECRET" in sender.sent[-1][2]


def test_without_smtp_or_a_base_url_email_is_unavailable():
    box = SecretBox(KeyRing.parse(f"k1:{generate_key()}"))
    for smtp, base in [(False, "https://x.example"), (True, None), (True, "ftp://x")]:
        mailer = mails.QueuedMailer(
            smtp_configured=lambda smtp=smtp: smtp, base_url=lambda base=base: base, box=lambda: box
        )
        assert not mailer.available


# ---- IP keys and the proxy watch (security review M1) -----------------------------


def test_rate_key_cuts_ipv6_to_the_slash_64_and_keeps_ipv4():
    from stonks.signup.limits import rate_key

    assert rate_key("203.0.113.7") == "203.0.113.7"
    assert rate_key("2001:db8:1:2::1") == rate_key("2001:db8:1:2:ffff::9") == "2001:db8:1:2::/64"
    assert rate_key("2001:db8:1:3::1") != rate_key("2001:db8:1:2::1")
    assert rate_key("::ffff:203.0.113.7") == "203.0.113.7"
    assert rate_key(None) is None
    assert rate_key("testclient") == "testclient"


def test_the_proxy_watch_warns_about_an_untrusted_private_peer():
    from stonks.signup.limits import ProxyWatch

    watch = ProxyWatch()
    watch.note("127.0.0.1", ["127.0.0.1"])
    watch.note("8.8.4.4", ["127.0.0.1"])  # a public client: fine
    assert watch.warning() is None
    watch.note("172.18.0.5", ["127.0.0.1", "10.0.0.0/8"])
    warning = watch.warning()
    assert warning is not None and "172.18.0.5" in warning and "trusted_proxies" in warning
    trusted = ProxyWatch()
    trusted.note("172.18.0.5", ["172.18.0.0/16"])
    assert trusted.warning() is None
