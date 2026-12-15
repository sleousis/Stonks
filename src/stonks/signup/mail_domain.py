"""Whether mail from this server's address is set up to be believed
(REQ-QUAL-OPEN-26).

Account emails come from the configured sender (``STONKS_SMTP_FROM``). A
mailbox provider drops or marks them as spam when the sending domain does
not publish SPF, DKIM and DMARC. :func:`check_mail_domain` reads those three
DNS records. ``python -m stonks.notify mail-check`` prints the result, and
:class:`MailDomainWatch` gives it to the health report (``mail_domain``)
without a page ever waiting for DNS.

DKIM records sit under a selector that only the mail provider knows. Set it
in ``STONKS_SMTP_DKIM_SELECTOR``. Without it the usual ones are tried.

:data:`TxtLookup` is the seam over the DNS library (dnspython).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.utils import parseaddr
from typing import Literal

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.logging import get_logger

_log = get_logger("stonks.signup.mail_domain")

#: The TXT records of one name, each joined to one string. An empty list
#: when the name has none. Raises :class:`LookupFailed` when DNS gave no answer.
TxtLookup = Callable[[str], list[str]]
Found = Literal["ok", "missing", "unknown"]

#: Selectors the common mail providers use, tried when none is configured.
COMMON_SELECTORS = (
    "google",
    "selector1",
    "selector2",
    "default",
    "dkim",
    "mail",
    "k1",
    "k2",
    "k3",
    "s1",
    "s2",
    "fm1",
    "protonmail",
    "20230601",
)
DNS_TIMEOUT_SECONDS = 3.0
#: How long a result is shown before it is read again.
REFRESH_AFTER = timedelta(hours=6)


class LookupFailed(RuntimeError):
    """DNS gave no answer, so nothing is known about the record."""


@dataclass(frozen=True)
class MailDomainReport:
    domain: str
    spf: Found
    dkim: Found
    dmarc: Found

    @property
    def missing(self) -> list[str]:
        found = {"SPF": self.spf, "DKIM": self.dkim, "DMARC": self.dmarc}
        return [name for name, state in found.items() if state == "missing"]

    @property
    def unknown(self) -> list[str]:
        found = {"SPF": self.spf, "DKIM": self.dkim, "DMARC": self.dmarc}
        return [name for name, state in found.items() if state == "unknown"]

    @property
    def ok(self) -> bool:
        return not self.missing

    def sentence(self) -> str:
        if self.missing:
            text = (
                f"{self.domain} has no {' or '.join(self.missing)} record, so account emails may"
                " land in spam or be refused"
            )
            if self.dkim == "missing":
                text += ". If DKIM is set up, put its selector in STONKS_SMTP_DKIM_SELECTOR"
            return text
        if self.unknown:
            return f"could not read {', '.join(self.unknown)} of {self.domain} in DNS just now"
        return f"{self.domain} has SPF, DKIM and DMARC"


def sender_domain(sender: str | None) -> str | None:
    """``example.com`` of ``Stonks <mail@example.com>``."""
    address = parseaddr(sender or "")[1]
    _, at, domain = address.rpartition("@")
    domain = domain.strip().rstrip(".").lower()
    return domain if at and "." in domain else None


def check_mail_domain(
    domain: str, *, selector: str | None = None, lookup: TxtLookup | None = None
) -> MailDomainReport:
    ask = lookup or dns_txt
    selectors = [selector] if selector else list(COMMON_SELECTORS)
    parts = domain.split(".")
    # DMARC may sit on a parent domain (RFC 7489, 6.6.3).
    parents = [".".join(parts[i:]) for i in range(len(parts) - 1)]
    return MailDomainReport(
        domain=domain,
        spf=_find(ask, [domain], lambda r: r.lower().split(" ", 1)[0] == "v=spf1"),
        dkim=_find(ask, [f"{s}._domainkey.{domain}" for s in selectors], _is_dkim),
        dmarc=_find(
            ask,
            [f"_dmarc.{name}" for name in parents],
            lambda r: r.replace(" ", "").lower().startswith("v=dmarc1"),
        ),
    )


def _is_dkim(record: str) -> bool:
    """A DKIM key. An empty ``p=`` is a key its owner took back."""
    tags = {
        k.strip().lower(): v.strip()
        for k, sep, v in (part.partition("=") for part in record.split(";"))
        if sep
    }
    return bool(tags.get("p")) and tags.get("v", "DKIM1").upper() == "DKIM1"


def _find(ask: TxtLookup, names: Iterable[str], match: Callable[[str], bool]) -> Found:
    failed = False
    for name in names:
        try:
            if any(match(record.strip()) for record in ask(name)):
                return "ok"
        except LookupFailed:
            failed = True
    return "unknown" if failed else "missing"


def dns_txt(name: str) -> list[str]:
    """TXT records through the machine's own resolver."""
    import dns.exception
    import dns.resolver

    try:
        answer = dns.resolver.resolve(name, "TXT", lifetime=DNS_TIMEOUT_SECONDS)
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return []
    except (dns.exception.DNSException, OSError) as exc:
        raise LookupFailed(type(exc).__name__) from exc
    return [b"".join(r.strings).decode("utf-8", "replace") for r in answer]


class MailDomainWatch:
    """The last result for the configured sender. :meth:`latest` answers at
    once and reads DNS again in the background when the result is old."""

    def __init__(self, *, lookup: TxtLookup | None = None, clock: Clock = SYSTEM_CLOCK) -> None:
        self._lookup = lookup
        self._clock = clock
        self._lock = threading.Lock()
        self._report: MailDomainReport | None = None
        self._key: tuple[str, str | None] | None = None
        self._read_at: datetime | None = None
        self._thread: threading.Thread | None = None

    def latest(self, domain: str, selector: str | None = None) -> MailDomainReport | None:
        """``None`` while the first read runs."""
        key = (domain, selector)
        with self._lock:
            if self._key != key:
                self._key, self._report, self._read_at = key, None, None
            old = self._read_at is None or self._clock.now() - self._read_at >= REFRESH_AFTER
            if old and (self._thread is None or not self._thread.is_alive()):
                self._thread = threading.Thread(
                    target=self._read, args=key, name="stonks-mail-domain", daemon=True
                )
                self._thread.start()
            return self._report

    def wait(self, timeout: float) -> None:
        """Wait for a read in progress (tests)."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def _read(self, domain: str, selector: str | None) -> None:
        try:
            report = check_mail_domain(domain, selector=selector, lookup=self._lookup)
        except Exception as exc:  # a health line never breaks on DNS
            _log.warning("mail_domain.check_failed", error_type=type(exc).__name__)
            return
        with self._lock:
            if self._key == (domain, selector):
                self._report, self._read_at = report, self._clock.now()


#: The process's one watch, read by the health report.
MAIL_DOMAIN_WATCH = MailDomainWatch()
