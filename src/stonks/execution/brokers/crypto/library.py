"""The only door to the exchange library, CCXT (REQ-LEAD-COIN-6).

No other module imports ``ccxt``, and none of its types leave this one.
What this door adds:

- **An allow-list.** Every request passes :meth:`LibraryClient._sign`. An
  endpoint the profile does not list is refused before it is signed, so no
  code path can withdraw, transfer or borrow. An order carries only the
  profile's order fields.
- **No tags.** The library adds a broker or referral tag to the orders of
  many exchanges (its OKX class sends one by default). The tag settings are
  removed, a tag field on an order is dropped, and a header the profile does
  not list is removed from a signed request.
- **No secrets in a log.** The library logs each request with its key and
  signature at debug level, and chains the failed request to its errors.
  Here it gets a logger that writes nowhere, its record of the last request
  is wiped after every call, and an error is rebuilt from a fixed sentence
  and the exchange's own error code, with nothing chained to it.

The library is large (all exchanges in one package), so it is imported when
the first connection opens, not when Stonks starts. Its version is pinned in
``pyproject.toml``: read its changes before a new one.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Any, cast

from stonks.connections.base import (
    ConnectionsError,
    ProviderAuthError,
    ProviderError,
    ProviderUnavailable,
    RateLimited,
)
from stonks.ingest.redact import redact_secrets

if TYPE_CHECKING:
    from stonks.connections.ratelimit import RateLimiter
    from stonks.execution.brokers.crypto.profiles.base import ExchangeProfile

#: Order fields and settings that name a partner who earns from the order.
TAG_FIELDS = frozenset(
    {
        "tag",
        "ordertag",
        "channel",
        "channelid",
        "source",
        "partner",
        "partnerid",
        "referer",
        "referral",
        "referralcode",
        "affiliate",
        "affiliateid",
        "broker",
        "brokerid",
        "broker_id",
    }
)
_TAG_SETTINGS = ("broker", "partner", "referr", "affiliat")
#: How long one exchange's list of markets is reused by later connections.
_MARKETS_TTL_SECONDS = 3600.0

_markets_lock = threading.Lock()
_markets: dict[str, tuple[float, Any, Any]] = {}


class _KeyTurn:
    """One turn at a time for one key, over every client of this process: an
    exchange refuses a request number that is not above the last one."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self._last = 0

    def number(self, wanted: int) -> int:
        with self.lock:
            self._last = max(wanted, self._last + 1)
            return self._last


_turns_lock = threading.Lock()
_turns: dict[str, _KeyTurn] = {}


def _turn_of(profile: str, keys: Mapping[str, str]) -> _KeyTurn:
    """The turn of one key, found by a digest: no key is kept here."""
    text = "\0".join([profile, *(f"{name}={keys[name]}" for name in sorted(keys))])
    digest = hashlib.sha256(text.encode()).hexdigest()
    with _turns_lock:
        return _turns.setdefault(digest, _KeyTurn())


class OutcomeUnknown(ProviderUnavailable):
    """An order or a cancel got no clear answer: it may have gone out."""


class MarketPaused(ProviderUnavailable):
    """The exchange answered that it takes no such order in this market
    now. Nothing was placed."""


class EndpointRefused(ProviderError):
    """Stonks asked for an endpoint or an order field the exchange's
    profile does not list. Nothing was sent."""


def reset_markets() -> None:
    """Forget the shared market lists (tests)."""
    with _markets_lock:
        _markets.clear()


