"""IBKR's Order Efficiency Ratio, counted per account and day
(REQ-EXEC-BRK-16).

IBKR divides a day's order messages by the orders that filled::

    OER = (submissions + revisions + cancellations) / (executed orders + 1)

and calls a ratio above 20 excessive. :class:`CountingIbClient` wraps the
gateway client every Stonks order goes through and records each submission
and cancel, and each order it sees an execution of, in
``broker_order_messages``. :func:`order_efficiency` reads the ratio back
for the Health page and the ``broker_health`` job, which alerts the owner
before the limit (``production.broker_health.check_order_efficiency``).

What counts:

- a submission counts once it was handed to the gateway, also when IBKR
  refused it or the answer never came;
- a changed order is a cancel and a new order in Stonks, so it counts as
  two messages. No revision is ever sent;
- a stop everything (``reqGlobalCancel``) is one message, so it counts as
  one cancel however many orders it ends;
- a what-if is a question, not an order, and does not count;
- an order counts as executed once a day, however many executions it took.
  Orders a person placed in TWS are in neither count.

The count is Stonks' own estimate: IBKR does not publish its figure over
the API. A failed write is logged and never stops an order (P49).
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal
from zoneinfo import ZoneInfo

from stonks.core.clock import SYSTEM_CLOCK, Clock, iso_now
from stonks.execution.brokers.ibkr.client import (
    IbApiError,
    IbContract,
    IbExecution,
    IbOrderRequest,
    IbTrade,
)
from stonks.execution.brokers.ibkr.journal import redact_account
from stonks.execution.brokers.ibkr.settings import IbkrEfficiencySettings
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.execution.brokers.ibkr.efficiency")

TABLE = "broker_order_messages"
MessageKind = Literal["submitted", "cancelled", "executed"]
EfficiencyStatus = Literal["ok", "near", "over"]

#: IBKR's day, the one its ratio covers.
_NEW_YORK = ZoneInfo("America/New_York")
#: Optional client calls, copied onto the wrapper so a runtime protocol
#: check (``IbShortableClient``, ``IbOptionDataClient``) still sees them.
OPTIONAL_CALLS = ("shortability", "depth", "option_params", "option_snapshots", "option_events")


def broker_day(when: datetime) -> date:
    """The New York date of ``when``."""
    return when.astimezone(_NEW_YORK).date()


def efficiency_ratio(messages: int, executed: int) -> float:
    """IBKR's formula: order messages over executed orders plus one."""
    return messages / (executed + 1)


@dataclass(frozen=True)
class OrderEfficiency:
    """One account's order messages of one day."""

    gateway: str
    day: date
    submitted: int = 0
    cancelled: int = 0
    executed: int = 0

    @property
    def messages(self) -> int:
        return self.submitted + self.cancelled

    @property
    def ratio(self) -> float:
        return efficiency_ratio(self.messages, self.executed)

    def status(self, settings: IbkrEfficiencySettings) -> EfficiencyStatus:
        """``near`` from the warning ratio, ``over`` above the limit. A day
        with few messages is ``ok`` whatever its ratio: IBKR aims the rule
        at systems that send orders by the thousand."""
        if self.messages < settings.min_messages:
            return "ok"
        if self.ratio > settings.limit:
            return "over"
        return "near" if self.ratio >= settings.warn_ratio else "ok"


class EfficiencyRecorder:
    """Writes the messages of one gateway. Never raises."""

    def __init__(
        self,
        state: SqliteState,
        gateway: str,
        *,
        account: Callable[[], str | None] = lambda: None,
        clock: Clock = SYSTEM_CLOCK,
    ) -> None:
        self._state = state
        self._gateway = gateway
        #: The checked account, for a message that names none (a cancel).
        self.account = account
        self._clock = clock
        #: Executed orders this process already wrote.
        self._seen: set[tuple[str, str, str]] = set()

    def sent(self, kind: MessageKind, refs: Sequence[str], account: str | None = None) -> None:
        now = self._clock.now()
        self._write(kind, [(ref, account, broker_day(now)) for ref in refs])

    def executions(self, executions: Sequence[IbExecution]) -> None:
        """Orders of ours (they carry an ``orderRef``) with an execution."""
        self._write(
            "executed",
            [
                (str(e.perm_id or e.order_ref), e.account, broker_day(e.time))
                for e in executions
                if e.order_ref
            ],
        )

    def _write(self, kind: MessageKind, rows: Sequence[tuple[str, str | None, date]]) -> None:
        try:
            now = iso_now(self._clock)
            for ref, account, day in rows:
                who = redact_account(account or self.account() or "")
                key = (who, day.isoformat(), ref)
                if kind == "executed" and key in self._seen:
                    continue
                self._state.execute(
                    f"INSERT OR IGNORE INTO {TABLE} (gateway, account, day, kind, ref, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    [self._gateway, who, key[1], kind, ref, now],
                )
                if kind == "executed":
                    self._seen.add(key)
        except Exception as exc:  # counting never stops an order
            _log.warning("ibkr.efficiency.unrecorded", kind=kind, error_type=type(exc).__name__)


class CountingIbClient:
    """An ``IbClient`` whose order messages are counted. Every other call
    goes straight to the wrapped client."""

    def __init__(self, inner: Any, recorder: EfficiencyRecorder) -> None:
        self._inner = inner
        self._recorder = recorder
        for name in OPTIONAL_CALLS:
            if hasattr(inner, name):
                setattr(self, name, getattr(inner, name))

    @property
    def inner(self) -> Any:
        return self._inner

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        return getattr(self._inner, name)

    def place_order(self, contract: IbContract, order: IbOrderRequest) -> IbTrade:
        try:
            return self._inner.place_order(contract, order)
        finally:
            self._recorder.sent("submitted", [order.order_ref], order.account)

    def cancel_order(self, order_id: int) -> None:
        try:
            self._inner.cancel_order(order_id)
        except IbApiError:
            self._recorder.sent("cancelled", [str(order_id)])
            raise
        self._recorder.sent("cancelled", [str(order_id)])

    def global_cancel(self) -> None:
        self._inner.global_cancel()
        self._recorder.sent("cancelled", ["global"])  # after it went out: nothing delays it

    def executions(self) -> Sequence[IbExecution]:
        found: Sequence[IbExecution] = self._inner.executions()
        self._recorder.executions(found)
        return found


def order_efficiency(state: SqliteState, gateway: str, day: date) -> OrderEfficiency:
    """The gateway's counts for ``day``. A gateway that changed its login
    that day answers for the account with the highest ratio."""
    empty = OrderEfficiency(gateway, day)
    if not state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [TABLE]):
        return empty
    rows = state.sql(
        f"SELECT account, SUM(kind = 'submitted') AS submitted, SUM(kind = 'cancelled')"
        f" AS cancelled, SUM(kind = 'executed') AS executed FROM {TABLE}"
        " WHERE gateway = ? AND day = ? GROUP BY account",
        [gateway, day.isoformat()],
    )
    found = [
        OrderEfficiency(gateway, day, int(r["submitted"]), int(r["cancelled"]), int(r["executed"]))
        for r in rows
    ]
    return max(found, key=lambda e: e.ratio, default=empty)
