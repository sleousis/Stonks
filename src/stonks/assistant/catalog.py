"""Which MCP tools the assistant may see, grouped for small models
(roadmap 20.4, CHAT-MCP-2 to -5).

Small open-source models pick tools badly from a list of a hundred. The
assistant starts with a default set of about twenty tools and turns other
categories on when it needs them (``enable_tool_category``). One request
carries at most :data:`MAX_REQUEST_SCHEMAS` tool schemas: with many
categories on, the newest ones win and an older one waits until it is
turned on again.

The categories are the hand-made lists below plus the read tools the MCP
annotations and toolsets give (:func:`derive_categories`): a tool marked
``readOnlyHint`` and not ``destructiveHint`` in a toolset of
:data:`GROUP_CATEGORIES` joins that toolset's category. Writes are never
derived. A write reaches the chat only from the hand-made lists, after a
review of what an admin could reach with it (:data:`REVIEWED_WRITES`).

Placing, changing or cancelling orders directly, ticks, strategy status
changes and broker actions are in no category. With order tools on, the
assistant may only draft an order (``draft_order``), which a person
approves in the web app.

Writes that only touch research data run without asking
(:data:`RESEARCH_WRITES`). Every other write waits for the person's
confirmation in the chat.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Protocol

from stonks.assistant import compute, job_wait, tool_search
from stonks.assistant.model import ToolSpec
from stonks.logging import get_logger

_log = get_logger("stonks.assistant.catalog")

#: Tools every conversation starts with.
DEFAULT_TOOLS: frozenset[str] = frozenset(
    {
        "whoami",
        "get_portfolio",
        "list_portfolios",
        "get_pnl",
        "get_insights",
        "list_orders",
        "list_fills",
        "search_instruments",
        "get_bars",
        "list_watchlists",
        "list_strategies",
        "get_strategy",
        "list_halts",
        "get_live_risk",
        "list_trade_decisions",
        "list_notifications",
        "list_price_alerts",
        "list_jobs",
        "wait_for_job",
    }
)

#: Categories the assistant can turn on, with a line for the model.
CATEGORIES: dict[str, tuple[str, frozenset[str]]] = {
    "portfolio": (
        "more about your books: snapshots, agreement, trading modes, cash flows, what they"
        " hold through funds, period reports and totals",
        frozenset(
            {
                "list_portfolio_snapshots",
                "get_strategy_agreement",
                "list_trading_modes",
                "list_cash_flows",
            }
        ),
    ),
    "plans": (
        "regular investing plans: a set amount into a mix or a followed strategy on a"
        " schedule. List, try, create, change, pause, skip, end and replay them",
        frozenset(
            {
                "list_plans",
                "get_plan",
                "list_plan_dates",
                "replay_plan",
                "get_plan_rebalance",
                "create_plan",
                "change_plan",
                "set_plan_state",
            }
        ),
    ),
    "journal": (
        "your trade journal and tax: trade costs, round trips, the P&L calendar, playbooks,"
        " tax settings, the tax year and exchange rates",
        frozenset(
            {
                "get_tca_summary",
                "list_trade_journal",
                "get_order_tca",
                "get_execution_quality",
                "list_round_trips",
                "get_pnl_calendar",
                "get_journal_breakdown",
                "get_tax_settings",
                "get_fx_rate",
            }
        ),
    ),
    "market": (
        "market data: a US company's accounts from its SEC filings with the last twelve months"
        " and ratios, the text of a filing to quote such as its risk factors, coverage, catalog, charts, watchlists, the price stream and engine status",
        frozenset(
            {
                "get_coverage",
                "get_catalog",
                "get_chart",
                "get_filed_accounts",
                "get_filing_text",
                "get_watchlist",
                "create_watchlist",
                "update_watchlist",
                "list_sources",
                "get_stream_status",
            }
        ),
    ),
    "options": (
        "options, read only: stored chains with Greeks, structures and their payoffs, the "
        "strategy catalog, and where a portfolio stands for live options",
        frozenset(
            {
                "list_option_underlyings",
                "get_option_chain",
                "list_option_strategies",
                "list_option_structures",
                "get_option_payoff",
                "get_options_live",
            }
        ),
    ),
    "strategies": (
        "strategies: history, approval checks, leaderboard, tear sheets, test book results",
        frozenset(
            {
                "get_strategy_history",
                "get_golive_report",
                "get_leaderboard",
                "get_tear_sheet",
                "list_subscriptions",
                "list_shadow_decisions",
                "list_shadow_pnl",
                "get_shadow_pnl",
            }
        ),
    ),
    "risk": (
        "risk: policy, your limits, daily and intraday risk snapshots, "
        "broker reconcile reports, and Stop trading (asks you first)",
        frozenset(
            {
                "get_risk_policy",
                "get_my_risk_limits",
                "list_risk_snapshots",
                "list_intraday_snapshots",
                "list_reconcile_reports",
                "get_reconcile_report",
                "engage_kill_switch",
            }
        ),
    ),
    "alerts": (
        "alerts: your feed, price alerts and when they fired, event alert switches, screen alerts",
        frozenset(
            {
                "list_alerts",
                "get_notification_preferences",
                "set_event_alerts",
                "list_price_alert_events",
                "create_price_alert",
                "update_price_alert",
                "delete_price_alert",
                "list_screen_alerts",
                "list_screen_alert_events",
                "set_screen_alert",
                "mark_notifications_read",
            }
        ),
    ),
    "studio": (
        "turn an idea in plain words into a strategy the person accepts, suggest a change to one, "
        "backtest it",
        frozenset(
            {
                "find_strategy_blocks",
                "propose_flow_edits",
                "get_flow_proposal",
                "get_draft_flow",
                "list_studio_templates",
                "get_studio_capabilities",
                "create_draft",
                "list_drafts",
                "get_draft",
                "list_draft_backtests",
                "get_draft_checks",
                "update_draft",
                "validate_draft",
                "run_draft_backtest",
                "run_draft_lab",
            }
        ),
    ),
    "lab": (
        "the lab: backtests, lab runs, sweeps, signal studies, research sessions and results",
        frozenset(
            {
                "run_backtest",
                "run_lab",
                "run_sweep",
                "run_signal_ic",
                "verify_lab_results",
                "get_job",
                "cancel_job",
                "list_survival_tests",
                "list_survival_presets",
                "list_lab_objectives",
                "list_lab_tuners",
                "list_cost_models",
                "list_ledger_runs",
                "get_ledger_run",
                "start_research",
                "list_research_sessions",
                "get_research_session",
            }
        ),
    ),
}

#: Toolset (MCP tool module) -> the category its read tools join
#: (CHAT-MCP-3). A toolset missing here gives the chat nothing new: orders,
#: execution, real money, broker connections, model versions, strategy
#: status and accounts stay out unless a hand-made list names a tool.
GROUP_CATEGORIES: dict[str, str] = {
    "reads": "system",
    "jobs": "lab",
    "research": "lab",
    "studio": "studio",
    "halts": "risk",
    "risk": "risk",
    "plans": "plans",
    "price_alerts": "alerts",
    "notifications": "alerts",
    "screen_alerts": "alerts",
    "tca": "journal",
    "journal": "journal",
    "tax": "journal",
    "cash_flows": "portfolio",
    "subscriptions": "portfolio",
    "insights": "portfolio",
    "decisions": "portfolio",
    "workspace": "market",
    "options": "options",
    "universes": "universes",
    "factors": "factors",
    "calendars": "calendars",
    "company": "company",
    "screener": "screener",
}

#: Reads of the mixed ``reads`` toolset that belong elsewhere.
TOOL_CATEGORIES: dict[str, str] = {
    "get_portfolio_totals": "portfolio",
    "get_market_breadth": "market",
    "get_price_check": "market",
    "list_listings": "universes",
    "list_indices": "universes",
    "get_index_members": "universes",
}

#: The line for the model of each category that only derived reads fill.
DERIVED_ABOUT: dict[str, str] = {
    "universes": "universes, read only: the stock lists strategies trade, their members"
    " over time, indices and what was listed on a day",
    "screener": "the screener, read only: saved screens, the metrics a screen can use,"
    " and running a screen",
    "factors": "factors, read only: the factor library, one factor's values, and checking"
    " a factor formula",
    "calendars": "calendars, read only: earnings, dividends, economic releases, news and"
    " earnings warnings",
    "company": "one company's stored figures, read only: its accounts (income statement,"
    " balance sheet, cash flow), insider trades, analyst ratings and estimates, and largest"
    " holders, also as known on a past day",
    "system": "how Stonks is running, read only: health, the schedule, data loads and"
    " backfill, quarantined prices, statement flags and trading runs",
}

#: Reads never derived, whatever their annotations say: other people's
#: details an admin sees (CHAT-MCP-5), and the long forms of the Studio: the
#: assistant finds blocks with ``find_strategy_blocks`` and suggests a change
#: with ``propose_flow_edits``, which checks it.
KEPT_OUT_READS: frozenset[str] = frozenset(
    {
        "list_signups",
        "get_block_catalogue",
        "get_flow_schema",
        "get_rule_schema",
        "validate_rule_spec",
        "check_flow",
        "get_strategy_flow",
        "get_flow_values",
        "estimate_draft_test",
    }
)

#: Order tools: offered only when the envelope turns them on.
ORDER_TOOLS: frozenset[str] = frozenset({"draft_order", "list_order_drafts"})

#: Never offered, whatever a category says: orders, trading runs, strategy
#: and model governance, broker actions, data loads (they spend the vendor
#: budget) and writes on the books. A person does these in the web app
#: (REQ-STRAT-XA-7, REQ-DATA-INT-4, REQ-BOOKS-ROLE-5, REQ-ADV-XC-12).
NEVER: frozenset[str] = frozenset(
    {
        "place_order",
        "change_order",
        "cancel_order",
        "run_tick",
        "promote_strategy",
        "shadow_strategy",
        "retire_strategy",
        "swap_model_version",
        "reject_model_version",
        "retrain_models",
        "register_draft",
        "enable_draft",
        "disable_draft",
        "sync_connection",
        "sync_all_connections",
        "confirm_rebalance",
        "set_execution_algo",
        "run_ingest",
        "ensure_universe_data",
        "refresh_universe",
        "import_index_history",
        "add_journal_note",
        "edit_journal_note",
    }
)

#: Registry changes the chat never makes: it offers a link instead (CHAT-GENUI-14).
REGISTRY_CHANGES: frozenset[str] = frozenset(
    {
        "register_draft",
        "promote_strategy",
        "shadow_strategy",
        "retire_strategy",
        "enable_draft",
        "disable_draft",
        "swap_model_version",
        "reject_model_version",
    }
)

_LINK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:\-]{0,119}$")


def registry_link(arguments: Mapping[str, Any]) -> str:
    """Where the person registers, promotes or retires by hand: the lab run
    when its id is known (that page carries Register), else the strategy,
    else the run ledger (CHAT-GENUI-14). Ids that are not plain are left out."""
    run_id = str(arguments.get("run_id") or "")
    if _LINK_ID.match(run_id) and ".." not in run_id:
        return f"/lab/ledger/{run_id}"
    strategy_id = str(arguments.get("strategy_id") or "")
    if _LINK_ID.match(strategy_id) and ".." not in strategy_id:
        return f"/strategies/{strategy_id}"
    return "/lab/ledger"


#: Arguments of offered tools that would register a strategy or load vendor
#: data. The model never sees them, and a call that sets one is refused.
HELD_BACK_ARGUMENTS: frozenset[str] = frozenset(
    {"register_strategy", "register_if_passes", "ensure_data"}
)


def refused_argument(arguments: Mapping[str, Any]) -> str | None:
    """The first held-back argument ``arguments`` turns on, or None."""
    return next((a for a in sorted(HELD_BACK_ARGUMENTS) if arguments.get(a)), None)


#: Writes that touch only research data or the person's own feed: they run
#: without asking (still counted by the rate limit). ``draft_order`` places
#: nothing: the person approves it in the web app. Left out on purpose:
#: ``update_draft`` and ``cancel_job`` (an admin reaches other people's
#: drafts and jobs), ``update_price_alert`` (it can switch alerts off) and
#: ``mark_notifications_read`` (an instruction hidden in tool data could mark
#: every alert read, halt and risk alerts included), ``create_price_alert``
#: (it waits on a preview of the instrument, level and channels,
#: CHAT-GENUI-15) and the heavy jobs in :data:`HEAVY_JOBS` (CHAT-GENUI-21).
RESEARCH_WRITES: frozenset[str] = frozenset(
    {
        "create_draft",
        "propose_flow_edits",
        "validate_draft",
        "run_draft_backtest",
        "run_backtest",
        "run_signal_ic",
        "draft_order",
    }
)

#: Writes that change nothing until the person accepts them, so text from
#: outside cannot do harm through them (REQ-FLOW-AI-1, -7). They stay offered
#: when such text locks the other writes (CHAT-SAFE-5).
SUGGESTIONS: frozenset[str] = frozenset({"propose_flow_edits"})

#: Writes that start a heavy job on the machine that hosts the model: a lab
#: run, a sweep or a research session always waits on a preview with the
#: trial budget and an estimated duration (CHAT-GENUI-21).
HEAVY_JOBS: frozenset[str] = frozenset({"run_lab", "run_sweep", "start_research", "run_draft_lab"})


def runs_without_asking(name: str, arguments: Mapping[str, Any]) -> bool:
    """Whether the write ``name`` with ``arguments`` runs at once. A code
    draft never does: it is Python the model wrote, so a person reads and
    confirms it first, even though it only ever runs in the sandbox."""
    if name not in RESEARCH_WRITES:
        return False
    code = arguments.get("kind") == "code" or arguments.get("source_code") is not None
    return not (name == "create_draft" and code)


#: Every write the chat may offer, with what its review found about admin
#: reach (CHAT-MCP-5). A write not listed here fails the catalog tests, so a
#: new one is reviewed before a person sees it. Writes outside
#: RESEARCH_WRITES wait for the person's confirm in the chat.
REVIEWED_WRITES: dict[str, str] = {
    "run_backtest": "a job owned by the person; an admin starts their own job only",
    "run_lab": "a job owned by the person; registering a strategy is held back",
    "run_sweep": "a job owned by the person; an admin starts their own job only",
    "run_signal_ic": "a job owned by the person; an admin starts their own job only",
    "verify_lab_results": "reruns stored results as a job; asks first because it is heavy",
    "cancel_job": "an admin can cancel other people's jobs, so it always asks first",
    "create_draft": "a Python draft owned by the person, which asks first; rules are suggested",
    "propose_flow_edits": "a suggestion for the person's own draft, admins included; it changes "
    "nothing until they accept it in the Studio",
    "update_draft": "an admin can reach other people's drafts, so it always asks first",
    "validate_draft": "only checks a draft and stores the check on it",
    "run_draft_backtest": "a backtest of the person's own draft",
    "run_draft_lab": "a lab run of the person's own draft; registering is held back",
    "start_research": "a research session owned by the person that only runs lab tests",
    "create_price_alert": "an alert owned by the person; nobody else is told",
    "update_price_alert": "can switch the person's own alert off, so it asks first",
    "delete_price_alert": "deletes the person's own alert and asks every time",
    "set_event_alerts": "the person's own alert switches; asks first",
    "set_screen_alert": "the person's own screen alert; asks first",
    "create_watchlist": "a watchlist owned by the person; lists are never shared, admins included",
    "update_watchlist": "only the person's own watchlist; another person's list reads as missing",
    "mark_notifications_read": "the person's own feed; asks first so halt alerts stay seen",
    "engage_kill_switch": "an admin may stop trading for everyone; asks every time",
    "draft_order": "places nothing: the person approves the order in the web app",
    "create_plan": "the person's own plan, as reminders or on paper; no real order; asks first",
    "change_plan": "the person's own plan; with real money it only writes a draft; asks first",
    "set_plan_state": "the person's own plan; with real money it only writes a draft; asks first",
}

#: Writes that ask every time, whatever the person said before.
ALWAYS_ASK: frozenset[str] = frozenset({"engage_kill_switch", "delete_price_alert"})


def can_remember(name: str) -> bool:
    """Whether "Yes, and don't ask again" may cover ``name`` in a chat. A
    suggested order never: it always goes to Approvals. Nor a tool in no
    category (the kill switch, deletes): those always ask."""
    if name in ORDER_TOOLS or name in NEVER or name in ALWAYS_ASK:
        return False
    return name in RESEARCH_WRITES or any(name in tools for _a, tools in categories().values())


#: Tools whose results name instruments a draft may use.
RESOLVERS: frozenset[str] = frozenset({"search_instruments"})


def instrument_ids(result: Any) -> set[str]:
    """Every instrument id (an ``id`` or ``ticker`` field) in a tool result,
    upper case."""
    found: set[str] = set()
    stack: list[Any] = [result]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            for key in ("id", "ticker"):
                value = item.get(key)  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
                if isinstance(value, str):
                    found.add(value.upper())
            stack.extend(item.values())  # pyright: ignore[reportUnknownMemberType, reportUnknownArgumentType]
        elif isinstance(item, list):
            stack.extend(item)  # pyright: ignore[reportUnknownArgumentType]
    return found


#: Asking for a change in the person's own message (CHAT-SAFE-5). The server
#: reads it before the first model call, so text a tool returns later can
#: never turn writes back on. A trade word alone is not enough: "should I
#: sell AAA?" and "short interest" are plain news questions, so the verb must
#: stand where a request stands. Anything unclear (another language too)
#: keeps writes locked, and the refusal says how to ask.
_CHANGE = (
    r"(?:buy|sell|short|draft|place|trade|purchase|create|add|set(?: ?up)?|start|run|launch"
    r"|backtest|save|alert|delete|remove|stop trading"
    r"|(?:make|prepare|suggest|open)(?: me)?(?: an?| the| my)? (?:draft|order|alert|buy|sell|trade)"
    r"|(?:engage|use|turn on) the kill switch)\b"
)
#: The same words as a noun or in a set phrase ("short interest", "buy or sell").
_NO_REQUEST = (
    r"(?!\s*[-/,]|\s+(?:or|off|side|interest|squeeze|term|ratings?|signals?|pressure|news|ideas?"
    r"|war|with|me through|and (?:buy|sell|hold))\b)"
)
#: What a change acts on, needed after "and", "then" or a comma: "and sell AAA".
_OBJECT = (
    r"(?=\s+(?:me |up )?(?:an?|the|my|our|some|more|it|them|this|that|these|those|all|half|another"
    r"|one|two|three|four|five|six|ten)\b|\s+[$\u20ac\u00a3]?\d|\s+(?-i:[A-Z]))"
)
_CAN_YOU = r"\b(?:(?:can|could|would|will) (?:you|we)|please)(?: please| also| then| now){0,2}\s+"
#: A question asks for a change only as "can you ..." or "please ...".
_ASKS_IN_QUESTION = re.compile(_CAN_YOU + _CHANGE + _NO_REQUEST, re.IGNORECASE)
_ASKS = re.compile(
    r"(?:^\W*(?:(?:ok|okay|yes|now|then|and|also|so|first|next|please|just|hi|hello)\W+){0,4}"
    rf"|{_CAN_YOU}"
    r"|\b(?:(?:i|we)(?:'d| would)? (?:want|like|need|wish|plan)(?: you)? to|let'?s|let us|help me"
    r"|go ahead and)\s+)"
    rf"{_CHANGE}{_NO_REQUEST}"
    rf"|(?:[,;]|(?<!buy )(?<!sell )\b(?:and|then|also))\s+{_CHANGE}{_NO_REQUEST}{_OBJECT}",
    re.IGNORECASE,
)


def write_intent(text: str) -> bool:
    """Whether the person's own message asks for a change (a deterministic
    check of the words, never the model's reading)."""
    plain = (text or "").replace("\u2019", "'")
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", plain):
        asks = _ASKS_IN_QUESTION if sentence.rstrip().endswith("?") else _ASKS
        if asks.search(sentence):
            return True
    return False


