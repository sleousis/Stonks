"""Previews for the chat's confirm cards (CHAT-GENUI-15, CHAT-GENUI-21).

A price alert shows the instrument the server resolved, the level with its
direction and currency, and the channels the person's own switches send a
price alert to. A lab run, sweep or research session shows its trial budget
and a duration estimated from the machine's recent lab runs, and the card
says it shares the machine with the model.

Every figure comes from the server, never from the model's words. A busy
lake or a missing row only leaves a line out: the card always shows.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from datetime import datetime
from typing import Any

from stonks.logging import get_logger
from stonks.notify.channels import channel_defaults, offered_channel_names
from stonks.notify.prefs import PreferenceStore
from stonks.store.state import SqliteState

_log = get_logger("stonks.app.assistant_previews")

#: Channel names in everyday words; the in-app feed always gets a row.
CHANNEL_WORDS: dict[str, str] = {
    "webpush": "Push",
    "smtp": "Email",
    "telegram": "Telegram",
    "webhook": "Webhook",
}

_CONDITION_WORDS = {
    "crosses_above": "Rises above {level}",
    "crosses_below": "Falls below {level}",
}

_EVENT_WORDS = {
    "earnings_within": "Reports earnings within {days} days",
    "ex_dividend_within": "Goes ex-dividend within {days} days",
}

#: The recent finished lab runs an estimate is taken from.
RECENT_RUNS = 20


def _line(label: str, value: str, *, mono: bool = False) -> dict[str, Any]:
    return {"label": label, "value": value, "mono": mono}


def _level(level: Any, currency: str | None) -> str:
    try:
        text = f"{float(level):,.2f}"
    except (TypeError, ValueError):
        return str(level)
    return f"{text} {currency}" if currency else text


def alert_channels(state: SqliteState, user_id: str) -> list[str]:
    """The channels the person's switches send a price alert to, in words,
    the in-app feed first."""
    prefs = PreferenceStore(state)
    defaults = channel_defaults()
    out = ["In the app"]
    for name in offered_channel_names():
        if name == "log":  # an operator's debugging aid, not a place people read
            continue
        default = defaults.get(name, (False, False))[0]
        if prefs.enabled(user_id, "price_alert", name, default=default):
            out.append(CHANNEL_WORDS.get(name, name.replace("_", " ").capitalize()))
    return out


def instrument_line(lake: Any, ticker: str) -> tuple[str, str | None]:
    """``("AAPL.US, Apple Inc", "USD")`` from the lake, or the ticker with a
    note and no currency when the lake does not know it."""
    rows = lake.sql(
        "SELECT name, currency FROM instruments WHERE id = ? LIMIT 1", [ticker]
    ).to_dict("records")
    if not rows:
        return f"{ticker} (not found in Stonks)", None
    name = rows[0].get("name")
    currency = rows[0].get("currency")
    text = f"{ticker}, {name}" if isinstance(name, str) and name.strip() else ticker
    return text, currency if isinstance(currency, str) and currency.strip() else None


def price_alert_preview(
    state: SqliteState,
    user_id: str,
    arguments: Mapping[str, Any],
    *,
    lake: Callable[[], AbstractContextManager[Any]] | None = None,
) -> dict[str, Any]:
    """The lines of a price alert card: instrument, condition, how often,
    and the channels (CHAT-GENUI-15)."""
    lines: list[dict[str, Any]] = []
    currency: str | None = None
    ticker = str(arguments.get("ticker") or "").strip().upper()
    if ticker:
        value = ticker
        if lake is not None:
            try:
                with lake() as handle:
                    value, currency = instrument_line(handle, ticker)
            except Exception as exc:  # a busy lake leaves the plain ticker
                _log.warning("assistant_previews.lake_unavailable", error=type(exc).__name__)
        lines.append(_line("Instrument", value))
    elif arguments.get("watchlist_id"):
        rows = state.sql(
            "SELECT name FROM watchlists WHERE id = ? AND owner_id = ?",
            [str(arguments["watchlist_id"]), user_id],
        )
        name = rows[0]["name"] if rows else str(arguments["watchlist_id"])
        lines.append(_line("Instrument", f"Every ticker on the watchlist {name}"))
    condition = str(arguments.get("condition") or "")
    if condition in _CONDITION_WORDS:
        lines.append(
            _line(
                "When",
                _CONDITION_WORDS[condition].format(level=_level(arguments.get("level"), currency)),
                mono=False,
            )
        )
    elif condition == "moves_pct" and arguments.get("pct") is not None:
        days = arguments.get("window_days") or 1
        lines.append(_line("When", f"Moves {arguments.get('pct')}% within {days} days"))
    elif condition in _EVENT_WORDS and arguments.get("days_ahead") is not None:
        lines.append(
            _line("When", _EVENT_WORDS[condition].format(days=arguments["days_ahead"]), mono=False)
        )
    every = "Before every one" if condition in _EVENT_WORDS else "Every time, after a cooldown"
    trigger = every if arguments.get("trigger_mode") == "every" else "Once"
    lines.append(_line("Fires", trigger))
    lines.append(_line("Sent to", ", ".join(alert_channels(state, user_id))))
    return {"lines": lines}


def _trials(name: str, arguments: Mapping[str, Any], research_max_trials: int) -> int:
    if name == "start_research":
        asked = arguments.get("max_trials")
        return min(int(asked), research_max_trials) if asked else research_max_trials
    budget = int(arguments.get("budget") or 20)
    if name == "run_sweep":
        strategies = arguments.get("strategies")
        if isinstance(strategies, list) and strategies:
            return budget * len(strategies)  # pyright: ignore[reportUnknownArgumentType]
    return budget


def seconds_per_trial(state: SqliteState, *, recent: int = RECENT_RUNS) -> float | None:
    """The median seconds one trial took over the machine's recent finished
    lab runs, or None when there are none."""
    rows = state.sql(
        "SELECT started_at, finished_at, budget FROM lab_runs"
        " WHERE finished_at IS NOT NULL AND budget > 0 ORDER BY finished_at DESC LIMIT ?",
        [recent],
    )
    rates: list[float] = []
    for r in rows:
        try:
            took = (
                datetime.fromisoformat(r["finished_at"]) - datetime.fromisoformat(r["started_at"])
            ).total_seconds()
        except (TypeError, ValueError):
            continue
        if took > 0:
            rates.append(took / int(r["budget"]))
    return statistics.median(rates) if rates else None


def heavy_job_preview(
    state: SqliteState,
    name: str,
    arguments: Mapping[str, Any],
    *,
    research_max_trials: int,
) -> dict[str, Any]:
    """The trial budget and estimated duration of a heavy job (CHAT-GENUI-21).
    The lines stay the arguments; only the job estimate is added."""
    trials = _trials(name, arguments, research_max_trials)
    per = seconds_per_trial(state)
    estimate = round(per * trials, 1) if per is not None else None
    return {"job": {"trials": trials, "estimatedSeconds": estimate}}
