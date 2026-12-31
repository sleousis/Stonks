"""OptionsLiveService: where a portfolio stands for live options (roadmap 17.8).

Live options are off in a portfolio until its own trader sets a level. The
view says whether an option order may open in the portfolio and, when not,
every reason: the options approval level, the live stage (``live_small`` or
higher), the admin's off switch for the whole install
(``[production.options] live``), and whether option quotes came
back the last time the broker was asked ("no option quotes" without the
IBKR options data add-on, REQ-ADV-OPTLIVE-12).

Reading needs ``data.read`` and the portfolio. Setting the approval level
needs ``live.manage``: the owner with a fresh second factor in the web app
(403 ``step_up_required`` otherwise, and always for API tokens), with a
reason. Every change writes an ``audit_log`` row.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts import NotFound, owned_portfolio
from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, ValidationError
from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.options.live.approval import (
    LEVELS,
    ApprovalError,
    ApprovalLevel,
    get_approval,
    set_approval,
)
from stonks.options.live.gate import (
    US_ONLY,
    option_quotes_answer,
    options_live_state,
    region_note,
)
from stonks.production.live.stages import get_stage, stages_enabled
from stonks.store.state import SqliteState

#: What each approval level lets a portfolio open.
LEVEL_TEXT: dict[str, str] = {
    "none": "No option order opens. Closes still go out.",
    "covered": "Covered calls, cash-secured puts, long calls and puts, protective puts.",
    "spreads": "Everything in covered, plus verticals and iron condors.",
    "naked": "Everything in spreads, plus uncovered short puts. Naked calls stay refused.",
}


class OptionsLevelView(BaseModel):
    level: ApprovalLevel
    allows: str


class OptionsLiveView(BaseModel):
    """A portfolio's live options state. ``allowed`` is true only when the
    level is above ``none``, the stage is ``live_small`` or higher and no
    admin turned live options off."""

    portfolio_id: str
    enabled: bool = Field(
        description="False when an admin turned live options off for the whole install"
    )
    stage: str | None
    level: ApprovalLevel
    allowed: bool
    reasons: list[str]
    reason: str | None = Field(None, description="why the level was set")
    updated_at: UtcDatetime | None = None
    updated_by: str | None = None
    levels: list[OptionsLevelView]
    auto_approve_closes: bool
    expiry_action: str
    close_sessions: int
    #: Which listed options trade live: US listed only (REQ-ADV-OPTLIVE-14).
    markets: str = US_ONLY
    #: The same limit said for an account held in the EU or the UK
    #: (``None`` for a US account or no account profile yet).
    region_note: str | None = None


class OptionsApprovalUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: ApprovalLevel
    reason: str = Field(min_length=1, max_length=500)


class OptionsLiveService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def view(self, principal: Principal, portfolio_id: str) -> OptionsLiveView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            self._owned(state, principal, portfolio_id)
            return self._view(state, portfolio_id)

    def set_level(
        self, principal: Principal, portfolio_id: str, body: OptionsApprovalUpdate
    ) -> OptionsLiveView:
        require(principal, Permission.LIVE_MANAGE)
        with self._ctx.state() as state:
            self._owned(state, principal, portfolio_id)
            try:
                set_approval(
                    state, portfolio_id, body.level, actor=principal.actor, reason=body.reason
                )
            except ApprovalError as exc:
                raise ValidationError(str(exc)) from exc
            return self._view(state, portfolio_id)

    def _view(self, state: SqliteState, portfolio_id: str) -> OptionsLiveView:
        settings = self._ctx.settings.production.options
        from stonks.accounts.rules.profiles import get_profile

        approval = get_approval(state, portfolio_id)
        profile = get_profile(state, portfolio_id)
        stage = get_stage(state, portfolio_id) if stages_enabled(state) else None
        gate = options_live_state(
            settings.live,
            stage,
            approval.level,
            quotes=option_quotes_answer(state, portfolio_id),
        )
        return OptionsLiveView(
            portfolio_id=portfolio_id,
            enabled=settings.live,
            stage=stage,
            level=approval.level,
            allowed=gate.allowed,
            reasons=list(gate.reasons),
            reason=approval.reason,
            updated_at=datetime.fromisoformat(approval.updated_at) if approval.updated_at else None,
            updated_by=approval.updated_by,
            levels=[OptionsLevelView(level=lv, allows=LEVEL_TEXT[lv]) for lv in LEVELS],
            auto_approve_closes=settings.auto_approve_closes,
            expiry_action=settings.expiry.action,
            close_sessions=settings.expiry.close_sessions,
            region_note=region_note(profile.jurisdiction if profile else None),
        )

    @staticmethod
    def _owned(state: SqliteState, principal: Principal, portfolio_id: str) -> str:
        try:
            return owned_portfolio(state, principal.scope, portfolio_id).id
        except NotFound as exc:
            raise NotFoundError(str(exc)) from exc