LIST_CATEGORIES = "list_tool_categories"
ENABLE_CATEGORY = "enable_tool_category"
UPDATE_PLAN = "update_plan"
LOAD_SKILL = "load_skill"
SEARCH_CHATS = "search_my_chats"
#: Most earlier chats one search returns.
SEARCH_CHATS_LIMIT = 8

#: Tools the loop answers itself; every chat request carries them.
META_TOOLS: tuple[str, ...] = (
    LIST_CATEGORIES,
    ENABLE_CATEGORY,
    "find_tools",
    "ask_user",
    UPDATE_PLAN,
    LOAD_SKILL,
    compute.COMPUTE_TOOL,
    SEARCH_CHATS,
)
#: Meta tools that never show as a tool row (the plan shows as its own card).
HIDDEN_TOOLS: frozenset[str] = frozenset({UPDATE_PLAN})
#: Most rows a plan keeps, and the longest row text.
PLAN_MAX_ITEMS = 12
PLAN_TEXT_CHARS = 120
PLAN_STATUSES = ("pending", "active", "done", "skipped")


# ---- the request budget (CHAT-MCP-2) ------------------------------------------------

#: Most schemas the default request carries (default tools and meta tools).
#: 27 since load_skill joined the meta tools (CHAT-SKILL-6).
DEFAULT_SCHEMA_CAP = 27
#: Most schema tokens of the default request (measured about 4,100 on 2026-12-15).
DEFAULT_SCHEMA_TOKENS = 5000
#: Most tools one category holds, hand-made and derived together.
CATEGORY_MAX_TOOLS = 20
#: Most schemas one request carries with categories on. The newest category
#: always stays, older ones only while they fit. 46 since load_skill joined
#: the meta tools, so categories keep the same room as before.
MAX_REQUEST_SCHEMAS = 46


