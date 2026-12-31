"""The catalog of settings an admin may edit in the console.

An allowlist: a key that is not here cannot be overridden. Each entry says
which group it sits in, a label and one line of help for the console (the
risk limits use the names of the trader's own Risk limits tab, and the
console shows fractions as percents), and
when a change takes effect: ``next_run`` for blocks that read settings on
every run (the trading run, its risk rules and notifier, and sign-up and
quotas, read on every request, and the assistant, read on every message),
``restart`` for the scheduler, which builds its job table when it starts.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from stonks.sandbox.boundary import code_strategies_blocked

Group = Literal[
    "risk",
    "trading",
    "notifications",
    "schedule",
    "accounts",
    "assistant",
    "intraday",
    "studio",
    "data",
]
Applies = Literal["next_run", "restart"]


@dataclass(frozen=True)
class EditableSetting:
    key: str
    group: Group
    label: str
    help: str
    applies: Applies = "next_run"
    #: Why a value is refused, in plain words, or ``None``: this machine
    #: cannot take it, or it is outside the bounds the console allows.
    refuses: Callable[[Any], str | None] | None = None


_RISK = "production.risk"
_RULES = f"{_RISK}.rules"

_STATIC: tuple[EditableSetting, ...] = (
    # ---- risk: the system policy every book starts from -----------------------
    EditableSetting(
        f"{_RISK}.enabled", "risk", "Risk limits on", "Turns the whole risk layer on or off."
    ),
    EditableSetting(
        f"{_RISK}.max_weight_per_ticker",
        "risk",
        "Largest holding",
        "Most of a portfolio one ticker may take.",
    ),
    EditableSetting(
        f"{_RISK}.max_open_positions",
        "risk",
        "Open positions",
        "Most tickers held at once. Empty means no limit.",
    ),
    EditableSetting(
        f"{_RISK}.cash_buffer_fraction",
        "risk",
        "Cash to keep",
        "Part of a portfolio that stays in cash after buys.",
    ),
    EditableSetting(
        f"{_RISK}.min_order_notional",
        "risk",
        "Smallest order",
        "Buys worth less than this are skipped.",
    ),
    EditableSetting(
        f"{_RULES}.circuit_breaker.max_day_loss",
        "risk",
        "Daily loss limit",
        "Stops new buys for the rest of the day after this loss since the last run. "
        "Empty turns it off.",
    ),
    EditableSetting(
        f"{_RULES}.circuit_breaker.max_month_loss",
        "risk",
        "Monthly loss limit",
        "Stops new buys after this loss since the month began. Empty turns it off.",
    ),
    EditableSetting(
        f"{_RULES}.circuit_breaker.max_week_loss",
        "risk",
        "Weekly loss limit",
        "Stops new buys after this loss over the last five runs. Empty turns it off.",
    ),
    EditableSetting(
        f"{_RULES}.circuit_breaker.max_drawdown_halt",
        "risk",
        "Drop from the peak that halts buys",
        "Stops new buys until an admin clears it. Empty turns it off.",
    ),
    EditableSetting(
        f"{_RULES}.circuit_breaker.cooldown",
        "risk",
        "Breaker cooldown",
        "How long a tripped loss limit keeps new buys stopped.",
    ),
    EditableSetting(
        f"{_RULES}.drawdown_scaling.schedule",
        "risk",
        "Size down in a drawdown",
        "Pairs of a drop from the peak and the size of new buys, as fractions. "
        "[[0.1, 0.5]] halves new buys after a 10% drop.",
    ),
    EditableSetting(
        f"{_RULES}.sector_cap.max_weight_per_sector",
        "risk",
        "Most in one sector",
        "Most of a portfolio one sector may take. Empty means no limit.",
    ),
    EditableSetting(
        f"{_RULES}.max_holding.max_holding_bars",
        "risk",
        "Longest hold",
        "Sells a position held this many days. Empty means no limit.",
    ),
    EditableSetting(
        f"{_RULES}.operational_halt.max_bar_age_days",
        "risk",
        "Stale data halt",
        "Stops new buys when the newest price is older than this many days. Empty is off.",
    ),
    # ---- trading run ---------------------------------------------------------------
    EditableSetting(
        "production.universe",
        "trading",
        "Trading universe",
        "The tickers the trading run looks at: a stored universe, or a list of tickers.",
    ),
    EditableSetting(
        "production.model_books",
        "trading",
        "Test books",
        "Which strategies keep a test book.",
    ),
    EditableSetting(
        "production.initial_cash",
        "trading",
        "Starting cash",
        "Cash a new paper portfolio and a new test book start with.",
    ),
    EditableSetting(
        "production.max_price_staleness_days",
        "trading",
        "Oldest usable price",
        "Prices older than this many days are not used to buy.",
    ),
    # ---- notifications -----------------------------------------------------------
    EditableSetting(
        "notify.min_level",
        "notifications",
        "Lowest alert level sent",
        "Alerts below this level are only stored.",
    ),
    EditableSetting(
        "notify.backends",
        "notifications",
        "Where system alerts go",
        "Where operator alerts go.",
    ),
)

_SIGNUP = "accounts.signup"
_QUOTAS = "accounts.quotas"

#: "Sign-up and quotas" (open sign-up, docs/signup.md). Read on every
#: request, so a change applies within the settings poll.
_ACCOUNTS: tuple[EditableSetting, ...] = (
    EditableSetting(
        f"{_SIGNUP}.mode",
        "accounts",
        "Sign-up",
        "open: anyone may create an account. approval: an admin approves each one. "
        "closed: only admins create accounts. Empty: open when HTTPS and email work, "
        "approval otherwise. Open without both works as approval.",
    ),
    EditableSetting(
        f"{_SIGNUP}.default_role",
        "accounts",
        "Role of a new account",
        "viewer or trader. Sign-up never grants admin.",
    ),
    EditableSetting(
        f"{_SIGNUP}.disposable_email",
        "accounts",
        "Throwaway email addresses",
        "block refuses addresses at known disposable email providers.",
    ),
    EditableSetting(
        f"{_SIGNUP}.blocked_domains", "accounts", "Blocked email domains", "Always refused."
    ),
    EditableSetting(
        f"{_SIGNUP}.allowed_domains",
        "accounts",
        "Allowed email domains",
        "When set, only these domains may sign up.",
    ),
    EditableSetting(
        f"{_SIGNUP}.max_new_accounts_per_day",
        "accounts",
        "New accounts a day",
        "Past this, new accounts wait for an admin and admins get one alert. Empty means no limit.",
    ),
    EditableSetting(
        f"{_SIGNUP}.alert_per_day",
        "accounts",
        "Sign-up alert",
        "Past this many new accounts in 24 hours, admins get one high alert. "
        "Nothing waits for it. Empty means no alert.",
    ),
    EditableSetting(
        f"{_SIGNUP}.per_ip_per_hour",
        "accounts",
        "Sign-ups per address an hour",
        "From one IP. Empty means no limit.",
    ),
    EditableSetting(
        f"{_SIGNUP}.per_ip_per_day",
        "accounts",
        "Sign-ups per address a day",
        "From one IP. Empty means no limit.",
    ),
    EditableSetting(
        f"{_SIGNUP}.emails_per_address_per_hour",
        "accounts",
        "Account emails an hour",
        "Confirm, reset and already-registered emails to one address. Empty means no limit.",
    ),
    EditableSetting(
        f"{_SIGNUP}.emails_per_address_per_day",
        "accounts",
        "Account emails a day",
        "Confirm, reset and already-registered emails to one address. Empty means no limit.",
    ),
    EditableSetting(
        f"{_SIGNUP}.verify_link_hours", "accounts", "Confirm link lifetime", "In hours."
    ),
    EditableSetting(
        f"{_SIGNUP}.resend_per_hour",
        "accounts",
        "Confirm links an hour",
        "New confirm links one account may ask for in an hour.",
    ),
    EditableSetting(
        f"{_SIGNUP}.reset_link_minutes", "accounts", "Reset link lifetime", "In minutes."
    ),
    EditableSetting(
        f"{_SIGNUP}.invite_link_hours", "accounts", "Invite link lifetime", "In hours."
    ),
    EditableSetting(
        f"{_SIGNUP}.recovery_link_hours",
        "accounts",
        "Lost second factor link lifetime",
        "In hours.",
    ),
    EditableSetting(
        f"{_SIGNUP}.recovery_wait_hours",
        "accounts",
        "Lost second factor wait",
        "Hours between a confirmed request and the reset. A signed-in session can cancel it.",
    ),
    EditableSetting(
        f"{_SIGNUP}.unverified_days",
        "accounts",
        "Unconfirmed accounts kept",
        "Days before an account whose email was never confirmed is deleted.",
    ),
    EditableSetting(
        f"{_SIGNUP}.captcha",
        "accounts",
        "Captcha",
        "none or turnstile. Its private key is set on the server, not here.",
    ),
    EditableSetting(
        f"{_SIGNUP}.captcha_site_key", "accounts", "Captcha site key", "The provider's public key."
    ),
    EditableSetting(
        f"{_SIGNUP}.notify_admins",
        "accounts",
        "Tell admins about",
        "approval_only: accounts waiting for approval. every_account: every new one.",
    ),
    EditableSetting(
        f"{_SIGNUP}.contact_email",
        "accounts",
        "Contact email",
        "Shown to everyone on the public contact page, for questions about Stonks or "
        "personal data. Empty: the page says none is set.",
    ),
    EditableSetting(
        f"{_SIGNUP}.terms_version",
        "accounts",
        "Terms version",
        "Raise it after changing the terms: everyone accepts again.",
    ),
    EditableSetting(
        f"{_SIGNUP}.privacy_version",
        "accounts",
        "Privacy notice version",
        "Raise it after changing the notice: everyone accepts again.",
    ),
    EditableSetting(
        f"{_SIGNUP}.risk_version",
        "accounts",
        "Risk notice version",
        "Raise it after changing the notice: everyone accepts again.",
    ),
    EditableSetting(
        f"{_QUOTAS}.lab_jobs_per_day",
        "accounts",
        "Lab runs a day",
        "Backtests, lab runs and sweeps one person starts. Empty means no limit.",
    ),
    EditableSetting(
        f"{_QUOTAS}.lab_jobs_running",
        "accounts",
        "Lab runs at once",
        "Queued or running for one person. Empty means no limit.",
    ),
    EditableSetting(
        f"{_QUOTAS}.vendor_credits_per_day",
        "accounts",
        "Data credits a day",
        "EODHD credits one person's data fetches may spend. Empty means no limit.",
    ),
    EditableSetting(
        f"{_QUOTAS}.price_alerts_active",
        "accounts",
        "Price alerts on",
        "Per person. Empty means no limit.",
    ),
    EditableSetting(
        f"{_QUOTAS}.screen_alerts_active",
        "accounts",
        "Screen alerts on",
        "Per person. Empty means no limit.",
    ),
    EditableSetting(
        f"{_QUOTAS}.assistant_messages_per_day",
        "accounts",
        "Assistant messages a day",
        "Per person. Empty means no limit.",
    ),
    EditableSetting(
        f"{_QUOTAS}.portfolios_active",
        "accounts",
        "Portfolios",
        "Per person, not counting archived ones. Empty means no limit.",
    ),
    EditableSetting(
        f"{_QUOTAS}.subscriptions_active",
        "accounts",
        "Strategy follows on",
        "Per person, across all portfolios. Empty means no limit.",
    ),
    EditableSetting(
        f"{_QUOTAS}.data_exports_per_day",
        "accounts",
        "Data exports a day",
        "Per person. Empty means no limit.",
    ),
)

_ASSISTANT = "assistant"

#: The AI assistant (docs/assistant.md). Read on every message, so a change
#: applies to the next one. The model list stays in the TOML. A remote
#: base_url still needs an admin's acceptance before any chat runs.
_ASSISTANT_SETTINGS: tuple[EditableSetting, ...] = (
    EditableSetting(
        f"{_ASSISTANT}.envelope.live_suggestions",
        "assistant",
        "Chat drafts for live portfolios",
        "Off until the chat's first soak period ends: it drafts orders for paper "
        "portfolios only. Turning it on ends the soak period; the reason is audited.",
    ),
    EditableSetting(
        f"{_ASSISTANT}.base_url",
        "assistant",
        "Model server address",
        "The OpenAI-compatible address of the model server, for Ollama "
        "http://127.0.0.1:11434/v1. Blank turns the assistant off. A server outside this "
        "network needs an admin's acceptance first.",
    ),
    EditableSetting(
        f"{_ASSISTANT}.model",
        "assistant",
        "Default model",
        "The model a new chat starts on: gemma or qwen from the model list, or a name the "
        "server serves. Each person can switch per chat.",
    ),
    EditableSetting(
        f"{_ASSISTANT}.thinking_default",
        "assistant",
        "Thinking by default",
        "off answers at once. on lets models that can think reason first: slower, and the "
        "chat shows the thinking folded away. Each person can switch per message.",
    ),
    EditableSetting(
        f"{_ASSISTANT}.max_tokens",
        "assistant",
        "Answer length",
        "The longest answer the model writes per step, in model text units of about 4 "
        "characters. Thinking gets its own room on top.",
    ),
    EditableSetting(
        f"{_ASSISTANT}.thinking_allowed",
        "assistant",
        "Allow thinking",
        "Off turns thinking off for every chat, whatever a person picks. The chat then says "
        "thinking is turned off by your admin.",
    ),
    EditableSetting(
        f"{_ASSISTANT}.think_timeout_seconds",
        "assistant",
        "Thinking time limit (s)",
        "Longest a model thinks in one step. Past it the chat asks for the answer without "
        "more thinking and says so.",
    ),
    EditableSetting(
        f"{_ASSISTANT}.lock_to_default",
        "assistant",
        "Lock chats to the default model",
        "On: every chat uses the default model and the others show as locked. Stops slow "
        "model switches when several people chat at once.",
    ),
    EditableSetting(
        f"{_ASSISTANT}.research.model_cutoff",
        "assistant",
        "Default model's training cutoff",
        "A date (YYYY-MM-DD). Research validates only on data after it. Leave it blank to "
        "use the model's own cutoff; a model without one cannot run research.",
    ),
)

#: Trigger fields an admin may change per job, by trigger type. A session
#: job's label names its edge: "minutes after the close".
_TRIGGER_FIELDS: dict[str, tuple[str, str, str]] = {
    "session": ("offset_minutes", "Minutes after the {anchor}", "A negative number runs it "
                "before."),
    "daily": ("at", "Time of day", "The time the job runs, in the job's time zone (HH:MM)."),
    "interval": ("every_minutes", "Every how many minutes", "How often the job runs."),
}  # fmt: skip


def _job_settings(settings: Any) -> list[EditableSetting]:
    scheduler = getattr(settings, "scheduler", None)
    out: list[EditableSetting] = []
    for job in getattr(scheduler, "jobs", None) or []:
        base = f"scheduler.jobs.{job.name}"
        out.append(
            EditableSetting(
                f"{base}.enabled",
                "schedule",
                f"{job.name}: on",
                "Whether the scheduler runs this job.",
                "restart",
            )
        )
        field = _TRIGGER_FIELDS.get(getattr(job.trigger, "type", ""))
        if field is not None:
            name, label, text = field
            label = label.format(anchor=getattr(job.trigger, "anchor", "close"))
            out.append(
                EditableSetting(f"{base}.trigger.{name}", "schedule", f"{job.name}: {label.lower()}",
                                text, "restart")
            )  # fmt: skip
    return out


#: The intraday and live options switches (owner decision ADV11,
#: REQ-ADV-XC-2): admin only with a fresh second factor like every key
#: here, each change audited with the old and new value and a reason.
_INTRADAY: tuple[EditableSetting, ...] = (
    EditableSetting(
        "streaming.enabled",
        "intraday",
        "Real-time prices on",
        "Streams real-time prices for the holder of the data key: screens, price alerts and "
        "intraday portfolios. Off, everything runs on end-of-day prices.",
    ),
    EditableSetting(
        "engine.enabled",
        "intraday",
        "Intraday trading on",
        "Lets people's intraday portfolios trade. Off, none of them starts before the next "
        "open. One that already runs today stops at its own time.",
    ),
    EditableSetting(
        "production.options.live",
        "intraday",
        "Real-money options allowed",
        "Each trader turns real-money options on for their own portfolio. Off stops every new "
        "option position on this install. Closes always go out.",
    ),
    EditableSetting(
        "raw_trades.keep",
        "intraday",
        "Keep raw trades and quotes",
        "Saves every trade and quote the price stream sends for the tickers chosen below. "
        "Tests of intraday strategies can then fill at real trades.",
    ),
    EditableSetting(
        "raw_trades.tickers",
        "intraday",
        "Tickers to keep raw trades for",
        "At most 20. The price stream must follow them too.",
    ),
    EditableSetting(
        "raw_trades.max_days",
        "intraday",
        "Days of raw trades to keep",
        "A new day pushes out the oldest one, also a day fetched by hand.",
    ),
    EditableSetting(
        "raw_trades.max_gb",
        "intraday",
        "Disk space for raw trades (GB)",
        "The oldest days go first. When today alone passes it, only this store stops.",
    ),
)


#: The code strategies switch (REQ-STRAT-CODE-2): admin only with a fresh
#: second factor, audited with a reason. The Studio and the class path hook
#: of registered code strategies read it on every use, so no restart.
_STUDIO: tuple[EditableSetting, ...] = (
    EditableSetting(
        "api.allow_code_strategies",
        "studio",
        "Python strategies on",
        "Lets traders and the assistant write strategies in Python. The code runs in a "
        "locked-down sandbox without the server's keys, the network or the data. "
        "Works only when Stonks runs on Linux, as in its Docker image. "
        "A code strategy already loaded stays loaded until the next restart.",
        refuses=lambda value: code_strategies_blocked() if value else None,
    ),
)


def _disk_pct_refused(value: float) -> str | None:
    return None if 1 <= value <= 50 else "Pick a percent from 1 to 50."


def _disk_gb_refused(value: float) -> str | None:
    return None if 5 <= value < math.inf else "Pick 5 GB or more."


#: The data plan (REQ-DATA-LOSS-5, REQ-DATA-GOV-4): its end date, for the
#: admins' reminders, and its licence class. Read on every run. And the
#: free disk floor (REQ-OPS-HLT-9, REQ-DATA-BF-15), read by every health
#: check and before every backfill batch.
_DATA: tuple[EditableSetting, ...] = (
    EditableSetting(
        "ensure.plan_ends.eodhd",
        "data",
        "EODHD plan ends on",
        "The day your EODHD plan ends, as YYYY-MM-DD. Admins get a reminder 30, 7 and 1 days "
        "before. Leave it blank when the plan does not end.",
    ),
    EditableSetting(
        "sources.eodhd.licence",
        "data",
        "EODHD licence",
        "A personal plan serves your family only. A commercial plan may serve other people. "
        "Settings warn you when sign-up is open on a personal plan.",
    ),
    EditableSetting(
        "production.health.min_free_disk_pct",
        "data",
        "Free disk to keep (%)",
        "Below this percent of free space the health check fails and the backfill pauses. "
        "From 1 to 50. A paused backfill waits until an admin resumes it.",
        refuses=_disk_pct_refused,
    ),
    EditableSetting(
        "production.health.min_free_disk_gb",
        "data",
        "Free disk to keep (GB)",
        "The same floor in gigabytes, 5 or more. The disk must stay above both.",
        refuses=_disk_gb_refused,
    ),
)


def editable_settings(settings: Any) -> list[EditableSetting]:
    """Every key an admin may override, the schedule's jobs included."""
    return [
        *_STATIC,
        *_ACCOUNTS,
        *_ASSISTANT_SETTINGS,
        *_INTRADAY,
        *_STUDIO,
        *_DATA,
        *_job_settings(settings),
    ]


def find_setting(settings: Any, key: str) -> EditableSetting | None:
    """The catalog entry for ``key``, or ``None`` when it is not editable."""
    return next((s for s in editable_settings(settings) if s.key == key), None)
