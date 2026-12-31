"""What the engine decided on each minute of a session (REQ-LEAD-INTRA-5).

One JSON lines file per day under the engine's control folder
(``sessions/<day>.jsonl``). A ``start`` line holds the books and settings a
run began with, then every decision of a book is one line: what it held,
what that cost and which strategy owned its exit, its intraday risk state,
the tickers that missed minutes, the orders it decided, those it sent and
those the broker refused. After the close :mod:`stonks.engine.parity` replays the day
against it.

Writing never stops the engine. A log that fails is a day that cannot be
checked, and the check says so.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from stonks.core.entries import PositionEntry
from stonks.core.types import Order, Portfolio
from stonks.engine.sessions import SessionRules
from stonks.engine.step import StepBook
from stonks.logging import get_logger
from stonks.portfolio.settings import ConstructionSettings

if TYPE_CHECKING:
    from stonks.engine.process import EngineProcess, RoutedDecision

_log = get_logger("stonks.engine.session_log")

FOLDER = "sessions"
#: Days a session's log is kept.
KEEP_DAYS = 30


def log_path(control_dir: Path, day: date) -> Path:
    return Path(control_dir) / FOLDER / f"{day.isoformat()}.jsonl"


@dataclass(frozen=True)
class LoggedOrder:
    client_id: str
    ticker: str
    side: str
    quantity: float


@dataclass(frozen=True)
class LoggedDecision:
    at: datetime
    book_id: str
    portfolio: Portfolio
    #: The strategy that owned the holdings' exit.
    owner: str | None
    #: New ``(time, value)`` marks and order times since the last decision.
    equity: tuple[tuple[datetime, float], ...]
    sent_at: tuple[datetime, ...]
    stale: bool
    marked: frozenset[str]
    orders: tuple[LoggedOrder, ...]
    sent: frozenset[str]
    #: Decided orders the broker refused or gave no answer to. They have a
    #: row in the ledger too.
    refused: frozenset[str] = frozenset()


@dataclass
class LoggedRun:
    """One run of the engine in the session, after a restart another one."""

    run_id: str
    interval: str
    threshold: float
    stale_after: float | None
    universe: list[str]
    strategies: list[str]
    #: The engine book ids with the portfolio each trades.
    books: list[StepBook]
    #: The names a strategy that ranks saw.
    listed: list[str]
    decisions: list[LoggedDecision] = field(default_factory=list)


class SessionLog:
    """Writes one engine's decisions. :meth:`attach` before it starts."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.failed = False
        self._process: EngineProcess | None = None
        self._begun = False
        self._equity: dict[str, int] = {}
        self._sent: dict[str, int] = {}

    def attach(self, process: EngineProcess) -> None:
        self._process = process
        process.decision_subscribers.append(self.on_decision)

    def on_decision(self, routed: RoutedDecision) -> None:
        if self.failed or self._process is None:
            return
        try:
            lines = [] if self._begun else [self._start(self._process)]
            lines.append(self._decision(self._process, routed))
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as out:
                out.writelines(json.dumps(line, separators=(",", ":")) + "\n" for line in lines)
            self._begun = True
        except Exception as exc:
            self.failed = True
            _log.error("session_log.failed", path=str(self.path), error=str(exc))

    @staticmethod
    def _start(process: EngineProcess) -> dict[str, Any]:
        step = process.step
        return {
            "kind": "start",
            "run_id": process.run_id,
            "interval": process.interval.code,
            "threshold": step.threshold,
            "stale_after": step.stale_after.total_seconds() if step.stale_after else None,
            "universe": process.universe,
            "listed": process.listed,
            "strategies": list(step.strategies),
            "books": [_book_out(b.spec) for b in process.books],
        }

    def _decision(self, process: EngineProcess, routed: RoutedDecision) -> dict[str, Any]:
        d = routed.decision
        context = process.intraday_context(d.book_id)
        equity = list(context.equity_marks) if context is not None else []
        sent = list(context.sent_at) if context is not None else []
        new_equity = equity[self._equity.get(d.book_id, 0) :]
        new_sent = sent[self._sent.get(d.book_id, 0) :]
        self._equity[d.book_id] = len(equity)
        self._sent[d.book_id] = len(sent)
        held = d.portfolio or Portfolio(cash=0.0)
        return {
            "kind": "decision",
            "at": d.at.astimezone(UTC).isoformat(),
            "book": d.book_id,
            "cash": held.cash,
            "positions": held.positions,
            "entries": _entries_out(held),
            "owner": d.exit_owner,
            "equity": [[t.isoformat(), v] for t, v in new_equity],
            "sent_at": [t.isoformat() for t in new_sent],
            "stale": bool(context is not None and context.stream_stale),
            "marked": sorted(process.marked_tickers()),
            "orders": [_order_out(o) for o in d.orders],
            "sent": [a.client_id for a in routed.acks if a.status == "sent"],
            "refused": [a.client_id for a in routed.acks if a.status in ("rejected", "unknown")],
        }