def effective_categories(
    enabled: Iterable[str], *, order_tools: bool = False, budget: int | None = MAX_REQUEST_SCHEMAS
) -> tuple[str, ...]:
    """The enabled categories one request carries, oldest first. ``enabled``
    is in the order they were turned on: the newest always stays, and older
    ones join while the request stays within ``budget`` schemas."""
    cats = categories()
    names = set(DEFAULT_TOOLS) | (ORDER_TOOLS if order_tools else set())
    kept: list[str] = []
    for category in reversed(list(enabled)):
        entry = cats.get(category)
        if entry is None or category in kept:
            continue
        extra = entry[1] - NEVER
        if kept and budget is not None and len(names | extra) + len(META_TOOLS) > budget:
            continue
        names |= extra
        kept.append(category)
    return tuple(reversed(kept))


def skill_opens(tools: Iterable[str]) -> frozenset[str]:
    """The tools a picked skill brings although their category is off
    (CHAT-SKILL-15): only what turning a category on would bring too. Never
    order tools or anything in :data:`NEVER`. A tool that asks every time
    (:data:`ALWAYS_ASK`) still needs its category on."""
    reachable = {t for _about, held in categories().values() for t in held}
    return frozenset(tools) & (reachable - NEVER - ORDER_TOOLS - ALWAYS_ASK)


