"""Email channel over SMTP (optional fallback in v1). Hermetic: a fake
``smtplib`` client records what would be sent."""

from __future__ import annotations

import smtplib
from urllib.parse import parse_qs, urlsplit

import pytest

from stonks.notify.events import Message
from stonks.notify.settings import NotifySettings, OutboxSettings, SmtpSettings
from stonks.notify.smtp import EmailChannel
from stonks.notify.unsubscribe import UnsubscribeLinks
from stonks.security import KeyRing, SecretBox

PASSWORD = "smtp-pw-SECRET"


def _settings(**kw) -> SmtpSettings:
    base = {
        "host": "smtp.example.com",
        "port": 587,
        "username": "stonks",
        "password": PASSWORD,
        "sender": "Stonks <stonks@example.com>",
    }
    base.update(kw)
    return SmtpSettings(**base)


def _message(**kw) -> Message:
    base = {
        "notification_id": 3,
        "user_id": "usr_a",
        "category": "risk",
        "level": "error",
        "urgency": "high",
        "title": "Trading halted",
        "body": "Drawdown limit hit",
        "deep_link": "/risk",
        "dedupe_key": None,
        "ttl_seconds": 86400,
    }
    base.update(kw)
    return Message(**base)


class FakeSMTP:
    instances: list[FakeSMTP] = []
    fail_with: Exception | None = None
    alive = True

    def __init__(self, host, port, timeout=None, **kw):
        self.host, self.port, self.timeout = host, port, timeout
        self.kw = kw
        self.calls: list[str] = []
        self.sent = []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.calls.append("quit")

    def noop(self):
        self.calls.append("noop")
        return (250, b"ok") if self.alive else (421, b"bye")

    def starttls(self, context=None):
        self.calls.append("starttls")

    def login(self, user, password):
        self.calls.append(f"login:{user}")
        assert password == PASSWORD

    def send_message(self, msg):
        if FakeSMTP.fail_with:
            raise FakeSMTP.fail_with
        self.sent.append(msg)


@pytest.fixture(autouse=True)
def _reset():
    FakeSMTP.instances = []
    FakeSMTP.fail_with = None


def _channel(**kw) -> EmailChannel:
    return EmailChannel(
        _settings(**kw), base_url="https://stonks.example.com", smtp_factory=FakeSMTP
    )


def test_unconfigured_is_off():
    assert EmailChannel.from_settings(NotifySettings()) is None
    s = NotifySettings(smtp=_settings(), outbox=OutboxSettings())
    assert EmailChannel.from_settings(s) is not None


def test_sends_a_minimal_plain_text_mail_with_an_absolute_link():
    result = _channel().send(_message(), "alice@example.com")
    assert result.outcome == "sent"
    [smtp] = FakeSMTP.instances
    assert smtp.calls[:2] == ["starttls", "login:stonks"]
    [msg] = smtp.sent
    assert msg["To"] == "alice@example.com"
    assert msg["From"] == "Stonks <stonks@example.com>"
    assert msg["Subject"] == "[Stonks] Trading halted"
    text = msg.get_content()
    assert "Drawdown limit hit" in text
    assert "https://stonks.example.com/risk" in text


def test_ssl_mode_uses_the_ssl_client(monkeypatch):
    used = {}

    class FakeSSL(FakeSMTP):
        def __init__(self, *a, **kw):
            used["ssl"] = True
            super().__init__(*a, **kw)

    ch = EmailChannel(
        _settings(security="ssl", port=465), smtp_factory=FakeSMTP, ssl_factory=FakeSSL
    )
    assert ch.send(_message(), "a@example.com").outcome == "sent"
    assert used == {"ssl": True}
    assert "starttls" not in FakeSMTP.instances[0].calls


def test_header_injection_is_impossible():
    ch = _channel()
    ch.send(_message(title="hi\r\nBcc: victim@example.com"), "a@example.com")
    msg = FakeSMTP.instances[0].sent[0]
    assert msg["Bcc"] is None
    assert "\n" not in msg["Subject"]


