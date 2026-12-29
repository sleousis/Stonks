"""Pure helpers for the guarded write tools: previews and the live-trading
check. No I/O, no MCP types."""

from __future__ import annotations

from typing import Any, Literal

LiveState = Literal["off", "on", "unknown"]

CONFIRM_HINT = "Nothing was changed. Call again with confirm=true to apply."


def preview(
    *, warnings: list[str] | None = None, next_step: str = CONFIRM_HINT, **payload: Any
) -> dict[str, Any]:
    """The envelope a guarded write tool returns without ``confirm``.

    Key order is part of the output (assistants and snapshots read the
    JSON): the two flags, then ``payload`` in the order given, then
    ``warnings`` (left out when ``None``), then ``next_step``.
    """
    out: dict[str, Any] = {"preview": True, "applied": False, **payload}
    if warnings is not None:
        out["warnings"] = warnings
    out["next_step"] = next_step
    return out


def applied(**payload: Any) -> dict[str, Any]:
    """The envelope a guarded write tool returns once ``confirm`` applied it:
    the two flags, then ``payload`` in the order given."""
    return {"preview": False, "applied": True, **payload}


def live_trading_state(info: Any) -> LiveState:
    """Whether a trading run now would place real-money orders.

    Reads the ``GET /api/brokers`` payload (``BrokerInfo``). The server
    answers in ``trades_real_money``, which counts the portfolios that trade
    through their own broker (``real_money_books``) as well as the system
    broker. ``"off"`` needs that answer to be no, and the system broker to be
    simulated or Alpaca's paper endpoint; a non-paper Alpaca broker is
    ``"on"`` whatever ``allow_live`` says. Anything else is ``"unknown"``,
    and callers treat unknown as unsafe (fail closed).
    """
    if not isinstance(info, dict):
        return "unknown"
    kind, paper = info.get("kind"), info.get("paper")
    real_money, books = info.get("trades_real_money"), info.get("real_money_books")
    live_broker = kind == "alpaca" and paper is False
    if real_money is True or live_broker or (isinstance(books, int) and books > 0):
        return "on"
    paper_broker = kind == "simulated" or (kind == "alpaca" and paper is True)
    if real_money is False and books == 0 and paper_broker:
        return "off"
    return "unknown"


def ingest_cancel_preview(job: dict[str, Any]) -> dict[str, Any]:
    """Preview of cancelling an ingest job (REQ-DATA-ING-8): what it was
    asked to fetch and what a cancel does at its status."""
    params = job.get("params") or {}
    tickers = params.get("tickers") or []
    status = job.get("status")
    warnings: list[str] = []
    if job.get("kind") != "ingest":
        warnings.append(f"job is a {job.get('kind')} job, not a data update; applying fails (404)")
    if status == "queued":
        warnings.append("the data update has not started: it will not run")
    elif status == "running":
        warnings.append(
            "the data update stops once the ticker in flight is stored; "
            "the tickers already stored stay in the lake"
        )
    else:
        warnings.append(f"the job already ended ({status}); applying fails (409)")
    return preview(
        job_id=job.get("id"),
        status=status,
        kind=params.get("kind"),
        source=params.get("source"),
        ticker_count=len(tickers),
        exchange=params.get("exchange"),
        warnings=warnings,
    )


def status_change_preview(strategy: dict[str, Any], new_status: str) -> dict[str, Any]:
    reports = [r for r in strategy.get("survival_reports") or [] if not r.get("not_needed")]
    passed = [r.get("test_id") for r in reports if r.get("passed")]
    failed = [r.get("test_id") for r in reports if not r.get("passed")]
    current = strategy.get("status")
    warnings: list[str] = []
    if current == new_status:
        warnings.append(f"strategy is already {new_status}; applying is a no-op")
    if new_status == "active":
        if failed:
            warnings.append(f"failed survival tests: {', '.join(map(str, failed))}")
        if not reports:
            warnings.append("no survival reports on record")
        warnings.append("active strategies are ranked and traded by the next trading run")
    return preview(
        strategy_id=strategy.get("id"),
        class_path=strategy.get("class_path"),
        params=strategy.get("params"),
        current_status=current,
        new_status=new_status,
        survival={"passed": passed, "failed": failed},
        warnings=warnings,
    )


def lab_registration_preview(request: dict[str, Any]) -> dict[str, Any]:
    """Preview of a lab run that registers its result (``register_strategy``
    or ``register_if_passes``): nothing queued."""
    if request.get("register_if_passes"):
        flag = "register_if_passes"
        warning = (
            "register_if_passes=true puts the tuned strategy on trial (a test book, "
            "never traded until approved) only if every robustness test passes"
        )
    else:
        flag = "register_strategy"
        warning = (
            "register_strategy=true puts the tuned strategy on trial (a test book, "
            "never traded until approved), whatever the verdict"
        )
    return preview(
        request=request,
        warnings=[warning],
        next_step="Nothing was queued. Call again with confirm=true to run and register, "
        f"or with {flag}=false to run only.",
    )


DraftAction = Literal["register", "enable", "disable"]

#: Registry status each Studio draft action leads to.
DRAFT_TARGET_STATUS: dict[str, str] = {
    "register": "shadow",
    "enable": "active",
    "disable": "shadow",
}

_DRAFT_FIELDS = ("id", "name", "kind", "status", "registered_strategy_id", "strategy_status")


def draft_preview(
    draft: dict[str, Any], action: DraftAction, strategy: dict[str, Any] | None
) -> dict[str, Any]:
    """Preview of registering, enabling or disabling a Studio draft.

    ``strategy`` is the registered strategy (with survival reports) for
    enable / disable, ``None`` when the draft is not registered. Source
    code is never echoed.
    """
    target = DRAFT_TARGET_STATUS[action]
    registered_as = draft.get("registered_strategy_id")
    warnings: list[str] = []
    strategy_preview: dict[str, Any] | None = None
    if action == "register":
        if registered_as:
            warnings.append(f"draft is already registered as {registered_as}; applying fails")
        warnings.append(
            "this puts a strategy on trial: it runs a test book, never traded until approved"
        )
        warnings.append(
            "a rule draft takes the survival reports of its newest lab run when that run passed "
            "on the same rules. Without one it starts with none, and approving it needs an "
            "override"
        )
        warnings.append(
            "everyone on this install will see its name, rules and results; only the draft is "
            "private"
        )
    elif not registered_as:
        warnings.append("draft is not registered; register it first (applying fails)")
    elif strategy is not None:
        full = status_change_preview(strategy, target)
        warnings.extend(full["warnings"])
        strategy_preview = {
            k: full[k] for k in ("strategy_id", "class_path", "current_status", "survival")
        }
    return preview(
        action=action,
        draft={k: draft.get(k) for k in _DRAFT_FIELDS},
        new_status=target,
        strategy=strategy_preview,
        warnings=warnings,
    )