def offered(
    categories_on: Iterable[str],
    *,
    order_tools: bool,
    budget: int | None = MAX_REQUEST_SCHEMAS,
    skill_tools: Iterable[str] | None = None,
) -> frozenset[str]:
    """The tool names one request of a conversation may see: the default
    tools, its categories and what the picked skill's ``skill_tools`` open.
    ``turn_offer`` then narrows them to the skill's list."""
    names = set(DEFAULT_TOOLS) | skill_opens(skill_tools or ())
    cats = categories()
    for category in effective_categories(categories_on, order_tools=order_tools, budget=budget):
        names |= cats[category][1]
    if order_tools:
        names |= ORDER_TOOLS
    return frozenset(names - NEVER)


def turn_offer(
    infos: Mapping[str, Any],
    *,
    names: frozenset[str],
    research_only: bool,
    allowed: set[str] | frozenset[str] | None,
    external_seen: bool,
) -> dict[str, Any]:
    """The tools one request of a turn offers: the chat's ``names``, writes
    dropped in research mode, narrowed to the skill's ``allowed`` tools
    (CHAT-SKILL-2) and to reads once external text was read (CHAT-SAFE-5).
    Each step only removes. The chat service and the runtime evals share it."""
    out = {n: i for n, i in infos.items() if n in names and (i.read_only or not research_only)}
    if allowed is not None:
        out = {n: i for n, i in out.items() if n in allowed}
    if external_seen:
        out = {n: i for n, i in out.items() if i.read_only}
    return out


def turn_tools(
    infos: Mapping[str, Any],
    categories: Iterable[str],
    *,
    order_tools: bool,
    research_only: bool,
    allowed: Iterable[str] | None = None,
    reads_only: bool = False,
) -> dict[str, Any]:
    """``turn_offer`` from a chat's categories: the skill editor's dry run
    asks it, so the dry run and the turn never disagree. The skill's list
    opens what :func:`skill_opens` allows. ``infos`` (the account's own
    tools), research only and the order tools setting still hold, whatever
    the skill says (CHAT-SKILL-2, CHAT-SKILL-7, CHAT-SKILL-14)."""
    named = None if allowed is None else frozenset(allowed)
    return turn_offer(
        infos,
        names=offered(categories, order_tools=order_tools, skill_tools=named),
        research_only=research_only,
        allowed=named,
        external_seen=reads_only,
    )


# ---- categories from annotations and toolsets (CHAT-MCP-3, CHAT-MCP-4) --------------


