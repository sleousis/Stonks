"""Server refusals for a draft the assistant makes (design section 12).

The chat shows halts and stages as lines, but the server is what refuses:

- :func:`halt_refusal`: Stop trading, a circuit breaker, an operational halt
  or any other halt that covers the portfolio refuses the draft, with the
  halt's own reason (CHAT-SAFE-21). A halt that stops buys only lets a sell
  through, so a book can always wind down.
- :func:`stage_refusal`: a portfolio whose live stage does not allow the
  order refuses it, naming the stage and the gate it still needs
  (CHAT-SAFE-22). The rule is the live stage guard's own
  (:mod:`stonks.production.live.stage_guard`): no order at the read-only
  gateway stage, and on real money an order that opens needs ``live_small``.

Each returns ``None`` when the draft may go on, else a :class:`Refusal`.
Any error while reading counts as a refusal: fail closed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from stonks.logging import get_logger
from stonks.production.halts import active_halts, halt_ref
from stonks.production.live.stage_guard import read_only_refusal
from stonks.production.live.stages import REAL_MONEY
from stonks.store.state import SqliteState

_log = get_logger("stonks.app.assistant_draft_guard")

#: How a halt is named in a refusal, by kind.
HALT_WORDS: dict[str, str] = {
    "kill": "Stop trading",
    "operational": "An operational halt",
    "day_loss": "A circuit breaker (day loss)",
    "week_loss": "A circuit breaker (week loss)",
    "month_loss": "A circuit breaker (month loss)",
    "drawdown": "A circuit breaker (drawdown)",
    "intraday_loss": "A circuit breaker (intraday loss)",
    "runaway": "A runaway order halt",
    "broker_drift": "A broker drift halt",
}

#: The stage an order that opens on real money needs.
OPEN_STAGE = "live_small"


@dataclass(frozen=True)
class Refusal:
    message: str
    code: str
    extensions: dict[str, Any] = field(default_factory=dict)


def _owner(state: SqliteState, portfolio_id: str) -> str | None:
    rows = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [portfolio_id])
    return str(rows[0]["owner_id"]) if rows else None


def halt_refusal(state: SqliteState, portfolio_id: str, side: str, today: date) -> Refusal | None:
    """The halt that refuses a ``side`` draft for the portfolio now."""
    try:
        halts = active_halts(
            state, today, portfolio_id=portfolio_id, user_id=_owner(state, portfolio_id)
        )
    except Exception as exc:
        _log.error("assistant.draft_halt_check_failed", error=type(exc).__name__)
        return Refusal(
            "Not drafted: the halt check failed, so nothing was drafted.", "halt_check_failed"
        )
    for halt in halts:
        if halt.halt == "buys" and side != "buy":
            continue  # a buys-only halt lets a book wind down
        words = HALT_WORDS.get(halt.kind, "A halt")
        what = "buys" if halt.halt == "buys" else "orders"
        return Refusal(
            f"Not drafted: {words} stops {what} for this portfolio. Reason: {halt.reason}",
            "halted",
            {"halt": halt_ref(halt)},
        )
    return None


def stage_refusal(
    state: SqliteState, portfolio_id: str, side: str, *, real_money: bool
) -> Refusal | None:
    """Why the portfolio's live stage does not allow a ``side`` draft.

    ``real_money`` is the book's stamp (its stage, or the default book on a
    live system broker). A sell closes, so it passes at any stage that
    sends orders (drafts never open a short, CHAT-SAFE-31)."""
    try:
        rows = state.sql("SELECT live_stage FROM portfolios WHERE id = ?", [portfolio_id])
    except Exception as exc:
        _log.error("assistant.draft_stage_check_failed", error=type(exc).__name__)
        rows = []
    stage = str(rows[0]["live_stage"]) if rows and rows[0]["live_stage"] else None
    if stage is None and not real_money:
        return None
    if read_only_refusal(stage) is not None:
        return Refusal(
            f"Not drafted: this portfolio is at the {stage} stage, which sends no orders."
            " It needs the gate to broker_paper first (exchange_practice at an exchange with"
            " no test account).",
            "stage_refused",
            {"stage": stage, "needs": "broker_paper"},
        )
    if not real_money or side != "buy" or stage in REAL_MONEY:
        return None
    return Refusal(
        f"Not drafted: this portfolio trades real money at the {stage or 'unknown'} stage,"
        f" which does not allow new buys. It needs the {OPEN_STAGE} stage gate first.",
        "stage_refused",
        {"stage": stage, "needs": OPEN_STAGE},
    )
