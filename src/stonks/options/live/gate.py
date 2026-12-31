"""The one gate every live option order passes (roadmap 17.8).

An option order may **open** a position only when:

1. no admin turned live options off for the whole install
   (``[production.options] live = false``);
2. the portfolio's live stage is ``live_small`` or higher;
3. its options approval level is above ``none``, which only its own
   trader sets (REQ-LEAD-OPT-5).
4. The broker's last answer for option quotes was not empty
   (REQ-ADV-OPTLIVE-12: without the IBKR options data add-on the quotes
   come back empty, and an open is refused as "no option quotes").

The structure itself (covered, spread, naked) is checked against the level
by the ``short_option_guard`` rule. A **close** always passes (P28): a
demoted book, or one whose switch was turned off, can still wind down.

:func:`options_live_state` is pure. :func:`gate_lookup` reads the four
inputs at each call, so a change takes effect on the next order. The
broker adapter calls it before it sends any option order.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from stonks.logging import get_logger
from stonks.options.live.approval import DEFAULT_LEVEL, ApprovalLevel, get_approval
from stonks.production.live.stages import REAL_MONEY
from stonks.store.state import SqliteState

_log = get_logger("stonks.options.live.gate")


@dataclass(frozen=True)
class OptionsLiveState:
    """Where a portfolio stands for live options."""

    #: ``[production.options] live``: ``False`` when an admin turned live
    #: options off for the whole install.
    enabled: bool
    #: The portfolio's live stage (``None``: unknown).
    stage: str | None
    level: ApprovalLevel
    #: Why an option order may not open (empty: it may).
    reasons: tuple[str, ...] = ()

    @property
    def allowed(self) -> bool:
        return not self.reasons

    @property
    def refusal(self) -> str | None:
        """One sentence naming every missing condition, or ``None``."""
        if not self.reasons:
            return None
        return "options may not open here: " + ", and ".join(self.reasons)


#: Live options trade only US listed options: the broker adapter refuses an
#: option on any other listing (REQ-ADV-OPTLIVE-14).
US_ONLY = "Live options trade US listed options only, whatever the account's region."

_REGION_NAME = {"eu": "the EU", "uk": "the UK"}


def region_note(jurisdiction: str | None) -> str | None:
    """The US-only limit said for an account held outside the US (``None``
    for a US account or no account profile yet)."""
    from stonks.core.jurisdictions import rules_region

    if jurisdiction is None:
        return None
    region = rules_region(jurisdiction)
    if region == "us":
        return None
    return (
        f"This account is held in {_REGION_NAME[region]} ({region.upper()}). Live options here"
        " still trade US listed options only: options listed on European exchanges, such as"
        " Eurex, are not supported."
    )


#: The refusal while the broker sends no option quotes (REQ-ADV-OPTLIVE-12).
NO_OPTION_QUOTES = (
    "no option quotes: the broker sent none, so its options market data"
    " (the IBKR options data add-on) may be missing"
)


def options_live_state(
    enabled: bool, stage: str | None, level: ApprovalLevel, *, quotes: bool | None = None
) -> OptionsLiveState:
    """``quotes``: whether option quotes came back the last time the broker
    was asked (``None``: never asked, which does not refuse)."""
    reasons: list[str] = []
    if quotes is False:
        reasons.append(NO_OPTION_QUOTES)
    if not enabled:
        reasons.append(
            "real-money options are turned off for the whole install by an admin (System settings)"
        )
    if stage not in REAL_MONEY:
        reasons.append(f"the portfolio is at stage {stage or 'unknown'}, not live_small or higher")
    if level == "none":
        reasons.append("the options approval level is none")
    return OptionsLiveState(enabled=enabled, stage=stage, level=level, reasons=tuple(reasons))


OFF = options_live_state(False, None, DEFAULT_LEVEL)

#: What the broker asks before an option order: the portfolio's state now.
OptionsGate = Callable[[], OptionsLiveState]


def configured_live() -> bool:
    """``[production.options] live`` from the settings files, the
    environment and the console overrides (an admin's switch, ADV11).
    Any failure reads as off."""
    try:
        from stonks.config import load_settings
        from stonks.config_overrides import with_overrides

        return bool(with_overrides(load_settings()).production.options.live)
    except Exception as exc:  # a broken config never turns options on
        _log.warning("options.live.settings_unreadable", error=str(exc))
        return False


def option_quotes_answer(state: SqliteState, portfolio_id: str) -> bool | None:
    """Whether option quotes came back the last time the broker was asked
    for this portfolio (``None``: never asked)."""
    from stonks.execution.brokers.capability_checks import OPTION_QUOTES, last_check

    check = last_check(state, portfolio_id, OPTION_QUOTES)
    return None if check is None else check.available


def gate_lookup(
    state: SqliteState,
    portfolio_id: str,
    live: Callable[[], bool] = configured_live,
) -> OptionsGate:
    """The gate of ``portfolio_id``: the switch, its stage and its level,
    read at each call. Anything unreadable reads as closed."""

    def lookup() -> OptionsLiveState:
        from stonks.production.live.stages import get_stage, stages_enabled

        try:
            enabled = bool(live())
            stage = get_stage(state, portfolio_id) if stages_enabled(state) else None
            level = get_approval(state, portfolio_id).level
            quotes = option_quotes_answer(state, portfolio_id)
        except Exception as exc:
            _log.warning("options.live.gate_unreadable", portfolio_id=portfolio_id, error=str(exc))
            return options_live_state(False, None, DEFAULT_LEVEL)
        return options_live_state(enabled, stage, level, quotes=quotes)

    return lookup