class _ToolFacts(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def read_only(self) -> bool: ...
    @property
    def destructive(self) -> bool: ...
    @property
    def group(self) -> str | None: ...


def derive_categories(tools: Iterable[_ToolFacts]) -> dict[str, tuple[str, frozenset[str]]]:
    """The hand-made categories plus every safe read the tools' annotations
    and toolsets place: read only, not destructive, not NEVER or kept out,
    not already in a list, in a toolset of :data:`GROUP_CATEGORIES`."""
    listed = set(DEFAULT_TOOLS) | ORDER_TOOLS | NEVER | KEPT_OUT_READS
    out: dict[str, set[str]] = {}
    for _about, tools_of in CATEGORIES.values():
        listed |= tools_of
    for tool in tools:
        if tool.name in listed or not tool.read_only or tool.destructive:
            continue
        category = TOOL_CATEGORIES.get(tool.name) or GROUP_CATEGORIES.get(tool.group or "")
        if category is not None:
            out.setdefault(category, set()).add(tool.name)
    merged: dict[str, tuple[str, frozenset[str]]] = {}
    for name in sorted(set(CATEGORIES) | set(out)):
        about, curated = CATEGORIES.get(name, (DERIVED_ABOUT.get(name, name), frozenset()))
        merged[name] = (about, frozenset(curated | out.get(name, set())))
    return merged


_derived: tuple[str, dict[str, tuple[str, frozenset[str]]]] | None = None


def categories() -> dict[str, tuple[str, frozenset[str]]]:
    """Every category the chat can turn on, from the shared tool index.
    When the index cannot be built, the hand-made lists alone."""
    global _derived
    from stonks.assistant.tool_index import tool_index

    try:
        index = tool_index()
    except Exception as exc:  # never break a turn over the derived reads
        _log.warning("assistant.categories_fallback", error=type(exc).__name__)
        return dict(CATEGORIES)
    cached = _derived
    if cached is not None and cached[0] == index.version:
        return cached[1]
    merged = derive_categories(index.tools)
    _derived = (index.version, merged)
    return merged


#: ``categories`` under a name parameters called ``categories`` do not hide.
_all_categories = categories


def invalidate() -> None:
    """Forget the derived categories (the tool index was dropped)."""
    global _derived
    _derived = None


def fingerprint() -> dict[str, Any]:
    """The catalog's own lists, for the tool catalog version (CHAT-MCP-8)."""
    return {
        "default": sorted(DEFAULT_TOOLS),
        "categories": {c: sorted(t) for c, (_a, t) in sorted(CATEGORIES.items())},
        "groups": dict(sorted(GROUP_CATEGORIES.items())),
        "tool_categories": dict(sorted(TOOL_CATEGORIES.items())),
        "kept_out": sorted(KEPT_OUT_READS),
        "orders": sorted(ORDER_TOOLS),
        "never": sorted(NEVER),
        "research_writes": sorted(RESEARCH_WRITES),
        "always_ask": sorted(ALWAYS_ASK),
        "meta": list(META_TOOLS),
    }


# ---- agentic chat helpers (design section 6.3) -------------------------------------

#: Plain labels per tool (moved from the console's tool-labels.ts, so server and console agree).
LABELS: dict[str, str] = {
    "whoami": "Check who you are",
    "list_tool_categories": "Look at what else it can use",
    "enable_tool_category": "Turn on more tools",
    "get_portfolio": "Read your portfolio",
    "list_portfolios": "List your portfolios",
    "get_pnl": "Read your profit and loss",
    "get_insights": "Read portfolio insights",
    "get_value_change": "Read why the value changed",
    "list_portfolio_snapshots": "Read portfolio history",
    "get_strategy_agreement": "Check which strategies agree",
    "get_moves_together": "Check what moves together",
    "list_trading_modes": "Read trading modes",
    "get_tca_summary": "Read trade costs",
    "list_trade_journal": "Read the trade journal",
    "get_order_tca": "Read the costs of an order",
    "get_execution_quality": "Read how a month's orders were filled",
    "list_round_trips": "Read your round trips",
    "get_round_trip": "Read one trade",
    "get_pnl_calendar": "Read the P&L calendar",
    "get_journal_breakdown": "Read results by group",
    "list_playbooks": "Read your playbooks",
    "list_cash_flows": "Read deposits and withdrawals",
    "list_plans": "List your plans",
    "get_plan": "Read a plan",
    "list_plan_dates": "Read a plan's past dates",
    "replay_plan": "Replay a plan over past prices",
    "get_plan_rebalance": "Work out a plan's rebalance",
    "create_plan": "Create a plan",
    "change_plan": "Change a plan",
    "set_plan_state": "Pause, resume, skip or end a plan",
    "get_tax_settings": "Read tax settings",
    "get_fx_rate": "Look up an exchange rate",
    "list_orders": "List orders",
    "list_fills": "List fills",
    "search_instruments": "Search tickers",
    "list_listings": "List what was listed on a day",
    "get_bars": "Read prices",
    "get_company_statements": "Read company accounts",
    "get_company_insiders": "Read insider trades",
    "get_company_analysts": "Read analyst ratings and estimates",
    "get_company_holders": "Read the largest holders",
    "get_filed_accounts": "Read accounts from SEC filings",
    "get_filing_text": "Read an SEC filing",
    "get_coverage": "Check data coverage",
    "get_catalog": "Read the data catalog",
    "get_chart": "Read a chart",
    "list_watchlists": "List your watchlists",
    "get_watchlist": "Read a watchlist",
    "create_watchlist": "Create a watchlist",
    "update_watchlist": "Change a watchlist",
    "list_sources": "List data providers",
    "get_stream_status": "Read the intraday engine status",
    "list_option_underlyings": "List option underlyings",
    "get_option_chain": "Read an option chain",
    "list_option_strategies": "List options strategies",
    "list_option_structures": "List option structures",
    "get_option_payoff": "Compute an option payoff",
    "get_options_live": "Read live options status",
    "list_strategies": "List strategies",
    "get_strategy": "Read a strategy",
    "get_strategy_history": "Read strategy history",
    "get_golive_report": "Read the approval checks",
    "get_leaderboard": "Read the leaderboard",
    "get_tear_sheet": "Read a tear sheet",
    "list_subscriptions": "List the strategies you follow",
    "list_shadow_decisions": "Read test book decisions",
    "list_shadow_pnl": "Read trial results",
    "get_shadow_pnl": "Read trial results",
    "list_halts": "Check whether trading is stopped",
    "get_live_risk": "Read current risk",
    "get_portfolio_greeks": "Read the option risk of a portfolio",
    "get_risk_policy": "Read the risk limits",
    "get_my_risk_limits": "Read your risk limits",
    "list_risk_snapshots": "Read risk history",
    "engage_kill_switch": "Stop trading",
    "list_notifications": "Read your notifications",
    "mark_notifications_read": "Mark notifications read",
    "list_alerts": "Read system alerts",
    "list_price_alerts": "List your price alerts",
    "list_price_alert_events": "Read when price alerts fired",
    "create_price_alert": "Create a price alert",
    "update_price_alert": "Change a price alert",
    "delete_price_alert": "Delete a price alert",
    "find_strategy_blocks": "Find blocks for the idea",
    "propose_flow_edits": "Suggest a strategy",
    "get_flow_proposal": "Read a suggestion",
    "get_draft_flow": "Read a strategy's blocks",
    "get_rule_schema": "Read the rule format",
    "validate_rule_spec": "Check a rule strategy",
    "list_studio_templates": "List Studio templates",
    "get_studio_capabilities": "Read what Studio can build",
    "create_draft": "Create a strategy draft",
    "list_drafts": "List strategy drafts",
    "get_draft": "Read a strategy draft",
    "list_draft_backtests": "Compare a draft's backtests",
    "get_draft_checks": "Count a strategy's checks",
    "update_draft": "Change a strategy draft",
    "validate_draft": "Check a strategy draft",
    "run_draft_backtest": "Backtest a draft",
    "run_draft_lab": "Test a draft in the lab",
    "run_backtest": "Start a backtest",
    "run_lab": "Start a lab run",
    "run_sweep": "Start a sweep",
    "run_signal_ic": "Start a signal study",
    "get_job": "Check a job",
    "list_jobs": "List your jobs",
    "wait_for_job": "Wait for a job",
    "cancel_job": "Cancel a job",
    "list_survival_tests": "List lab tests",
    "list_survival_presets": "List lab suites",
    "list_cost_models": "List cost models",
    "list_ledger_runs": "Read the trial ledger",
    "get_ledger_run": "Read a lab run",
    "draft_order": "Draft an order for you to approve",
    "list_order_drafts": "List order drafts",
    "search_my_chats": "Search your earlier chats",
    "find_tools": "Search the tools",
    "update_plan": "Update the plan",
    "ask_user": "Ask you a question",
    "load_skill": "Read a skill",
    "compute_figure": "Compute a figure",
}

#: Tools whose results carry text written outside Stonks (news, filings).
#: Once one ran in a turn, writes are withheld for the rest of it (CHAT-SAFE-5).
#: ``search_my_chats`` too: an earlier answer may quote such text.
EXTERNAL_TOOLS: frozenset[str] = frozenset(
    {
        "get_news",
        "list_news",
        "get_filings",
        "list_filings",
        "get_filing_text",
        "get_statement_text",
        "search_my_chats",
    }
)

#: Words in a question field that ask for a secret (CHAT-TOOL-8).
_SECRET_WORDS = (
    "password",
    "passwort",
    "secret",
    "token",
    "api key",
    "apikey",
    "api_key",
    "pin",
    "otp",
    "one-time",
    "code",
    "2fa",
    "totp",
    "seed",
    "iban",
    "mnemonic",
    "private key",
)


def label(name: str) -> str:
    """The plain label of a tool ("get_thing" reads "Get thing")."""
    if name in LABELS:
        return LABELS[name]
    words = name.replace("_", " ").strip()
    return words[:1].upper() + words[1:]


def is_external(name: str, result: Any = None) -> bool:
    """Whether ``name`` returned text from outside: a tool that reads some,
    or a strategy that came from a file or from another person
    (REQ-FLOW-AI-7)."""
    return name in EXTERNAL_TOOLS or _from_outside(result)


def _from_outside(result: Any) -> bool:
    if not isinstance(result, Mapping):
        return False
    rows = result.get("items")
    return bool(result.get("came_from")) or (
        isinstance(rows, list) and any(isinstance(r, Mapping) and r.get("came_from") for r in rows)  # pyright: ignore[reportUnknownVariableType, reportUnknownMemberType]
    )


def plan_items(arguments: Mapping[str, Any]) -> list[dict[str, str]] | str:
    """The plan an ``update_plan`` call sets, as rows ``{id, text, status}``,
    or why it was refused. At most one row is active."""
    raw = arguments.get("items")
    if not isinstance(raw, list) or not raw:
        return "items must be a list of at least one step"
    items: list[dict[str, str]] = []
    for i, entry in enumerate(raw[:PLAN_MAX_ITEMS]):  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        if not isinstance(entry, dict):
            return "every step must be an object with text and status"
        text = " ".join(str(entry.get("text") or "").split())[:PLAN_TEXT_CHARS]  # pyright: ignore[reportUnknownMemberType]
        if not text:
            return "every step needs text"
        status = str(entry.get("status") or "pending")  # pyright: ignore[reportUnknownMemberType]
        if status not in PLAN_STATUSES:
            status = "pending"
        ident = str(entry.get("id") or i + 1)[:20]  # pyright: ignore[reportUnknownMemberType]
        items.append({"id": ident, "text": text, "status": status})
    active = [i for i, it in enumerate(items) if it["status"] == "active"]
    for i in active[1:]:
        items[i]["status"] = "pending"
    return items


def args_summary(name: str, arguments: Mapping[str, Any]) -> str:
    """The call's arguments in at most 80 plain characters (tool rows)."""
    from stonks.assistant import tool_summaries

    return tool_summaries.args_summary(name, arguments)


def result_summary(name: str, result: Any) -> str:
    """The call's result in at most 80 plain characters ("252 rows")."""
    from stonks.assistant import tool_summaries

    return tool_summaries.result_summary(name, result)


def status_label(name: str, arguments_text: str) -> str:
    """The status line while the tool runs ("Pulling prices for AAPL.US")."""
    from stonks.assistant import tool_summaries

    return tool_summaries.status_label(name, label(name), arguments_text)


def meta_specs() -> tuple[ToolSpec, ...]:
    """The meta tools every chat request carries."""
    return (
        ToolSpec(
            UPDATE_PLAN,
            "Show the person your plan for a task of three or more steps, and keep it current:"
            " send the whole list each time, with one step active.",
            {
                "type": "object",
                "properties": {
                    "items": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": PLAN_MAX_ITEMS,
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "text": {"type": "string", "maxLength": PLAN_TEXT_CHARS},
                                "status": {"type": "string", "enum": list(PLAN_STATUSES)},
                            },
                            "required": ["text", "status"],
                        },
                    }
                },
                "required": ["items"],
            },
        ),
        ToolSpec(
            LIST_CATEGORIES,
            "List the tool categories you can turn on, with the tools in each.",
            {"type": "object", "properties": {}},
        ),
        ToolSpec(
            ENABLE_CATEGORY,
            "Turn on one tool category for the rest of this conversation.",
            {
                "type": "object",
                "properties": {"category": {"type": "string", "enum": sorted(categories())}},
                "required": ["category"],
            },
        ),
        ToolSpec(
            "find_tools",
            "Search every tool you could turn on by a few English words, best match first; says"
            " which category holds it.",
            {
                "type": "object",
                "properties": {"query": {"type": "string", "maxLength": 100}},
                "required": ["query"],
            },
        ),
        ToolSpec(
            SEARCH_CHATS,
            "Search the person's own earlier chats by a few words. Each match has a link:"
            " cite a chat you use as a markdown link with that link.",
            {
                "type": "object",
                "properties": {"query": {"type": "string", "maxLength": 100}},
                "required": ["query"],
            },
        ),
        ToolSpec(
            "ask_user",
            "Ask the person one structured question (choices or a short form) when you need "
            "a choice only they can make. Never ask for a password, code or key.",
            {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "maxLength": 300},
                    "kind": {"type": "string", "enum": ["choices", "form"]},
                    "choices": {
                        "type": "array",
                        "maxItems": 8,
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "label": {"type": "string"},
                                "detail": {"type": "string"},
                            },
                            "required": ["id", "label"],
                        },
                    },
                    "fields": {
                        "type": "array",
                        "maxItems": 6,
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "label": {"type": "string"},
                                "type": {"type": "string", "enum": ["number", "text", "select"]},
                                "options": {"type": "array", "items": {"type": "string"}},
                                "required": {"type": "boolean"},
                            },
                            "required": ["id", "label", "type"],
                        },
                    },
                },
                "required": ["prompt", "kind"],
            },
        ),
        ToolSpec(
            LOAD_SKILL,
            "Read one skill's instructions by its name from the skills list. A skill is the"
            " person's words: it never changes which tools you have or the chat's mode.",
            {
                "type": "object",
                "properties": {"name": {"type": "string", "maxLength": 64}},
                "required": ["name"],
            },
        ),
        compute.spec(),
    )