def test_bad_recipient_is_dead():
    assert _channel().send(_message(), "not-an-email\r\nBcc: x@y").outcome == "dead"


@pytest.mark.parametrize(
    ("exc", "outcome"),
    [
        (smtplib.SMTPServerDisconnected("gone"), "retry"),
        (smtplib.SMTPResponseException(451, b"try later"), "retry"),
        (smtplib.SMTPResponseException(550, b"no such user"), "dead"),
        (smtplib.SMTPRecipientsRefused({"a@example.com": (550, b"no")}), "dead"),
        (OSError("connection refused"), "retry"),
        (smtplib.SMTPAuthenticationError(535, f"bad {PASSWORD}".encode()), "retry"),
    ],
)
def test_error_classification_and_redaction(exc, outcome):
    FakeSMTP.fail_with = exc
    result = _channel().send(_message(), "a@example.com")
    assert result.outcome == outcome
    assert PASSWORD not in (result.error or "")


@pytest.mark.parametrize(
    "exc",
    [
        smtplib.SMTPRecipientsRefused({"alice@example.com": (550, b"no such user")}),
        smtplib.SMTPResponseException(550, b"5.1.1 <alice@example.com>: user unknown"),
        smtplib.SMTPResponseException(451, b"4.2.0 <alice@example.com> greylisted"),
        OSError("refused sending to alice@example.com"),
    ],
)
def test_errors_never_carry_the_recipient_address(exc):
    # Logs and last_error carry user ids, never email addresses.
    FakeSMTP.fail_with = exc
    result = _channel().send(_message(), "alice@example.com")
    assert result.outcome != "sent"
    assert "alice@example.com" not in (result.error or "")


def test_target_is_the_users_email(tmp_path):
    from stonks.accounts import Role, UserRepository
    from stonks.store.state import SqliteState

    with SqliteState(tmp_path / "s.sqlite") as state:
        state.migrate()
        repo = UserRepository(state)
        a = repo.create(display_name="A", role=Role.TRADER, actor="t", email="a@example.com")
        b = repo.create(display_name="B", role=Role.TRADER, actor="t")
        ch = _channel()
        assert ch.targets(state, a.id) == [""]
        assert ch.resolve(state, a.id, "") == "a@example.com"
        assert ch.targets(state, b.id) == []


def _unsubscribe(base: str) -> UnsubscribeLinks:
    return UnsubscribeLinks(SecretBox(KeyRing([("k1", b"k" * 32)])), base)


def test_alert_mail_carries_one_click_unsubscribe_headers():
    """REQ-NOTIF-MAIL-3, RFC 8058. The address stays on one line, unencoded."""
    links = _unsubscribe("https://stonks.example")
    channel = EmailChannel(_settings(), unsubscribe=links, smtp_factory=FakeSMTP)
    mail = channel._compose(_message(category="signal"), "a@example.com")
    raw = mail.as_bytes().decode()
    (line,) = [x for x in raw.splitlines() if x.startswith("List-Unsubscribe:")]
    url = line.removeprefix("List-Unsubscribe: <").removesuffix(">")
    assert url.startswith("https://stonks.example/api/notifications/unsubscribe?token=")
    assert "List-Unsubscribe-Post: List-Unsubscribe=One-Click" in raw.splitlines()
    token = parse_qs(urlsplit(url).query)["token"][0]
    assert links.read(token) == ("usr_a", ("signal",))


def test_a_morning_digest_unsubscribes_what_it_holds():
    links = _unsubscribe("https://stonks.example")
    channel = EmailChannel(_settings(), unsubscribe=links, smtp_factory=FakeSMTP)
    digest = Message.digest("usr_a", 2, 60, ("order", "signal"))
    mail = channel._compose(digest, "a@example.com")
    token = parse_qs(urlsplit(mail["List-Unsubscribe"].strip("<>")).query)["token"][0]
    assert links.read(token) == ("usr_a", ("order", "signal"))


def test_no_unsubscribe_header_without_an_https_address():
    for links in (None, _unsubscribe("http://stonks.example")):
        channel = EmailChannel(_settings(), unsubscribe=links, smtp_factory=FakeSMTP)
        assert channel._compose(_message(), "a@example.com")["List-Unsubscribe"] is None


