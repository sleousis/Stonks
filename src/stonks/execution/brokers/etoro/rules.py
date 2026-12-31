"""How eToro lets an account trade each instrument, from its eligibility
endpoint.

The endpoint shares eToro's order budget (20 calls a minute), so one call
asks for a whole batch and the answers are kept for the process
(:func:`rules_for`): the pass that sizes a book and the pass that sends its
orders share them. eToro checks every order against its own current rules,
so an answer some hours old costs a refused order at worst, never a wrong
one.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, cast

from stonks.connections.base import ProviderError
from stonks.execution.brokers.etoro._json import integer, num, obj, rows
from stonks.execution.brokers.etoro.client import EtoroClient
from stonks.logging import get_logger

_log = get_logger("stonks.execution.brokers.etoro")

#: Instruments asked for in one call.
BATCH = 100
#: Seconds an answer is used again.
MAX_AGE_SECONDS = 24 * 3600.0


@dataclass(frozen=True)
class TradingRules:
    instrument_id: int
    allow_open: bool
    allow_partial_close: bool
    real_long: bool
    whole_units: bool
    amount_only: bool
    min_exposure: float | None
    max_units: float | None


class RuleBook:
    """The trading rules one account has read so far."""

    def __init__(self, monotonic: Callable[[], float] = time.monotonic) -> None:
        self._known: dict[int, tuple[float, TradingRules]] = {}
        self._monotonic = monotonic
        self._lock = threading.Lock()

    def one(
        self,
        client: EtoroClient,
        path: str,
        instrument_id: int,
        *,
        allows: Callable[[TradingRules], bool],
    ) -> TradingRules | None:
        """The rules of one instrument, ``None`` when eToro sent none.
        ``allows``: what the caller is about to do. A kept answer that forbids
        it is asked again, since eToro lifts a refusal within the day."""
        known = self._fresh(instrument_id)
        if known is not None and allows(known):
            return known
        return self._ask(client, path, [instrument_id]).get(instrument_id)

    def many(
        self, client: EtoroClient, path: str, instrument_ids: Iterable[int]
    ) -> dict[int, TradingRules]:
        """The rules of each instrument that can be read now. Never raises:
        one that fails is left out."""
        wanted = list(dict.fromkeys(instrument_ids))
        out = {i: known for i in wanted if (known := self._fresh(i)) is not None}
        missing = [i for i in wanted if i not in out]
        for start in range(0, len(missing), BATCH):
            out |= self._ask_batch(client, path, missing[start : start + BATCH])
        return out

    def _ask_batch(self, client: EtoroClient, path: str, ids: list[int]) -> dict[int, TradingRules]:
        try:
            return self._ask(client, path, ids)
        except Exception as exc:
            _log.info("etoro.rules_unread", instruments=len(ids), error=type(exc).__name__)
            if len(ids) == 1 or not refuses_the_batch(exc):
                return {}
        # one instrument eToro will not answer for never costs the others theirs.
        # Halves find it in a few calls, where one by one would take the order
        # budget for minutes
        half = len(ids) // 2
        return self._ask_batch(client, path, ids[:half]) | self._ask_batch(client, path, ids[half:])

    def _ask(self, client: EtoroClient, path: str, ids: list[int]) -> dict[int, TradingRules]:
        data = client.post_read("eligibility", path, {"instrumentIds": ids, "currency": "USD"})
        found = [_rules(row) for row in rows(obj(data).get("eligibilities"))]
        out = {r.instrument_id: r for r in found if r.instrument_id in ids}
        now = self._monotonic()
        with self._lock:
            self._known.update({i: (now, r) for i, r in out.items()})
        return out

    def _fresh(self, instrument_id: int) -> TradingRules | None:
        with self._lock:
            known = self._known.get(instrument_id)
        if known is None or self._monotonic() - known[0] > MAX_AGE_SECONDS:
            return None
        return known[1]


def refuses_the_batch(exc: Exception) -> bool:
    """eToro turned the request itself down (a 400, 404 or 422), so a smaller
    one may pass. A key it refuses or a limit it sets is the same for each."""
    return isinstance(exc, ProviderError) and exc.status in (400, 404, 422)


def _rules(row: dict[str, Any]) -> TradingRules:
    return TradingRules(
        instrument_id=integer(row.get("instrumentId")),
        allow_open=bool(row.get("allowOpenPosition", False)),
        allow_partial_close=bool(row.get("allowPartialClosePosition", True)),
        real_long=any(
            c.get("settlementType") == "real"
            and c.get("direction") == "long"
            and 1 in _leverages(c.get("leverageValues"))
            for c in rows(row.get("leverageConfigs"))
        ),
        whole_units=row.get("unitsQuantityType") == "whole",
        amount_only=row.get("allowedOrderQuantityType") == "amountOnly",
        min_exposure=num(row.get("minPositionExposure")),
        max_units=num(row.get("maxUnitsPerOrder")),
    )


def _leverages(value: object) -> list[int]:
    if not isinstance(value, list):
        return []
    return [integer(v) for v in cast(list[object], value)]


_BOOKS: dict[tuple[str, str], RuleBook] = {}
_BOOKS_LOCK = threading.Lock()


def rules_for(base_url: str, account_id: str) -> RuleBook:
    """The one rule book of an account in this process."""
    with _BOOKS_LOCK:
        return _BOOKS.setdefault((base_url.rstrip("/"), account_id), RuleBook())


def reset_rules() -> None:
    """Forget every rule (tests)."""
    with _BOOKS_LOCK:
        _BOOKS.clear()


__all__ = ["RuleBook", "TradingRules", "refuses_the_batch", "reset_rules", "rules_for"]