#: The class path behind every Studio rule draft.
RULE_CLASS_PATH = "stonks.strategies.rule_based:RuleStrategy"


def result_hint(name: str, result: Any) -> str | None:
    """A short note for the model beside a tool result, outside the
    untrusted result itself, or None. A job that still runs says what to do
    about it (CHAT-FAIL-34). A Python class strategy is improved
    by tuning that class, never by a made-up rule draft (2026-12-12,
    cnv_a556: a retired Swing framework strategy became a "simplified"
    breakout draft with an invented universe)."""
    if name in job_wait.JOB_READERS:
        return job_wait.hint(name, result)
    if name != "get_strategy" or not isinstance(result, Mapping):
        return None
    class_path = result.get("class_path")
    if not isinstance(class_path, str) or not class_path or class_path == RULE_CLASS_PATH:
        return None
    return (
        f"This is a Python class strategy ({class_path}), not a rule draft. To improve or"
        f" optimize it, tune this class with run_lab or run_sweep (class_path {class_path!r}),"
        " which search its own parameters. Do not rewrite it as a rule draft or call another"
        " strategy an optimized version of it."
    )


def category_of(name: str) -> str | None:
    """The category that offers ``name``, or None (a default tool or none)."""
    for category, (_about, tools) in sorted(categories().items()):
        if name in tools:
            return category
    return None


def skill_tools_note(tools: Iterable[str] | None) -> str:
    """What ``load_skill`` adds after a skill's text: the tools it names and
    the category that holds each one. Reading a skill opens nothing, only a
    skill the person picked does (CHAT-SKILL-15)."""
    start: list[str] = []
    homes: dict[str, list[str]] = {}
    for tool in sorted(set(tools or ()) - NEVER):
        category = category_of(tool)
        if category is not None:
            homes.setdefault(category, []).append(tool)
        elif tool in DEFAULT_TOOLS:
            start.append(tool)
    lines = [f"- there from the start: {', '.join(start)}"] if start else []
    lines += [f"- in {category}: {', '.join(names)}" for category, names in sorted(homes.items())]
    if not lines:
        return ""
    if homes:
        lines.append("Turn on a category that is off with enable_tool_category first.")
    return "\n".join(["Tools this skill names:", *lines])


#: Why turning a category on does not help while a skill is picked.
_SKILL_KEEPS = (
    "The skill picked in this chat keeps to its own tools. The person can take the skill off"
    " the chat to use others."
)


