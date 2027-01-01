"""Shared pieces of the MCP tool modules: annotations, parameter types,
the per-server :class:`ToolContext`, and the declarative table for
parameterless read routes."""

# No ``from __future__ import annotations``: tool signatures use closure
# values inside ``Annotated`` metadata, which must be evaluated at def time.

import inspect
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from stonks.mcp.client import ApiClient, ApiError, segment
from stonks.mcp.guards import applied, lab_registration_preview
from stonks.mcp.result_cap import MAX_ROWS

# --- annotations --------------------------------------------------------------

READ = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
#: Queues background research work (or creates a draft): never destructive.
JOB = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False
)
#: Ingest reaches out to external market-data vendors via the API.
JOB_OPEN_WORLD = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True
)
#: A small write that destroys nothing (a journal note, marking read).
WRITE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False
)
#: Overwrites a draft's fields (repeating the same edit is a no-op).
EDIT = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False
)
#: Guarded: changes what production trades; needs ``confirm=true``.
STATUS_CHANGE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False
)
#: Guarded: registration creates a new strategy each time; needs ``confirm=true``.
GUARDED_CREATE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
)
TICK = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
)


def step_up_refusal(action: str) -> ToolError:
    """The error for a confirmed action whose route needs a fresh second
    factor (approve, enable a draft, swap a model version: owner decision
    STRAT3). An MCP token never has one, so the tool previews and then
    refuses here instead of sending a request the server would refuse."""
    return ToolError(
        f"{action} needs a fresh second factor (step_up_required), which an MCP token can "
        "never give: do it in the web app while signed in. The preview (confirm=false) works here."
    )


# --- what a tool returns --------------------------------------------------------

OUTPUT_ATTR = "__stonks_output__"


def returns[F: Callable[..., Any]](**properties: dict[str, Any]) -> Callable[[F], F]:
    """Name the fields a tool itself puts together, each with its JSON
    schema, for the tool's output schema (:mod:`stonks.mcp.output_schema`)."""

    def declare(fn: F) -> F:
        setattr(fn, OUTPUT_ATTR, properties)
        return fn

    return declare


# --- shared parameter types ------------------------------------------------------

Limit = Annotated[int, Field(ge=1, le=500, description="page size")]
#: For the lists whose routes give at most 200 rows a page.
ShortLimit = Annotated[int, Field(ge=1, le=200, description="page size")]
Offset = Annotated[int, Field(ge=0, description="rows to skip")]
PortfolioId = Annotated[
    str | None,
    Field(
        max_length=64,
        description="one of your portfolios (not found otherwise); default: your own book",
    ),
]
OwnPortfolioId = Annotated[str, Field(description="one of your portfolios (not found otherwise)")]
StrategyId = Annotated[str, Field(description="a registered strategy id from list_strategies")]
DraftId = Annotated[str, Field(description="a Studio draft id from list_drafts")]
JobId = Annotated[str, Field(description="a job id from list_jobs or the tool that queued it")]
BarInterval = Annotated[str, Field(description="bar interval, e.g. 1d, 1h or 5m")]
Ticker = Annotated[str, Field(description="instrument id, e.g. AAPL.US or BTC-USD.CC")]
Tickers = Annotated[list[str], Field(min_length=1, description="instrument ids")]
IsoDate = Annotated[date, Field(description="YYYY-MM-DD")]
Since = Annotated[date | None, Field(description="YYYY-MM-DD; first day to include")]
Confirm = Annotated[
    bool,
    Field(description="must be true to apply; false (default) returns a preview only"),
]
StrategyStatus = Literal["active", "shadow", "retired"]
JobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled", "interrupted"]
AssetClass = Literal["equity", "crypto", "commodity", "bond"]
#: The kinds of message Stonks sends.
AlertCategory = Literal[
    "signal",
    "order",
    "risk",
    "system",
    "price_alert",
    "event_alert",
    "screen_alert",
    "briefing",
    "fill",
    "deploy",
]
#: A tuner name. Not a fixed list, so a new tuner (or a plugin) needs no
#: edit here: ``list_lab_tuners`` names them and the API checks them.
TunerName = Annotated[
    str,
    Field(
        pattern=r"^[a-z][a-z0-9_]{0,63}$",
        description="a tuner: grid, random, optuna, prescreen or another from list_lab_tuners",
    ),
]
#: The ``optuna`` tuner's sampler (``nsga2``: Pareto over ``multi``'s parts).
SamplerName = Literal["tpe", "nsga2", "random"]
#: An objective name, checked by the API against its registry like
#: :data:`TunerName`.
ObjectiveName = Annotated[
    str,
    Field(
        pattern=r"^[a-z][a-z0-9_]{0,63}$",
        description="an objective: sharpe, cagr, final_return, sortino, calmar, sharpe_dd, "
        "multi, a cv_ variant or another from list_lab_objectives",
    ),
]
#: A survival test id. Not a fixed list, so the schema cannot drift from the
#: API's registry: ``list_survival_tests`` names them and the API checks them.
SurvivalTestName = Annotated[
    str,
    Field(
        pattern=r"^[a-z][a-z0-9_]{0,63}$", description="a survival test id (list_survival_tests)"
    ),
]


