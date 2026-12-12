"""RetirementChoiceService: the questions a retired strategy leaves its
followers (REQ-STRAT-XA-2) for the API and the console. Each owner sees and
answers only their own; another person's question is a 404."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from stonks.accounts.models import AccountsError, NotFound
from stonks.accounts.retirement import RetirementChoice, answer_choice, open_choices
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError
from stonks.app.serialize import UtcText
from stonks.app.strategy_names import draft_refs, strategy_display_name
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.store.state import SqliteState


class RetirementChoiceView(BaseModel):
    id: str
    strategy_id: str
    #: The strategy as people read it.
    strategy_name: str
    portfolio_id: str
    portfolio_name: str
    #: The tickers it held in the portfolio when it stopped.
    tickers: list[str]
    asked_at: UtcText
    reminded_at: UtcText | None
    #: ``None`` while open; the positions are held until then.
    choice: Literal["exit", "keep"] | None
    answered_at: UtcText | None


class RetirementChoiceAnswer(BaseModel):
    """``exit``: sell the positions at the next run. ``keep``: hold them;
    the strategy trades them no more."""

    model_config = ConfigDict(extra="forbid")

    choice: Literal["exit", "keep"]


class RetirementChoiceService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def list_open(self, principal: Principal) -> list[RetirementChoiceView]:
        """Your open questions, oldest first."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            return [_view(state, c) for c in open_choices(state, principal.scope)]

    def answer(
        self, principal: Principal, choice_id: str, body: RetirementChoiceAnswer
    ) -> RetirementChoiceView:
        require(principal, Permission.PORTFOLIO_TRADE)
        with self._ctx.state() as state:
            try:
                done = answer_choice(state, principal.scope, choice_id, body.choice)
            except NotFound as exc:
                raise NotFoundError(str(exc)) from None
            except AccountsError as exc:
                raise ConflictError(str(exc)) from None
            return _view(state, done)


def _view(state: SqliteState, c: RetirementChoice) -> RetirementChoiceView:
    rows = state.sql("SELECT name FROM portfolios WHERE id = ?", [c.portfolio_id])
    draft = draft_refs(state, [c.strategy_id]).get(c.strategy_id)
    return RetirementChoiceView(
        id=c.id,
        strategy_id=c.strategy_id,
        strategy_name=strategy_display_name(c.strategy_id, draft_name=draft[1] if draft else None),
        portfolio_id=c.portfolio_id,
        portfolio_name=rows[0]["name"] if rows else c.portfolio_id,
        tickers=list(c.tickers),
        asked_at=c.asked_at,
        reminded_at=c.reminded_at,
        choice=c.choice,
        answered_at=c.answered_at,
    )
