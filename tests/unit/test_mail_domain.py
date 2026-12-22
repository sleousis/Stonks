"""The sender's SPF, DKIM and DMARC records (REQ-QUAL-OPEN-26). No network:
the lookup is a dict."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from stonks.app.operations import OperationsService
from stonks.signup.mail_domain import (
    LookupFailed,
    MailDomainWatch,
    check_mail_domain,
    sender_domain,
)

GOOD = {
    "example.com": ["other=1", "v=spf1 include:_spf.example.net ~all"],
    "google._domainkey.example.com": ["v=DKIM1; k=rsa; p=MIGf"],
    "_dmarc.example.com": ["v=DMARC1; p=quarantine"],
}


def _lookup(records):
    return lambda name: records.get(name, [])


@pytest.mark.parametrize(
    ("sender", "domain"),
    [
        ("Stonks <mail@Example.com>", "example.com"),
        ("mail@example.com", "example.com"),
        ("mail@localhost", None),
        ("nonsense", None),
        (None, None),
    ],
)
def test_the_domain_comes_from_the_sender(sender, domain):
    assert sender_domain(sender) == domain


def test_a_domain_with_all_three_records_is_ok():
    report = check_mail_domain("example.com", lookup=_lookup(GOOD))
    assert (report.spf, report.dkim, report.dmarc) == ("ok", "ok", "ok") and report.ok


@pytest.mark.parametrize(
    ("gone", "name"),
    [
        ("example.com", "SPF"),
        ("google._domainkey.example.com", "DKIM"),
        ("_dmarc.example.com", "DMARC"),
    ],
)
def test_a_missing_record_is_named(gone, name):
    records = {k: v for k, v in GOOD.items() if k != gone}
    report = check_mail_domain("example.com", lookup=_lookup(records))
    assert report.missing == [name] and not report.ok
    assert name in report.sentence()


def test_a_configured_selector_is_the_only_one_asked():
    asked = []

    def lookup(name):
        asked.append(name)
        return GOOD.get(name, [])

    report = check_mail_domain("example.com", selector="mine", lookup=lookup)
    assert report.dkim == "missing"
    assert [n for n in asked if "_domainkey" in n] == ["mine._domainkey.example.com"]


def test_a_withdrawn_key_does_not_count():
    records = {**GOOD, "google._domainkey.example.com": ["v=DKIM1; p="]}
    assert check_mail_domain("example.com", lookup=_lookup(records)).dkim == "missing"


def test_dmarc_of_the_parent_domain_covers_a_subdomain():
    records = {**GOOD, "mail.example.com": ["v=spf1 -all"]}
    report = check_mail_domain("mail.example.com", lookup=_lookup(records))
    assert report.dmarc == "ok" and report.spf == "ok"


def test_dns_that_does_not_answer_never_warns():
    def lookup(name):
        raise LookupFailed("Timeout")

    report = check_mail_domain("example.com", lookup=lookup)
    assert report.ok and report.unknown == ["SPF", "DKIM", "DMARC"]


def test_the_watch_never_waits_for_dns():
    gate = threading.Event()

    def lookup(name):
        gate.wait(5)
        return GOOD.get(name, [])

    watch = MailDomainWatch(lookup=lookup)
    assert watch.latest("example.com") is None
    gate.set()
    watch.wait(5)
    report = watch.latest("example.com")
    assert report is not None and report.ok


def _checks(watch):
    return OperationsService(SimpleNamespace()).mail_domain_checks(watch=watch)  # type: ignore[arg-type]


def test_the_health_report_warns_and_stays_healthy(monkeypatch):
    monkeypatch.setenv("STONKS_SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("STONKS_SMTP_FROM", "Stonks <mail@example.com>")
    watch = MailDomainWatch(lookup=_lookup({}))
    [first] = _checks(watch)
    assert first.ok
    watch.wait(5)
    [check] = _checks(watch)
    assert check.name == "mail_domain" and not check.ok and check.warning
    assert "SPF or DKIM or DMARC" in check.detail


def test_no_check_without_a_mail_server(monkeypatch):
    monkeypatch.delenv("STONKS_SMTP_HOST", raising=False)
    monkeypatch.delenv("STONKS_SMTP_FROM", raising=False)
    assert _checks(MailDomainWatch(lookup=_lookup({}))) == []