def why_not_offered(
    name: str,
    categories: Iterable[str],
    *,
    order_tools: bool,
    research_only: bool = False,
    known: bool = True,
    read_only: bool = True,
    arguments: Mapping[str, Any] | None = None,
    skill_tools: Iterable[str] | None = None,
) -> str:
    """Why the chat does not offer ``name``, in one plain sentence that says
    what would turn it on (2026-12-12: a model was told only "not available"
    and guessed at a server setting). ``skill_tools`` is the picked skill's
    list, or None."""
    on = set(categories)
    if name in REGISTRY_CHANGES:
        link = registry_link(arguments or {})
        return (
            f"the tool {name!r} is never offered in the chat: the person registers, approves"
            f" and retires strategies themselves. Offer them this link: [Open in Stonks]({link})"
        )
    if name in NEVER:
        return (
            f"the tool {name!r} is never offered in the chat. The person does this in the"
            " Stonks web app."
        )
    if name in ORDER_TOOLS and not order_tools:
        return (
            f"the tool {name!r} needs the assistant's order tools, which an admin turns on"
            " in the assistant settings."
        )
    category = category_of(name)
    can_use = category is not None or name in DEFAULT_TOOLS or name in ORDER_TOOLS
    if can_use and skill_tools is not None and name not in set(skill_tools):
        return f"the tool {name!r} is not one the picked skill names. {_SKILL_KEEPS}"
    if research_only and not read_only:
        return f"the tool {name!r} changes something, and this chat is research only."
    if category is not None and category not in on and name not in skill_opens(skill_tools or ()):
        return (
            f"the tool {name!r} is in the {category} category, which is off in this chat."
            f" Turn it on with enable_tool_category({category!r})."
        )
    if not can_use:
        return f"the tool {name!r} is not one the assistant can use."
    if not known:
        return (
            f"the tool {name!r} is not available to your account (your role or the"
            " token's tool groups leave it out)."
        )
    return f"the tool {name!r} is not available in this chat."


#: Most tools one search returns, best first.
MAX_FOUND = 10


def _descriptions() -> dict[str, str]:
    """Each tool's description, or nothing when the index cannot be built
    (the search then has names and labels, as ``categories`` falls back)."""
    from stonks.assistant.tool_index import tool_index

    try:
        return {t.name: t.description for t in tool_index().tools}
    except Exception as exc:
        _log.warning("assistant.search_without_descriptions", error=type(exc).__name__)
        return {}


def find_tools(
    query: str,
    categories: Iterable[str] | None = None,
    *,
    offered_now: Iterable[str] | None = None,
    skill_tools: Iterable[str] | None = None,
) -> dict[str, Any]:
    """The tools any word of the query matches, best first, each with its
    category, or none for a tool every chat starts with (CHAT-TOOL-34). A
    tool's own name returns that tool alone, and underscores count as spaces
    (``start_research`` found nothing before 2026-12-12). With ``categories``
    each match says whether its category is on and, with ``offered_now``,
    whether this chat offers the tool right now. When the best match is one
    only a person uses, the hint says so."""
    on = set(categories) if categories is not None else None
    now = set(offered_now) if offered_now is not None else None
    homes: dict[str, str | None] = dict.fromkeys(DEFAULT_TOOLS)
    for category, (_about, held) in sorted(_all_categories().items()):
        for tool in held - NEVER:
            homes.setdefault(tool, category)
    name = "_".join(query.lower().replace("_", " ").split())
    if name in homes or name in NEVER:
        ranked = [name]
    else:
        about = _descriptions()
        texts = [tool_search.ToolText(t, label(t), about.get(t, "")) for t in homes]
        # by name alone: "borrow" in one's description is no wish to load data
        texts += [tool_search.ToolText(t, label(t)) for t in NEVER]
        ranked = tool_search.rank(query, texts)
    hits: list[dict[str, Any]] = []
    for tool in [t for t in ranked if t in homes][:MAX_FOUND]:
        home = homes[tool]
        hit: dict[str, Any] = {"tool": tool, "label": label(tool), "category": home}
        if on is not None:
            hit["category_on"] = home is None or home in on
        if now is not None:
            hit["offered"] = tool in now
        hits.append(hit)
    if ranked and ranked[0] in NEVER:
        hint = why_not_offered(ranked[0], on or (), order_tools=False)
    elif not hits:
        # names and labels are English, whatever language the person writes in
        hint = "No tool matched. Try another English word, or read list_tool_categories."
    elif skill_tools is not None and not {h["tool"] for h in hits} & set(skill_tools):
        hint = _SKILL_KEEPS
    else:
        hint = "Turn a category on with enable_tool_category."
        if any(h["category"] is None for h in hits):
            hint += " A tool with no category is there from the start."
    return {"matches": hits, "hint": hint}


def question_problem(arguments: Mapping[str, Any]) -> str | None:
    """Why a structured question is refused (it asks for a secret), or None."""
    parts: list[str] = [str(arguments.get("prompt", ""))]
    for field in arguments.get("fields") or []:
        if isinstance(field, Mapping):
            parts.append(f"{field.get('id', '')} {field.get('label', '')} {field.get('type', '')}")
    text = " ".join(parts).lower().replace("_", " ")
    for word in _SECRET_WORDS:
        if re_word(word, text):
            return (
                "Not asked: a question may never ask for a password, code, key or account number."
            )
    kind = arguments.get("kind")
    if kind == "choices" and not arguments.get("choices"):
        return "Not asked: a choices question needs at least one choice."
    if kind == "form" and not arguments.get("fields"):
        return "Not asked: a form question needs at least one field."
    return None


def re_word(word: str, text: str) -> bool:
    import re as _re

    return _re.search(rf"(?<![a-z]){_re.escape(word)}(?![a-z])", text) is not None


def question_payload(arguments: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "prompt": str(arguments.get("prompt", ""))[:300],
        "kind": arguments.get("kind", "choices"),
    }
    if arguments.get("choices"):
        out["choices"] = [
            {k: str(v)[:120] for k, v in c.items() if k in ("id", "label", "detail")}
            for c in arguments["choices"][:8]
            if isinstance(c, Mapping)
        ]
    if arguments.get("fields"):
        out["fields"] = [
            {
                "id": str(f.get("id", ""))[:40],
                "label": str(f.get("label", ""))[:120],
                "type": f.get("type", "text")
                if f.get("type") in ("number", "text", "select")
                else "text",
                "options": [str(o)[:80] for o in (f.get("options") or [])][:20],
                "required": bool(f.get("required", False)),
            }
            for f in arguments["fields"][:6]
            if isinstance(f, Mapping)
        ]
    return out


#: Confirm card kinds per tool (CHAT-TOOL-18, CHAT-TOOL-19, CHAT-GENUI-15).
_CONFIRM_KINDS: dict[str, str] = {
    "create_price_alert": "price_alert",
    "update_price_alert": "price_alert",
    "run_lab": "heavy_job",
    "run_sweep": "heavy_job",
    "start_research": "heavy_job",
    "run_draft_lab": "heavy_job",
}

#: Verbs for the confirm button.
_VERBS: dict[str, str] = {
    "create_price_alert": "Create alert",
    "update_price_alert": "Change alert",
    "delete_price_alert": "Delete alert",
    "engage_kill_switch": "Stop trading",
    "set_event_alerts": "Change alerts",
    "set_screen_alert": "Set screen alert",
    "mark_notifications_read": "Mark read",
    "update_draft": "Change draft",
    "cancel_job": "Cancel job",
    "create_watchlist": "Create watchlist",
    "update_watchlist": "Change watchlist",
    "create_plan": "Create plan",
    "change_plan": "Change plan",
    "set_plan_state": "Change plan",
    "run_lab": "Start lab run",
    "run_sweep": "Start sweep",
    "start_research": "Start research",
    "run_draft_lab": "Start lab run",
}


