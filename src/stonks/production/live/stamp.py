"""PAPER or LIVE, and the follow mode, for any portfolio.

One answer for every place that labels a book (REQ-API-WRITE-5,
REQ-API-MCP-18, REQ-NOTIF-ROUTE-11): notification events, the in-app feed,
Telegram replies, API views and so MCP results.

- ``live``: the portfolio trades real money, by
  :func:`~stonks.production.live.real_money.portfolio_trades_real_money`
  (its live stage, or the default book on a live system broker). When the
  answer cannot be read it is ``True``: a stamp never hides real money.
- ``mode``: how the book acts on signals (notify, paper, approve, auto).
  For a strategy's order it is the mode of that follow. Otherwise it is the
  strongest mode among the book's enabled follows. A book that follows
  nothing reads ``paper`` on paper money and ``auto`` on real money, where
  its orders go straight to the broker.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from stonks.accounts.models import Mode
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.live.stamp")

StampLabel = Literal["PAPER", "LIVE"]
#: Where a book's orders go: a real account, a broker's paper account, or
#: nowhere (a simulated book, or one whose broker is disconnected).
SendsTo = Literal["broker", "broker_paper", "none"]
#: The four modes as API strings (a Literal, so OpenAPI lists them).
ModeName = Literal["notify", "paper", "approve", "auto"]

#: Weakest first: a book's mode is the strongest of its follows.
_LADDER: tuple[Mode, ...] = (Mode.NOTIFY, Mode.PAPER, Mode.APPROVE, Mode.AUTO)


def stamp_label(live: bool) -> StampLabel:
    """``LIVE`` for real money, ``PAPER`` for anything else."""
    return "LIVE" if live else "PAPER"


@dataclass(frozen=True)
class BookStamp:
    portfolio_id: str
    mode: ModeName
    live: bool

    @property
    def label(self) -> StampLabel:
        return stamp_label(self.live)

    def fields(self) -> dict[str, Any]:
        """``mode`` and ``live``, the two fields every API view carries."""
        return {"mode": self.mode, "live": self.live}


class BookStamps:
    """Stamps for many rows: each portfolio is read once per instance.

    Make one per request or per event, never a long-lived one: a stage or
    a follow can change at any time.
    """

    def __init__(self, state: SqliteState, settings: Any) -> None:
        self._state = state
        self._settings = settings
        self._live: dict[str, bool] = {}
        self._follows: dict[str, dict[str, tuple[Mode, bool]]] = {}

    def live(self, portfolio_id: str) -> bool:
        if portfolio_id not in self._live:
            self._live[portfolio_id] = self._read_live(portfolio_id)
        return self._live[portfolio_id]

    def get(self, portfolio_id: str, strategy_id: str | None = None) -> BookStamp:
        live = self.live(portfolio_id)
        return BookStamp(portfolio_id, self._mode(portfolio_id, strategy_id, live).value, live)

    def sends_to(self, portfolio_id: str) -> SendsTo:
        """Where an approved order of the book goes. ``broker`` when it
        cannot be read: the words never promise less than real money."""
        if self.live(portfolio_id):
            return "broker"
        from stonks.production.portfolio_broker import trades_at_broker

        try:
            at_broker = trades_at_broker(self._state, self._settings, portfolio_id)
        except Exception as exc:
            _log.warning("live.stamp.broker_unknown", portfolio_id=portfolio_id, error=str(exc))
            return "broker"
        return "broker_paper" if at_broker else "none"

    def _read_live(self, portfolio_id: str) -> bool:
        from stonks.production.live.real_money import portfolio_trades_real_money

        try:
            return portfolio_trades_real_money(self._state, self._settings, portfolio_id)
        except Exception as exc:  # the safe side: never hide real money
            _log.warning("live.stamp.live_unknown", portfolio_id=portfolio_id, error=str(exc))
            return True

    def _mode(self, portfolio_id: str, strategy_id: str | None, live: bool) -> Mode:
        follows = self._read_follows(portfolio_id)
        if strategy_id is not None and strategy_id in follows:
            return follows[strategy_id][0]
        enabled = [mode for mode, on in follows.values() if on]
        if enabled:
            return max(enabled, key=_LADDER.index)
        return Mode.AUTO if live else Mode.PAPER

    def _read_follows(self, portfolio_id: str) -> dict[str, tuple[Mode, bool]]:
        if portfolio_id not in self._follows:
            try:
                rows = self._state.sql(
                    "SELECT strategy_id, mode, enabled FROM subscriptions"
                    " WHERE portfolio_id = ? ORDER BY enabled, updated_at",
                    [portfolio_id],
                )
            except Exception as exc:  # an old state DB: the book's own answer
                _log.warning(
                    "live.stamp.follows_unknown", portfolio_id=portfolio_id, error=str(exc)
                )
                rows = []
            # Ordered so an enabled follow wins over a disabled one of the same strategy.
            self._follows[portfolio_id] = {
                str(r["strategy_id"]): (Mode(r["mode"]), bool(r["enabled"])) for r in rows
            }
        return self._follows[portfolio_id]


def book_stamp(
    state: SqliteState, settings: Any, portfolio_id: str, strategy_id: str | None = None
) -> BookStamp:
    """The stamp of one portfolio (or of one strategy's follow in it)."""
    return BookStamps(state, settings).get(portfolio_id, strategy_id)
