"""Abuse limits for the public account routes (REQ-ACCT-SIGNUP-20).

- Sign-up attempts per client IP, per hour and per day.
- Account emails (confirm, already registered, reset) per address, per
  hour and per day. The address is stored only as a SHA-256.
- A daily cap on new self-service accounts: past it, new accounts wait for
  an admin instead of being refused.

Every limit is off by default (Owner S7: a family install reached over
Tailscale). A ``None`` setting skips its window; attempts are still
recorded, so turning a limit on counts from the past hour at once.

``client_ip`` already applies ``X-Forwarded-For`` from trusted proxies
only, so a client can't spoof its way around the IP limits. An IPv6 client
usually owns a whole /64, so the limits key on that network
(:func:`rate_key`), not the full address.

Checking a limit and recording the attempt happen in one ``BEGIN
IMMEDIATE`` transaction (:meth:`SignupLimits.reserve`), so a parallel burst
is serialized and each request counts the others (as ``AuthService._reserve``
does for sign-in).
"""

from __future__ import annotations

import hashlib
import ipaddress
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Literal

from stonks.app.errors import RateLimitedError
from stonks.signup.settings import SignupSettings
from stonks.store.state import SqliteState

AttemptKind = Literal["signup", "email_send", "reset_request"]
Clock = Callable[[], datetime]


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def email_hash(email: str) -> str:
    return hashlib.sha256(email.encode("utf-8")).hexdigest()


def rate_key(ip: str | None) -> str | None:
    """The key an IP limit counts under: IPv4 as is, IPv6 cut to its /64
    (one subscriber's network). Anything unparseable stays as given."""
    if not ip:
        return None
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


def next_utc_midnight(now: datetime) -> datetime:
    day = now.astimezone(UTC).date() + timedelta(days=1)
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


class SignupLimits:
    def __init__(self, state: SqliteState, settings: SignupSettings, clock: Clock) -> None:
        self._state = state
        self._s = settings
        self._clock = clock

    def _now(self) -> datetime:
        return self._clock().astimezone(UTC)

    def _check(
        self,
        column: str,
        value: str,
        kinds: tuple[str, ...],
        limits: tuple[tuple[timedelta, int | None], ...],
    ) -> None:
        now = self._now()
        marks = ", ".join("?" for _ in kinds)
        for window, limit in limits:
            if limit is None:
                continue
            since = now - window
            rows = self._state.sql(
                f"SELECT created_at FROM signup_attempts WHERE kind IN ({marks})"
                f" AND {column} = ? AND created_at > ? ORDER BY created_at",
                [*kinds, value, _iso(since)],
            )
            if len(rows) >= limit:
                oldest = datetime.fromisoformat(rows[-limit]["created_at"])
                wait = int((oldest + window - now).total_seconds()) + 1
                raise RateLimitedError("too many tries; try again later", retry_after=max(1, wait))

    def check_ip(self, ip: str | None, kind: AttemptKind = "signup") -> None:
        """429 ``rate_limited`` when this IP made too many attempts."""
        key = rate_key(ip)
        if not key:
            return
        self._check(
            "ip",
            key,
            (kind,),
            (
                (timedelta(hours=1), self._s.per_ip_per_hour),
                (timedelta(days=1), self._s.per_ip_per_day),
            ),
        )

    def reserve(self, ip: str | None, kind: AttemptKind = "signup") -> None:
        """Check the IP limit and record this attempt in one ``BEGIN
        IMMEDIATE`` transaction (429 ``rate_limited`` past the limit)."""
        with self._state.transaction():
            self.check_ip(ip, kind)
            self.record(kind, ip=ip)

    def address_allows(self, email: str) -> bool:
        """False when this address got too many account emails lately.
        The caller then sends nothing but answers as usual (enumeration)."""
        try:
            self._check(
                "email_hash",
                email_hash(email),
                ("email_send",),
                (
                    (timedelta(hours=1), self._s.emails_per_address_per_hour),
                    (timedelta(days=1), self._s.emails_per_address_per_day),
                ),
            )
        except RateLimitedError:
            return False
        return True

    def record(self, kind: AttemptKind, *, email: str | None = None, ip: str | None = None) -> None:
        self._state.execute(
            "INSERT INTO signup_attempts (kind, email_hash, ip, created_at) VALUES (?, ?, ?, ?)",
            [kind, email_hash(email) if email else None, rate_key(ip), _iso(self._now())],
        )

    def new_accounts_today(self) -> int:
        day = self._now().date().isoformat()
        row = self._state.sql(
            "SELECT COUNT(*) AS n FROM users WHERE origin = 'self' AND created_at >= ?",
            [day],
        )
        return int(row[0]["n"])

    def over_daily_cap(self) -> bool:
        cap = self._s.max_new_accounts_per_day
        return cap is not None and self.new_accounts_today() >= cap


class ProxyWatch:
    """Notices sign-up traffic that seems to come through a proxy Stonks
    doesn't trust: a private, non-loopback peer outside
    ``api.trusted_proxies``. Behind such a proxy every client shares the
    proxy's address, so one IP limit would hold the whole internet. Health
    shows :meth:`warning` (``signup_email``); it never blocks anything. A
    person on the same LAN as a home install trips it too, which is why it
    is a warning that says "if"."""

    def __init__(self) -> None:
        self._peer: str | None = None

    def note(self, ip: str | None, trusted: list[str]) -> None:
        if not ip:
            return
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return
        if addr.is_loopback or not addr.is_private:
            return
        for item in trusted:
            try:
                if addr in ipaddress.ip_network(item, strict=False):
                    return
            except ValueError:
                continue
        self._peer = str(addr)

    def warning(self) -> str | None:
        if self._peer is None:
            return None
        return (
            f"sign-up requests came from {self._peer}, a private address not in"
            " api.trusted_proxies; if Stonks runs behind a reverse proxy, add the proxy's"
            " address there, or every client shares one sign-up limit"
        )


#: The process-wide watch the public account routes feed.
PROXY_WATCH = ProxyWatch()