def test_the_link_names_the_feed_row_it_opens():
    """REQ-NOTIF-FEED-11."""
    channel = EmailChannel(_settings(), base_url="https://s.example", smtp_factory=FakeSMTP)
    mail = channel._compose(_message(alert_id=7), "a@example.com")
    assert "Open: https://s.example/risk?notice=7" in mail.get_content()


# ---- internationalised addresses (REQ-QUAL-I18N-8) ----------------------------


def test_an_internationalised_domain_goes_out_in_its_ascii_form():
    ch = _channel()
    assert ch.send(_message(), "anna@bücher.de").outcome == "sent"
    assert ch.send_account_email("anna@bücher.de", "Confirm", "body").outcome == "sent"
    for smtp in FakeSMTP.instances:
        [msg] = smtp.sent
        assert msg["To"] == "anna@xn--bcher-kva.de"


def test_a_non_ascii_mailbox_name_goes_out_as_utf8_mail():
    ch = _channel()
    assert ch.send(_message(), "χρήστης@παράδειγμα.ελ").outcome == "sent"
    assert ch.send_account_email("zoë@example.com", "Confirm", "body").outcome == "sent"
    first, second = (smtp.sent[0] for smtp in FakeSMTP.instances)
    assert first["To"] == "χρήστης@παράδειγμα.ελ" and first.policy.utf8
    assert second["To"] == "zoë@example.com" and second.policy.utf8


def test_a_server_without_utf8_mail_is_a_plain_dead_letter():
    FakeSMTP.fail_with = smtplib.SMTPNotSupportedError("SMTPUTF8 not supported by server")
    result = _channel().send(_message(), "zoë@example.com")
    assert result.outcome == "dead"
    assert "zoë" not in (result.error or "")


def test_a_server_without_starttls_is_tried_again(monkeypatch):
    """The same smtplib error as a server without UTF-8 mail, but a setting
    to fix: the email is not given up."""

    def no_starttls(self, **kwargs):
        raise smtplib.SMTPNotSupportedError("STARTTLS extension not supported by server.")

    monkeypatch.setattr(FakeSMTP, "starttls", no_starttls)
    for address in ("a@example.com", "zoë@example.com"):
        assert _channel().send(_message(), address).outcome == "retry"


def test_account_emails_of_one_pass_share_a_connection():
    with _channel().account_mail() as mail:
        assert FakeSMTP.instances == []  # nothing to send, nothing opened
        for i in range(3):
            assert mail.send_account_email(f"p{i}@example.com", "Hi", "body").outcome == "sent"
        assert mail.send_account_email("not an address", "Hi", "body").outcome == "dead"
    [client] = FakeSMTP.instances
    assert len(client.sent) == 3 and client.calls.count("starttls") == 1
    assert client.calls[-1] == "quit"


def test_a_connection_the_server_closed_is_opened_again():
    with _channel().account_mail() as mail:
        mail.send_account_email("a@example.com", "Hi", "body")
        FakeSMTP.instances[0].alive = False
        assert mail.send_account_email("b@example.com", "Hi", "body").outcome == "sent"
    first, second = FakeSMTP.instances
    assert len(first.sent) == len(second.sent) == 1


@pytest.mark.parametrize(
    ("exc", "down"),
    [
        (smtplib.SMTPServerDisconnected("gone"), True),
        (TimeoutError("timed out"), True),
        (smtplib.SMTPAuthenticationError(535, b"no"), True),
        (smtplib.SMTPResponseException(421, b"too busy"), True),
        (smtplib.SMTPResponseException(451, b"try later"), False),
        (smtplib.SMTPRecipientsRefused({"a@example.com": (550, b"no")}), False),
    ],
)
def test_a_fault_of_the_server_is_told_from_one_of_the_message(exc, down):
    FakeSMTP.fail_with = exc
    result = _channel().send_account_email("a@example.com", "Hi", "body")
    assert result.server_down is down