class LibraryClient:
    """One person's key at one exchange. Safe to share between threads: one
    request of a key goes out at a time, so its request numbers stay in
    order even when a check and an order use the same key."""

    def __init__(
        self,
        profile: ExchangeProfile,
        keys: Mapping[str, str],
        *,
        timeout_seconds: float = 20.0,
        transport: Any = None,
        limiter: RateLimiter | None = None,
        connection_key: str = "",
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """``keys`` maps the profile's key fields to their values.
        ``transport`` is a ``requests`` adapter that answers in place of the
        network (tests)."""
        self.profile = profile
        self._secrets = tuple(v for v in keys.values() if v)
        self._limiter = limiter
        self._connection_key = connection_key
        self._clock = clock
        turn = _turn_of(profile.name, keys)
        self._lock = turn.lock
        self._shared_markets = transport is None
        #: Set while a request may only be a check (:meth:`check_only`).
        self._checking = False
        self._x = _build(profile, keys, timeout_seconds, transport)
        # the library counts per client, and two clients may share a key
        self._x.incrementing_nonce = lambda: turn.number(int(self._x.nonce()))
        self._library_sign = self._x.sign
        self._x.sign = self._sign

    def __repr__(self) -> str:
        return f"LibraryClient(exchange={self.profile.name!r})"

    # ---- calls -----------------------------------------------------------------------

    def read(self, op: str, method: str, *args: Any, **kwargs: Any) -> Any:
        """A call that changes nothing at the exchange."""
        return self._call(op, method, args, kwargs, write=False)

    def write(self, op: str, method: str, *args: Any, **kwargs: Any) -> Any:
        """A call that places or cancels an order. No clear answer raises
        :class:`OutcomeUnknown`."""
        return self._call(op, method, args, kwargs, write=True)

    def check_only(
        self, op: str, method: str, *args: Any, params: Mapping[str, Any], **kwargs: Any
    ) -> Any:
        """An order in the exchange's check-only mode. The mode's field is
        added here and looked at again just before the request is signed, so
        an order without it never leaves."""
        with self._lock:
            self._checking = True
            try:
                return self._call(
                    op,
                    method,
                    args,
                    {**kwargs, "params": {**params, **self.profile.check_only}},
                    write=False,
                )
            finally:
                self._checking = False

    def terms(self, market: str) -> dict[str, float | None]:
        """What the exchange asks of an order in ``market``: its minimums,
        steps and first-tier fees. ``None``: it did not say."""
        found = self.markets()[market]
        limits = cast("dict[str, Any]", found.get("limits") or {})
        amount = cast("dict[str, Any]", limits.get("amount") or {})
        cost = cast("dict[str, Any]", limits.get("cost") or {})
        precision = cast("dict[str, Any]", found.get("precision") or {})
        ticks = self._x.precisionMode == _library().TICK_SIZE
        return {
            "min_quantity": _number(amount.get("min")),
            "min_cost": _number(cost.get("min")),
            "quantity_step": _step(precision.get("amount"), ticks),
            "price_step": _step(precision.get("price"), ticks),
            "maker_fee": _number(found.get("maker")),
            "taker_fee": _number(found.get("taker")),
        }

    def markets(self) -> dict[str, Any]:
        """Every spot market by the library's symbol (``BTC/EUR``)."""
        with self._lock:
            if not self._x.markets:
                self._load_markets()
            return {s: m for s, m in self._x.markets.items() if m.get("spot")}

    def refresh_markets(self) -> dict[str, Any]:
        """:meth:`markets`, read from the exchange now."""
        with self._lock:
            self._call("markets", "load_markets", (True,), {}, write=False)
            self._share_markets()
        return self.markets()

    def coin(self, code: str) -> str:
        """The library's name of an asset the exchange calls ``code``
        (``BTC`` for Kraken's ``XXBT``)."""
        with self._lock:
            if not self._x.markets:
                self._load_markets()
            return str(self._x.safe_currency_code(code))

    def close(self) -> None:
        session = getattr(self._x, "session", None)
        if session is not None:
            session.close()

    # ---- plumbing --------------------------------------------------------------------

    def _load_markets(self) -> None:
        name = self.profile.name
        if self._shared_markets:
            with _markets_lock:
                known = _markets.get(name)
            if known is not None and self._clock() - known[0] < _MARKETS_TTL_SECONDS:
                self._x.set_markets(known[1], known[2])
                return
        self._call("markets", "load_markets", (), {}, write=False)
        self._share_markets()

    def _share_markets(self) -> None:
        name = self.profile.name
        if self._shared_markets:
            with _markets_lock:
                _markets[name] = (self._clock(), list(self._x.markets.values()), self._x.currencies)

    def _call(
        self, op: str, method: str, args: tuple[Any, ...], kwargs: dict[str, Any], *, write: bool
    ) -> Any:
        failure: ConnectionsError
        with self._lock:
            if method != "load_markets" and not self._x.markets:
                self._load_markets()
            try:
                return getattr(self._x, method)(*args, **kwargs)
            except ConnectionsError as exc:
                failure = exc
            except Exception as exc:
                failure = self._translate(op, exc, write=write)
            finally:
                _wipe(self._x)
        # raised here, outside the handler: the library's error holds the
        # signed request, and a chained error would carry it into a log
        raise failure

    def _sign(self, path: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """Stands in front of the library's own ``sign``: every request
        passes here once, just before it leaves."""
        profile = self.profile
        if path not in profile.endpoints:
            raise EndpointRefused(f"Stonks does not call {path!r} at {profile.display_name}")
        fields = profile.order_fields.get(path)
        if fields is not None:
            args, kwargs = _filter_params(args, kwargs, lambda p: self._order(path, p, fields))
        if self._limiter is not None:
            self._limiter.acquire(self._connection_key)
        request = self._library_sign(path, *args, **kwargs)
        headers = request.get("headers")
        if headers:
            allowed = {h.lower() for h in profile.signed_headers} | {"content-type", "accept"}
            request["headers"] = {k: v for k, v in headers.items() if k.lower() in allowed}
        return request

    def _order(self, path: str, params: Any, fields: frozenset[str]) -> Any:
        if isinstance(params, list):
            return [self._order(path, p, fields) for p in cast("list[Any]", params)]
        given = dict(params)
        for name, only in self.profile.order_extras.items():
            if name in given and str(given[name]) != only:  # one value, never another
                raise EndpointRefused(
                    f"Stonks sends no such {name!r} to {self.profile.display_name}"
                )
        check = self.profile.check_only
        as_check = bool(check) and all(str(given.get(k)) == v for k, v in check.items())
        if as_check != self._checking or (not as_check and any(k in given for k in check)):
            # never a real order in place of a check, nor a check that
            # reads as an order
            raise EndpointRefused(
                f"the order at {self.profile.display_name} did not match what was asked for"
            )
        kept: dict[str, Any] = {}
        for name, value in given.items():
            if name in fields:
                kept[name] = value
            elif name.lower() not in TAG_FIELDS:
                raise EndpointRefused(
                    f"an order at {self.profile.display_name} may not carry {name!r}"
                )
        return kept

    def _translate(self, op: str, exc: Exception, *, write: bool) -> ConnectionsError:
        """Our error for a library error: a fixed sentence and the
        exchange's own code, nothing else from the library's text."""
        ccxt = _library()
        name = self.profile.display_name
        code = self._code(exc)
        said = f" ({code})" if code else ""
        if isinstance(exc, ccxt.RateLimitExceeded | ccxt.DDoSProtection):
            return RateLimited(f"{name} asks for fewer requests{said}")
        if isinstance(exc, ccxt.InvalidNonce):
            return ProviderUnavailable(
                f"{name} refused the request's sequence number{said}. Another app may be using"
                " the same key"
            )
        if isinstance(exc, ccxt.PermissionDenied):
            return ProviderAuthError(f"the {name} key lacks a permission for this ({op}){said}")
        if isinstance(exc, ccxt.AuthenticationError):
            return ProviderAuthError(f"{name} refused the key{said}")
        if isinstance(exc, ccxt.OnMaintenance):
            return MarketPaused(f"{name} takes no orders in this market now{said}")
        if isinstance(exc, ccxt.OperationFailed):
            if write:
                return OutcomeUnknown(f"{name} gave no clear answer to this {op}{said}")
            return ProviderUnavailable(f"{name} did not answer ({op}){said}")
        if isinstance(exc, ccxt.OrderNotFound):
            return ProviderError(f"{name} does not know this order{said}", status=404)
        if isinstance(exc, ccxt.InsufficientFunds):
            return ProviderError(
                f"the account at {name} holds too little for this{said}", status=400
            )
        if isinstance(exc, ccxt.BaseError) and (code or type(exc) is not ccxt.ExchangeError):
            return ProviderError(f"{name} refused the {op}{said}", status=400)
        # a bug in the library, or an answer nobody expected
        kind = type(exc).__name__
        if write:
            return OutcomeUnknown(f"{name}: no clear answer to this {op} ({kind})")
        return ProviderError(f"{name}: the {op} could not be read ({kind})")

    def _code(self, exc: Exception) -> str | None:
        pattern = self.profile.error_codes
        found = pattern.search(str(exc)) if pattern is not None else None
        return redact_secrets(found.group(0).strip(), self._secrets) if found else None


def _number(value: Any) -> float | None:
    return None if value is None else float(value)


def _step(value: Any, ticks: bool) -> float | None:
    """The step of an amount or a price. The library gives it as the step
    itself or, at some exchanges, as a count of decimals."""
    if value is None:
        return None
    return float(value) if ticks else 10.0 ** -int(value)


class _SilentLogger(logging.Logger):
    """Writes nothing at any level, whatever the logging setup says. It is
    not in the logging tree, so no setup can turn it on."""

    def isEnabledFor(self, level: int) -> bool:
        return False


def _library() -> Any:
    import ccxt  # pyright: ignore[reportMissingTypeStubs]

    return ccxt


def _build(
    profile: ExchangeProfile, keys: Mapping[str, str], timeout_seconds: float, transport: Any
) -> Any:
    config: dict[str, Any] = {
        "logger": _SilentLogger("stonks.crypto.library"),
        "verbose": False,
        "timeout": int(timeout_seconds * 1000),
        # Stonks paces requests itself, over every connection of the app
        "enableRateLimit": False,
        "enableLastHttpResponse": True,  # its cancel reads the answer again
        "enableLastJsonResponse": False,
        "enableLastResponseHeaders": False,
        **{profile.key_fields[field]: value for field, value in keys.items()},
    }
    exchange = getattr(_library(), profile.library_id)(config)
    _drop_tag_settings(exchange.options)
    if transport is not None:
        exchange.session.mount("https://", transport)
        exchange.session.mount("http://", transport)
    return exchange


def _drop_tag_settings(options: Any) -> None:
    if not isinstance(options, dict):
        return
    settings = cast("dict[Any, Any]", options)
    for key in list(settings):
        if any(word in str(key).lower() for word in _TAG_SETTINGS):
            del settings[key]
        else:
            _drop_tag_settings(settings[key])


def _filter_params(
    args: tuple[Any, ...], kwargs: dict[str, Any], fn: Callable[[Any], Any]
) -> tuple[tuple[Any, ...], dict[str, Any]]:
    """``sign(path, api, method, params, ...)`` with ``fn`` over ``params``."""
    if len(args) > 2:
        return (*args[:2], fn(args[2]), *args[3:]), kwargs
    if "params" in kwargs:
        return args, {**kwargs, "params": fn(kwargs["params"])}
    return args, kwargs


def _wipe(exchange: Any) -> None:
    """Drop the library's copy of the last request and answer."""
    for name in (
        "last_request_headers",
        "last_request_body",
        "last_request_url",
        "last_http_response",
        "last_json_response",
        "last_response_headers",
    ):
        setattr(exchange, name, None)


__all__ = [
    "TAG_FIELDS",
    "EndpointRefused",
    "LibraryClient",
    "MarketPaused",
    "OutcomeUnknown",
    "reset_markets",
]