Reason = Annotated[
    str | None,
    Field(
        max_length=2000,
        description="why (logged in the audit trail); required for demotions and overrides",
    ),
]
#: A change of the trading universe is refused without it (Owner UNIV2).
ChangeReason = Annotated[
    str | None,
    Field(
        max_length=500,
        description="why, kept in the audit log; needed when it changes what the daily "
        "trading run trades",
    ),
]
Override = Annotated[
    bool,
    Field(
        description="approve without a passing approval check; needs a reason of at least "
        "20 characters"
    ),
]
#: Explanations for the governed status routes' refusals.
STATUS_HINTS: dict[int, str] = {
    409: "The approval check refused it; wait for a passing paper period, or pass "
    "override=true with a reason of at least 20 characters",
    422: "The change needs a reason (and an override reason of at least 20 characters)",
}


def status_body(reason: str | None, override: bool = False) -> dict[str, Any]:
    """Body of a governed status-change route (``StatusChangeRequest``)."""
    # No actor: the API audits the owner of the MCP server's token.
    return drop_none({"reason": reason, "override": override or None})


RegisterStrategy = Annotated[
    bool,
    Field(description="put the result on trial whatever the verdict (needs confirm=true)"),
]
RegisterIfPasses = Annotated[
    bool,
    Field(
        description="put the result on trial only if every survival test passes "
        "(needs confirm=true)"
    ),
]
RegisterConfirm = Annotated[
    bool,
    Field(
        description="must be true with register_strategy / register_if_passes; otherwise a preview"
    ),
]
CostModelName = Literal["zero", "realistic", "ibkr_tiered", "ibkr_fixed"]
LabCostModel = Annotated[
    CostModelName | None,
    Field(description="transaction-cost preset (see list_cost_models); default [backtest.costs]"),
]
SurvivalPreset = Annotated[
    Literal["quick", "standard", "promotion"] | None,
    Field(
        description="named survival suite when survival_tests is omitted (default: "
        "`promotion` when registering, else `quick`)"
    ),
]
TestOptions = Annotated[
    dict[str, dict[str, Any]] | None,
    Field(
        description="options per survival test id, validated by each test (422 on an unknown "
        'test or option), e.g. {"oos": {"mode": "sharpe", "min_trades": 0}, '
        '"deflated_sharpe": {"min_dsr": 0.9}, "pbo": {"max_pbo": 0.3}, '
        '"mc_trades": {"n_paths": 2000}, "cost_stress": {"stress_multiplier": 3}}; '
        "each test must be in the suite"
    ),
]
Benchmark = Annotated[
    str | None,
    Field(
        max_length=32,
        description="benchmark to compare against: auto (SPY.US when priced, else EW), EW "
        "(equal-weight universe), a ticker such as QQQ.US, or none; default [lab] benchmark",
    ),
]
AccountCurrency = Annotated[
    str | None,
    Field(
        pattern=r"^[A-Z]{3}$",
        description="the one currency the test keeps its money in, e.g. EUR; shares in other "
        "currencies are converted at each day's rate. Default: the one most tickers trade in",
    ),
]
EmbargoBars = Annotated[
    int | None,
    Field(
        ge=0,
        le=10_000,
        description="trading bars skipped between the train and validation windows "
        "(a strategy's label horizon raises it); default [lab] embargo_bars",
    ),
]
Hypothesis = Annotated[
    str | None,
    Field(
        max_length=4000,
        description="the edge and who pays for it; recorded before tuning (trial ledger). "
        "At least 20 characters, with a premortem, to register a strategy and for every sweep",
    ),
]
Premortem = Annotated[
    str | None,
    Field(max_length=4000, description="how the strategy is expected to fail; recorded"),
]

#: HTTP status -> explanation prefixed to the API's error message.
Hints = Mapping[int, str]


def seg(value: str) -> str:
    """Path-safe id (see :func:`segment`), as a tool error when invalid.
    Every id interpolated into a URL goes through this."""
    try:
        return segment(value)
    except ApiError as exc:
        raise ToolError(str(exc)) from None


def iso(d: date | None) -> str | None:
    return d.isoformat() if d is not None else None


def drop_none(body: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in body.items() if v is not None}


def items(data: Any) -> Any:
    """Wrap a JSON list so a tool's structured output is always an object."""
    return {"items": data} if isinstance(data, list) else data


def page_of_list(answer: dict[str, Any], key: str, limit: int, offset: int) -> dict[str, Any]:
    """One page of the long list ``answer[key]``, for a route that gives it
    whole: ``count`` is its full length, ``next_offset`` where to go on. A
    page is never longer than a result may be, so no row is passed over."""
    rows = answer[key]
    end = offset + min(limit, MAX_ROWS)
    more = {"next_offset": end} if end < len(rows) else {}
    return {**answer, key: rows[offset:end], "count": len(rows), **more}