def _order_out(order: Order) -> list[Any]:
    return [order.client_id, order.ticker, str(order.side), float(order.quantity)]


def _entries_out(held: Portfolio) -> dict[str, list[Any]] | None:
    """What each position cost: a stop counts from it (REQ-FLOW-BLOCK-18)."""
    if held.entries is None:
        return None
    return {
        t: [e.price, e.opened_at.isoformat() if e.opened_at else None, e.unit]
        for t, e in held.entries.items()
    }


def _entries_in(raw: dict[str, list[Any]] | None) -> dict[str, PositionEntry] | None:
    if raw is None:
        return None
    return {
        t: PositionEntry(price, datetime.fromisoformat(at) if at else None, float(unit))
        for t, (price, at, unit) in raw.items()
    }


def _book_out(book: StepBook) -> dict[str, Any]:
    return {
        "id": book.id,
        "portfolio_id": book.portfolio_id,
        "construction": book.construction.model_dump(mode="json"),
        "risk": book.risk.model_dump(mode="json") if book.risk is not None else None,
        "risk_overrides": {
            k: v.model_dump(mode="json") for k, v in dict(book.risk_overrides).items()
        },
        "strategy_weights": dict(book.strategy_weights) if book.strategy_weights else None,
        "allow_short": book.allow_short,
        "sessions": book.sessions.model_dump(mode="json") if book.sessions else None,
        "tickers": sorted(book.tickers) if book.tickers is not None else None,
        "coin_currency": book.coin_currency,
    }


def _book_in(raw: dict[str, Any]) -> StepBook:
    from stonks.config import RiskPolicy

    return StepBook(
        id=raw["id"],
        portfolio_id=raw["portfolio_id"],
        construction=ConstructionSettings.model_validate(raw["construction"]),
        risk=RiskPolicy.model_validate(raw["risk"]) if raw["risk"] is not None else None,
        risk_overrides={k: RiskPolicy.model_validate(v) for k, v in raw["risk_overrides"].items()},
        strategy_weights=raw["strategy_weights"],
        allow_short=raw["allow_short"],
        sessions=SessionRules.model_validate(raw["sessions"]) if raw["sessions"] else None,
        tickers=frozenset(raw["tickers"]) if raw["tickers"] is not None else None,
        coin_currency=raw.get("coin_currency"),
    )


def _lines(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as src:
        for line in src:
            if line.strip():
                yield json.loads(line)


def read_log(path: Path) -> list[LoggedRun]:
    """The day's runs, oldest first. Raises ``ValueError`` on a broken file."""
    runs: list[LoggedRun] = []
    for raw in _lines(path):
        if raw["kind"] == "start":
            runs.append(
                LoggedRun(
                    run_id=str(raw["run_id"]),
                    interval=raw["interval"],
                    threshold=float(raw["threshold"]),
                    stale_after=raw["stale_after"],
                    universe=list(raw["universe"]),
                    strategies=list(raw["strategies"]),
                    books=[_book_in(b) for b in raw["books"]],
                    listed=list(raw["listed"]),
                )
            )
            continue
        if not runs:
            raise ValueError("the log has no start")
        runs[-1].decisions.append(
            LoggedDecision(
                at=datetime.fromisoformat(raw["at"]),
                book_id=raw["book"],
                portfolio=Portfolio(
                    cash=float(raw["cash"]),
                    positions=dict(raw["positions"]),
                    entries=_entries_in(raw.get("entries")),
                ),
                owner=raw["owner"],
                equity=tuple((datetime.fromisoformat(t), float(v)) for t, v in raw["equity"]),
                sent_at=tuple(datetime.fromisoformat(t) for t in raw["sent_at"]),
                stale=bool(raw["stale"]),
                marked=frozenset(raw["marked"]),
                orders=tuple(LoggedOrder(o[0], o[1], o[2], float(o[3])) for o in raw["orders"]),
                sent=frozenset(raw["sent"]),
                refused=frozenset(raw.get("refused") or ()),
            )
        )
    return runs


def prune_logs(control_dir: Path, today: date, *, keep_days: int = KEEP_DAYS) -> int:
    """Remove this module's own day files older than ``keep_days``."""
    folder = Path(control_dir) / FOLDER
    oldest = today - timedelta(days=keep_days)
    removed = 0
    for path in sorted(folder.glob("????-??-??.jsonl")) if folder.is_dir() else ():
        try:
            day = date.fromisoformat(path.stem)
        except ValueError:
            continue
        if day < oldest:
            path.unlink(missing_ok=True)
            removed += 1
    return removed


def logged_portfolios(runs: Sequence[LoggedRun]) -> list[str]:
    """The portfolios the day's runs traded, each once."""
    ids = [b.portfolio_id for r in runs for b in r.books if b.portfolio_id]
    return list(dict.fromkeys(ids))