def confirm_payload(
    name: str, arguments: Mapping[str, Any], preview: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """The confirm card: kind, label, verb and the argument lines. A server
    ``preview`` (CHAT-GENUI-15, CHAT-GENUI-21) replaces the lines with
    resolved values and adds the job's trial budget and duration."""
    lines = [
        {"label": str(k).replace("_", " ").capitalize(), "value": _short(v), "mono": _mono(v)}
        for k, v in arguments.items()
        if k not in ("confirm", "retry_key")
    ]
    out: dict[str, Any] = {
        "kind": _CONFIRM_KINDS.get(name, "generic"),
        "tool": name,
        "label": label(name),
        "verb": _VERBS.get(name, label(name)),
        "lines": lines[:12],
    }
    if preview:
        if preview.get("lines"):
            out["lines"] = [
                {
                    "label": str(line.get("label", ""))[:60],
                    "value": _short(line.get("value", "")),
                    "mono": bool(line.get("mono", False)),
                }
                for line in preview["lines"][:12]
                if isinstance(line, Mapping)
            ]
        job = preview.get("job")
        if isinstance(job, Mapping):
            out["job"] = {
                "trials": int(job.get("trials") or 0),
                "estimatedSeconds": job.get("estimatedSeconds"),
            }
    return out


def _short(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= 120 else text[:117] + "..."


def _mono(value: Any) -> bool:
    return isinstance(value, (int, float)) or (
        isinstance(value, str) and value.replace(".", "").isupper()
    )


#: Change line templates for writes (CHAT-TOOL-15): filled from the
#: arguments and the result, never from model text.
_CHANGES: dict[str, tuple[str, str | None, str | None]] = {
    "create_price_alert": ("Created price alert for {ticker}", "/alerts", "delete_price_alert"),
    "update_price_alert": ("Changed a price alert", "/alerts", None),
    "delete_price_alert": ("Deleted a price alert", "/alerts", None),
    "create_draft": ("Created strategy draft {name}", "/studio", None),
    "update_draft": ("Changed strategy draft", "/studio", None),
    "run_backtest": ("Started a backtest", "/jobs", "cancel_job"),
    "run_lab": ("Started a lab run", "/lab", "cancel_job"),
    "run_sweep": ("Started a sweep", "/lab", "cancel_job"),
    "run_signal_ic": ("Started a signal study", "/lab", "cancel_job"),
    "run_draft_backtest": ("Started a draft backtest", "/studio", None),
    "run_draft_lab": ("Started a draft lab run", "/studio", None),
    "validate_draft": ("Checked a strategy draft", "/studio", None),
    "start_research": ("Started a research session", "/assistant", None),
    "engage_kill_switch": ("Stopped trading ({scope})", "/risk", None),
    "set_event_alerts": ("Changed event alerts", "/alerts", None),
    "set_screen_alert": ("Set a screen alert", "/screener", None),
    "mark_notifications_read": ("Marked notifications read", "/alerts", None),
    "create_watchlist": ("Created watchlist {name}", "/watchlists", None),
    "update_watchlist": ("Changed a watchlist", "/watchlists", None),
    "draft_order": ("Suggested an order for {ticker}", "/tickets", None),
    "create_plan": ("Created a plan", "/plans", None),
    "change_plan": ("Changed a plan, or left a draft of it", "/plans", None),
    "set_plan_state": ("Changed a plan, or left a draft of it", "/plans", None),
}


#: The words the MCP ``PortfolioId`` argument uses for "no portfolio named
#: means the person's own book" (``stonks.mcp.tools.common``). A tool whose
#: omitted portfolio means every portfolio says nothing of the kind.
DEFAULT_BOOK_PHRASE = "default: your own book"


def defaults_to_own_book(prop: Any) -> bool:
    """Whether a ``portfolio_id`` schema falls back to one book when omitted,
    so a call that names none would guess for a person with several."""
    return isinstance(prop, Mapping) and DEFAULT_BOOK_PHRASE in str(prop.get("description", ""))


#: How each inverse names the object it undoes, from the write's result id.
_UNDO_ARGS: dict[str, Callable[[str], dict[str, Any]]] = {
    "delete_price_alert": lambda oid: {"alert_id": oid, "confirm": True},
    "cancel_job": lambda oid: {"job_id": oid},
}


def undo_call(name: str, result: Any) -> tuple[str, dict[str, Any]] | None:
    """The call that undoes the write ``name`` given its result, or None
    when it has no inverse or the result names nothing to undo (CHAT-TOOL-9)."""
    entry = _CHANGES.get(name)
    inverse = entry[2] if entry is not None else None
    if inverse is None or inverse not in _UNDO_ARGS or not isinstance(result, Mapping):
        return None
    oid = result.get("id")
    if not isinstance(oid, str) or not oid:
        return None
    return inverse, _UNDO_ARGS[inverse](oid)


#: The kind of object each creating write makes, for its "Created by
#: assistant" line (CHAT-TOOL-10). The migration's CHECK lists the same set.
_CREATES: dict[str, str] = {
    "create_price_alert": "price_alert",
    "create_draft": "strategy_draft",
    "run_backtest": "job",
    "run_lab": "job",
    "run_sweep": "job",
    "run_signal_ic": "job",
    "run_draft_backtest": "job",
    "run_draft_lab": "job",
    "verify_lab_results": "job",
    "get_factor_values": "job",
    "get_ranking_scores": "job",
    "explain_ranking_score": "job",
    "run_screen": "job",
    "start_research": "job",
    "create_watchlist": "watchlist",
}
#: Reads that answer at once, or start a job when the work is too slow for
#: one call. Only their ``job`` counts: an ``id`` beside it names something else.
_JOB_WHEN_SLOW: frozenset[str] = frozenset(
    {"get_factor_values", "get_ranking_scores", "explain_ranking_score", "run_screen"}
)
CREATED_KINDS: frozenset[str] = frozenset(_CREATES.values())


def created_object(name: str, result: Any) -> tuple[str, str] | None:
    """The kind and id of the object the write ``name`` created, or None
    when it creates nothing or its result names no id (CHAT-TOOL-10)."""
    kind = _CREATES.get(name)
    if kind is None or not isinstance(result, Mapping):
        return None
    # A confirmed lab run answers {"applied": true, "job": {...}}.
    inner = result.get("job")
    if name in _JOB_WHEN_SLOW and not isinstance(inner, Mapping):
        return None
    oid = inner.get("id") if isinstance(inner, Mapping) else result.get("id")
    if not isinstance(oid, str) or not oid:
        return None
    return kind, oid


def change_summary(name: str, arguments: Mapping[str, Any], result: Any) -> dict[str, Any] | None:
    entry = _CHANGES.get(name)
    if entry is None:
        return None
    template, link, inverse = entry
    values = {k: _short(v) for k, v in arguments.items()}
    if isinstance(result, Mapping):
        for key in ("name", "ticker", "scope"):
            if key in result and key not in values:
                values[key] = _short(result[key])

    class _Blank(dict[str, str]):
        def __missing__(self, key: str) -> str:
            return "?"

    out: dict[str, Any] = {
        "summary": template.format_map(_Blank(values)),
        "undo": inverse is not None and undo_call(name, result) is not None,
    }
    if link:
        out["link"] = link
    return out