@dataclass(frozen=True)
class ToolContext:
    """What every tool module registers against: the server, the API
    client and the job-wait cap. API failures become tool errors whose
    text never contains the token."""

    server: MCPServer
    api: ApiClient
    max_wait_seconds: float = 600.0

    async def call(self, awaitable: Awaitable[Any], hints: Hints | None = None) -> Any:
        """``hints`` maps an HTTP status to a sentence put in front of the
        API's own message (e.g. why a 403 happened)."""
        try:
            return await awaitable
        except ApiError as exc:
            message = str(exc)
            if hints and exc.status in hints:
                message = f"{hints[exc.status]}. {message}"
            raise ToolError(self.api.redact(message)) from None

    async def get(
        self, path: str, params: dict[str, Any] | None = None, *, hints: Hints | None = None
    ) -> Any:
        return await self.call(self.api.get(path, params), hints)

    async def post(
        self, path: str, body: dict[str, Any] | None = None, *, hints: Hints | None = None
    ) -> Any:
        return await self.call(self.api.post(path, body), hints)

    async def post_or_job(self, path: str, body: dict[str, Any], job_path: str) -> dict[str, Any]:
        """POST ``path``. When the API says the work needs a background job
        (``needs_job``), start it at ``job_path`` and return the job."""
        try:
            return await self.api.post(path, body)
        except ApiError as exc:
            if exc.code != "needs_job":
                raise ToolError(self.api.redact(str(exc))) from None
        job = await self.post(job_path, body)
        return {"job": job, "next": "too slow for one call: use wait_for_job with this job's id"}

    async def patch(self, path: str, body: dict[str, Any], *, hints: Hints | None = None) -> Any:
        return await self.call(self.api.patch(path, body), hints)

    async def put(self, path: str, body: dict[str, Any], *, hints: Hints | None = None) -> Any:
        return await self.call(self.api.put(path, body), hints)

    async def delete(
        self, path: str, params: dict[str, Any] | None = None, *, hints: Hints | None = None
    ) -> Any:
        return await self.call(self.api.delete(path, params), hints)


async def queue_lab_run(
    t: ToolContext, path: str, body: dict[str, Any], confirm: bool, hints: Hints | None = None
) -> dict[str, Any]:
    """POST a lab run. Registering the result is a guarded write: with
    ``register_strategy`` / ``register_if_passes`` and no ``confirm`` it returns a preview and
    queues nothing; confirmed, it returns ``{"applied": True, "job": ...}``."""
    if not (body.get("register_strategy") or body.get("register_if_passes")):
        return await t.post(path, body, hints=hints)
    if not confirm:
        return lab_registration_preview(body)
    job = await t.post(path, body, hints=hints)
    return applied(job=job)


# --- old tool names ------------------------------------------------------------------

#: Old tool name -> its current name. The old names stay registered as
#: deprecated aliases so agents that learned them keep working. Reads are
#: ``get_*`` / ``list_*`` and queued work is ``run_*``.
ALIASES: dict[str, str] = {
    "health": "get_api_health",
    "live_risk": "get_live_risk",
    "risk_snapshots": "list_risk_snapshots",
    "tca_summary": "get_tca_summary",
    "trade_journal": "list_trade_journal",
    "order_tca": "get_order_tca",
    "backtest_draft": "run_draft_backtest",
    "lab_run_draft": "run_draft_lab",
}
_OLD_NAMES = {new: old for old, new in ALIASES.items()}


def add_alias(t: ToolContext, tool: Callable[..., Any], annotations: ToolAnnotations) -> None:
    """Register ``tool`` again under its old name (see :data:`ALIASES`)."""
    name = tool.__name__
    t.server.add_tool(
        tool,
        name=_OLD_NAMES[name],
        description=f"Deprecated alias of {name}. {inspect.getdoc(tool) or ''}".strip(),
        annotations=annotations,
    )


# --- declarative parameterless reads ------------------------------------------------


@dataclass(frozen=True)
class RouteRead:
    """A read tool that is exactly one parameterless ``GET``: adding one
    is a row in a table. JSON lists come back as ``{"items": [...]}``."""

    name: str
    path: str
    description: str


def register_route_reads(t: ToolContext, routes: Iterable[RouteRead]) -> None:
    for route in routes:
        names = [route.name]
        if route.name in _OLD_NAMES:
            names.append(_OLD_NAMES[route.name])
        for name in names:
            prefix = "" if name == route.name else f"Deprecated alias of {route.name}. "
            t.server.add_tool(
                _route_tool(t, route.path),
                name=name,
                description=prefix + route.description,
                annotations=READ,
            )


def _route_tool(t: ToolContext, path: str):
    async def tool() -> dict[str, Any]:
        return items(await t.get(path))

    return tool
