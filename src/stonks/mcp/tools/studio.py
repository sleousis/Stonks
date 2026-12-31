"""Strategy Studio tools: rule templates and schema, drafts, validation,
draft backtests / lab runs (jobs), and guarded register / enable / disable.

Code drafts (``kind='code'``) are Python that runs only in the locked-down
sandbox (no network, no secrets, no data files). The API refuses them with
403 unless ``[api] allow_code_strategies`` is on (an admin console setting),
and MCP cannot change that setting. A draft's source goes in through
``create_draft`` and ``update_draft`` and never comes back out.
"""

# No ``from __future__ import annotations`` (see common.py).

import asyncio
from datetime import datetime
from typing import Annotated, Any, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from stonks.mcp.guards import applied, draft_preview, preview
from stonks.mcp.tools.common import (
    EDIT,
    GUARDED_CREATE,
    JOB,
    READ,
    STATUS_CHANGE,
    STATUS_HINTS,
    BarInterval,
    Benchmark,
    Confirm,
    DraftId,
    EmbargoBars,
    Hypothesis,
    IsoDate,
    LabCostModel,
    Limit,
    ObjectiveName,
    Offset,
    Override,
    Premortem,
    Reason,
    RegisterConfirm,
    RegisterIfPasses,
    RegisterStrategy,
    RouteRead,
    StrategyId,
    SurvivalPreset,
    SurvivalTestName,
    TestOptions,
    Tickers,
    ToolContext,
    TunerName,
    add_alias,
    drop_none,
    iso,
    queue_lab_run,
    register_route_reads,
    seg,
    status_body,
    step_up_refusal,
)

ROUTE_READS: tuple[RouteRead, ...] = (
    RouteRead(
        "list_studio_templates",
        "/api/studio/templates",
        "Starter rule specs (id, title, description, spec) for building a rule draft.",
    ),
    RouteRead(
        "get_rule_schema",
        "/api/studio/schema",
        "JSON Schema of a Studio rule spec (version 1): indicators, entry/exit "
        "conditions, ranking. Use it to write a draft's spec.",
    ),
    RouteRead(
        "get_flow_schema",
        "/api/studio/flow/schema",
        "JSON Schema of a strategy as blocks: every block kind with its settings, bounds and "
        "inputs.",
    ),
    RouteRead(
        "get_studio_capabilities",
        "/api/studio/capabilities",
        "What the Studio allows on this server: whether Python code drafts are allowed "
        "(code_strategies, an admin setting MCP cannot change) and the draft kinds you can "
        "create.",
    ),
)

#: Prefix for the API's 403 on code drafts.
HINTS = {
    403: "Code strategies are off on this Stonks server (an admin turns on Python "
    "strategies in the console settings; MCP cannot change it)"
}

DraftName = Annotated[str, Field(min_length=1, max_length=100, description="draft name")]
Spec = Annotated[
    dict[str, Any],
    Field(description="rule spec (see get_rule_schema); constructor params for code drafts"),
]
SourceCode = Annotated[
    str | None,
    Field(
        description="Python source of a code draft: one subclass of "
        "stonks.strategies.base.BaseStrategy with an id, a hypothesis (why it should work, needed "
        "before a lab run), parameter_spec() (a list of "
        "stonks.core.params.ParameterSpec), estimate_return(ticker, as_of, lake) -> float and "
        "decide(my_picks, portfolio, prices, as_of) -> list of stonks.core.types.Order. Runs "
        "only in the sandbox (no network, secrets or files). Needs code_strategies on"
    ),
]


StrategyBlocks = Annotated[
    dict[str, Any],
    Field(
        description="a strategy as blocks (see get_flow_schema): blocks, and for each the blocks "
        "it reads under in"
    ),
]
FlowEdits = Annotated[
    list[dict[str, Any]],
    Field(
        min_length=1,
        max_length=500,
        description="in order, each with op: add_block {block: {id, kind, set, in}}, "
        "remove_block {id}, set_fields {id, set} (null is the default), "
        "set_try {id, field, low, high} (a range the lab may try, for a setting with can_try "
        "or one condition such as all[0]. Leave out low and high to stop), "
        "connect {to, input, from}, disconnect {to, input}, "
        "set_off {id, off} (a block that is off does nothing), "
        "upgrade_block {id} (to the newest version of its maths, see get_draft_upgrades), "
        "set_text {name, description, hypothesis}, set_interval {interval}, "
        "set_view {id, view: {x, y, colour, collapsed}} (layout only)",
    ),
]


ProposalId = Annotated[str, Field(pattern=r"^prop_[0-9a-f]{12}$", description="suggestion id")]


#: Fields of a draft or its check that never leave through a tool: what a
#: tool returns is read by a model (REQ-STRAT-SEC-7).
_WITHHELD = frozenset({"source_code", "error_detail"})


def _shown(body: dict[str, Any]) -> dict[str, Any]:
    """An API answer about a draft without its source and raw errors."""
    return {k: v for k, v in body.items() if k not in _WITHHELD}


def _suggestion(body: dict[str, Any]) -> dict[str, Any]:
    """A suggestion in few words. The person sees it drawn, before and after."""
    check = body.get("check") or {}
    out: dict[str, Any] = {
        "id": body["id"],
        "draft_id": body["draft_id"],
        "status": body["status"],
        "name": body["name"],
        "said_back": body["said_back"],
        "changes": [c["text"]["en"] for c in body["changes"]],
        "chosen_by_you": [c["text"]["en"] for c in body["chosen"]],
        "missing": [m["en"] for m in body["missing"]],
        "ready_to_test": check.get("ready"),
        "problems": [p["message"]["en"] for p in check.get("problems") or []],
        "out_of_date": body["out_of_date"],
        "result_draft": body["result_draft"],
    }
    if body["status"] == "open":
        out["next"] = (
            "Nothing changed. Tell the person in one sentence what is missing."
            if body["missing"]
            else "Nothing changed yet. The person looks at it before and after, and accepts or "
            f"rejects it at /studio/suggestion/{body['id']}."
        )
    return out


def register(t: ToolContext) -> None:
    register_route_reads(t, ROUTE_READS)
    server = t.server

    def draft_path(draft_id: str, action: str = "") -> str:
        suffix = f"/{action}" if action else ""
        return f"/api/studio/drafts/{seg(draft_id)}{suffix}"

    @server.tool(annotations=READ)
    async def validate_rule_spec(spec: Spec) -> dict[str, Any]:
        """Validate a rule spec without saving it (no smoke run): valid + issues."""
        return _shown(await t.post("/api/studio/spec/validate", {"spec": spec}))

    @server.tool(annotations=READ)
    async def get_block_catalogue(
        search: Annotated[
            str, Field(max_length=100, description="words of a name, English or Greek")
        ] = "",
    ) -> dict[str, Any]:
        """The blocks a strategy is made of: what each gives and reads, its
        settings with bounds, and its names in English and Greek. Search to
        keep the answer short, for example 'average' or 'fallen'."""
        return await t.get("/api/studio/blocks", {"q": search})

    @server.tool(annotations=READ)
    async def find_strategy_blocks(
        ideas: Annotated[
            list[Annotated[str, Field(min_length=1, max_length=200)]],
            Field(
                min_length=1,
                max_length=8,
                description="one plain phrase per part of the idea, such as '50 day average', "
                "'sell after a fall of 5%', 'hold at most 10', or a kind from every_block",
            ),
        ],
    ) -> dict[str, Any]:
        """Which strategy blocks do each part of an idea: what a block gives,
        what it reads (in) and its settings with bounds (set). `missing` names
        what no block can do: tell the person, and never build something
        simpler in its place. `every_block` is the whole list. Then call
        propose_flow_edits."""
        return await t.get("/api/studio/blocks/find", {"idea": ideas})

    @server.tool(annotations=JOB)
    async def propose_flow_edits(
        said_back: Annotated[
            str,
            Field(
                min_length=1,
                max_length=600,
                description="the idea as you understood it, in one or two plain sentences, in the "
                "person's language",
            ),
        ],
        edits: Annotated[
            list[dict[str, Any]],
            Field(
                max_length=500,
                description="in order, each with op: add_block {block: {id, kind, set, in}}, "
                "remove_block {id}, set_fields {id, set}, connect {to, input, from}, "
                "disconnect {to, input}, set_off {id, off}, set_text {name, description, "
                "hypothesis}, set_interval {interval}. Empty when missing is given",
            ),
        ],
        draft_id: Annotated[
            str | None, Field(max_length=64, description="the draft to change, or none: a new idea")
        ] = None,
        revision: Annotated[
            str | None, Field(max_length=64, description="the revision get_draft_flow returned")
        ] = None,
        name: Annotated[
            str | None, Field(max_length=100, description="a short name for a new idea")
        ] = None,
        chosen: Annotated[
            list[dict[str, Any]] | None,
            Field(
                max_length=20,
                description="every value the person did not give and you picked: {block, setting}",
            ),
        ] = None,
        missing: Annotated[
            list[str] | None,
            Field(
                max_length=10,
                description="what the idea needs and no block can do: an id find_strategy_blocks "
                "gave, or a few words",
            ),
        ] = None,
        asked: Annotated[
            str | None,
            Field(max_length=8000, description="the person's own words, checked for such things"),
        ] = None,
    ) -> dict[str, Any]:
        """Suggest a strategy, or a change to one, for the person to accept.
        Nothing changes until they do. A new idea needs blocks for the names
        (names.*), what it measures (measure.*), when it buys (decide.when),
        what it holds (decide.hold, reads names, buy, sell and rank), how much
        of each (size.*, reads picks) and the end (targets, reads weights). A
        block says what it reads under in, by block id. decide.when has all,
        any or not with rows such as ["fast", ">", "slow"] where fast and slow
        are names under its in, or ["rsi", "<", 30]. The edits pass the same
        checks as a person's: when refused, fix every problem named and send
        the whole list again."""
        body = drop_none(
            {
                "said_back": said_back,
                "edits": edits,
                "draft_id": draft_id,
                "revision": revision,
                "name": name,
                "chosen": chosen,
                "missing": missing,
                "asked": asked[:8000] if asked else None,
            }
        )
        return _suggestion(await t.post("/api/studio/proposals", body))

    @server.tool(annotations=READ)
    async def get_flow_proposal(proposal_id: ProposalId) -> dict[str, Any]:
        """One suggested change: whether the person accepted or rejected it,
        and the draft it went into (result_draft)."""
        return _suggestion(await t.get(f"/api/studio/proposals/{seg(proposal_id)}"))

    @server.tool(annotations=READ)
    async def check_flow(document: StrategyBlocks) -> dict[str, Any]:
        """Check a strategy as blocks without saving it: ready, and every
        problem with the block, the field and one fix (its edits can go to
        edit_draft_flow)."""
        return await t.post("/api/studio/flow/check", {"document": document})

    @server.tool(annotations=READ)
    async def get_draft_flow(draft_id: DraftId) -> dict[str, Any]:
        """One rule draft as blocks, with its layout, its check and the
        revision edit_draft_flow needs. Say its notes with every result: they
        mark names chosen knowing what happened later."""
        return await t.get(draft_path(draft_id, "flow"))

    @server.tool(annotations=EDIT)
    async def edit_draft_flow(
        draft_id: DraftId,
        revision: Annotated[
            str, Field(description="the revision get_draft_flow or your last change returned")
        ],
        edits: FlowEdits,
    ) -> dict[str, Any]:
        """Change a rule draft as blocks: all edits or none. Give the revision
        of get_draft_flow (or of the last change). A 409 means somebody else
        changed the draft: read it again. The answer has the new revision and
        undo, the edits that take the change back."""
        body = {"revision": revision, "edits": edits}
        return await t.post(draft_path(draft_id, "flow/edits"), body)

    @server.tool(annotations=READ)
    async def get_flow_values(
        draft_id: DraftId,
        ticker: Annotated[
            str | None,
            Field(
                max_length=32,
                description="the stock to explain, e.g. AAPL.US; default one of the names shown",
            ),
        ] = None,
        day: Annotated[
            IsoDate | None, Field(description="YYYY-MM-DD; default the practice end")
        ] = None,
        own: Annotated[
            list[str] | None, Field(max_length=5, description="up to 5 tickers of your own to add")
        ] = None,
        test: Annotated[
            str | None,
            Field(
                max_length=64,
                description="the job id of a finished test of this draft, to explain one of its trades",
            ),
        ] = None,
        bought: Annotated[
            datetime | None, Field(description="when the trade filled, or its day alone")
        ] = None,
        later: Annotated[
            bool, Field(description="also give the prices after the day, up to the practice end")
        ] = False,
    ) -> dict[str, Any]:
        """What every block of a rule draft says for one stock up to one day
        (default: the practice end), and how many of about 20 names say yes.
        Signals, counts and holdings only, never a return, so it is free and
        is no check. Holdings cover only the names shown: say "among these
        stocks". `missing` names stocks with no bars, nothing is fetched.
        `trace` says why it bought or did not buy the stock that day, block by
        block, and `stopped_by` names a block that said yes for no name. To
        explain a trade of a test, give its job id as `test`, the ticker and
        its `bought` time. `later` adds the prices after the day, `next_day`
        is the next day with a price and `next_signal` the next day the
        stock says buy."""
        body = drop_none(
            {
                "ticker": ticker,
                "day": iso(day) if day else None,
                "own": own,
                "test": test,
                "bought": bought.isoformat() if bought else None,
                "later": later or None,
            }
        )
        answer: dict[str, Any] = {}
        for _ in range(5):
            answer = await t.post(draft_path(draft_id, "flow/values"), body)
            if answer.get("status") != "waiting":
                break
            await asyncio.sleep(1.0)
        return answer

    @server.tool(annotations=JOB)
    async def quick_test_draft(
        draft_id: DraftId,
        own: Annotated[
            list[str] | None, Field(max_length=5, description="up to 5 tickers of your own to add")
        ] = None,
    ) -> dict[str, Any]:
        """Queue a quick test of a rule draft: the real backtest over up to
        20 names Stonks picks from the strategy's lineage and 5 years up to
        the practice end, plus up to 5 names of your own. It counts as one
        check and is never a lab run, a trial or an approval check. Returns the job:
        wait_for_job for the BacktestResult."""
        return await t.post(draft_path(draft_id, "quick-test"), drop_none({"own": own}))

    @server.tool(annotations=JOB)
    async def fetch_flow_value_names(
        draft_id: DraftId,
        tickers: Tickers,
        day: Annotated[
            IsoDate | None,
            Field(description="YYYY-MM-DD; the day the values are for; default the practice end"),
        ] = None,
    ) -> dict[str, Any]:
        """Fetch the bars a rule draft's block values lack (the `missing`
        names of get_flow_values) as the lab's data job. Returns the job:
        wait_for_job, then ask get_flow_values again."""
        body = drop_none({"tickers": tickers, "day": iso(day) if day else None})
        return await t.post(draft_path(draft_id, "flow/values/fetch"), body)

    @server.tool(annotations=READ)
    async def estimate_draft_test(
        draft_id: DraftId,
        universe: Tickers,
        start: IsoDate,
        end: IsoDate,
        interval: BarInterval = "1d",
    ) -> dict[str, Any]:
        """What a backtest of a rule draft would cost before it starts. Over
        the limit it would be refused: offer fewer names (names_that_fit) or
        a lab run, never a shorter window. Nothing runs and nothing counts."""
        body = {"universe": universe, "start": iso(start), "end": iso(end), "interval": interval}
        return await t.post(draft_path(draft_id, "estimate"), body)

    @server.tool(annotations=READ)
    async def get_strategy_flow(strategy_id: StrategyId) -> dict[str, Any]:
        """A registered rule strategy as blocks, to read only. Copy its
        document into create_draft (flow) to change it."""
        return await t.get(f"/api/studio/strategies/{seg(strategy_id)}/flow")

    @server.tool(annotations=READ)
    async def list_drafts(limit: Limit = 50, offset: Offset = 0) -> dict[str, Any]:
        """Studio drafts (strategies being edited), with status and registered strategy."""
        page = await t.get("/api/studio/drafts", {"limit": limit, "offset": offset}, hints=HINTS)
        return {**page, "items": [_shown(d) for d in page.get("items") or []]}

    @server.tool(annotations=READ)
    async def get_draft(draft_id: DraftId) -> dict[str, Any]:
        """One Studio draft: spec, kind, status and its registered strategy's
        status. A code draft's Python is never returned: read it in the Studio."""
        return _shown(await t.get(draft_path(draft_id), hints=HINTS))

    @server.tool(annotations=READ)
    async def list_draft_backtests(
        draft_id: DraftId, limit: Limit = 20, offset: Offset = 0
    ) -> dict[str, Any]:
        """A draft's finished backtests, newest first (return, Sharpe, worst
        drop, trades), and n_tries: how often the draft was tried. Use it to
        compare versions, and always give a Sharpe ratio with n_tries. The
        rules a backtest ran are in its job's params (get_job)."""
        path = draft_path(draft_id, "backtests")
        return await t.get(path, {"limit": limit, "offset": offset}, hints=HINTS)

    @server.tool(annotations=READ)
    async def get_draft_checks(draft_id: DraftId) -> dict[str, Any]:
        """How often a rule draft's strategy was checked, with its copies, and
        its practice end: the last day a backtest or lab run of it reads.
        Later months are kept back for a final check, so a window past it is
        cut. The more checks, the likelier a good result is luck: say the
        count next to one. Only a person moves the practice end, in the
        Studio, and only a person does its one final check there."""
        return await t.get(draft_path(draft_id, "checks"), hints=HINTS)

    @server.tool(annotations=READ)
    async def compare_draft_versions(
        draft_id: DraftId,
        first: Annotated[int, Field(ge=1, description="number of one version")],
        second: Annotated[int, Field(ge=1, description="number of the other version")],
    ) -> dict[str, Any]:
        """Two saved versions of a rule draft: what changed, in words, and the
        newest backtest of each with how often the strategy was checked by
        then. Repeat its caveat when there is one: the two results then do
        not answer the same question."""
        query = {"first": first, "second": second}
        return await t.get(draft_path(draft_id, "compare"), query, hints=HINTS)

    @server.tool(annotations=READ)
    async def get_draft_upgrades(draft_id: DraftId) -> dict[str, Any]:
        """Blocks of a rule draft that have a newer version of their maths, and
        how the buy signals would differ. A strategy keeps the version it was
        built on until edit_draft_flow sends upgrade_block. No result is
        shown, so this counts as no check."""
        return {"upgrades": await t.get(draft_path(draft_id, "upgrades"), hints=HINTS)}

    @server.tool(annotations=JOB)
    async def create_draft(
        name: DraftName,
        spec: Annotated[
            Spec | None,
            Field(
                description="rule spec (see get_rule_schema); constructor params for code drafts"
            ),
        ] = None,
        kind: Annotated[
            Literal["rule", "code"],
            Field(description="rule (blocks or a spec) or code (Python in the sandbox)"),
        ] = "rule",
        source_code: SourceCode = None,
        flow: Annotated[
            StrategyBlocks | None,
            Field(
                description="a rule draft as blocks (see get_flow_schema): blocks, and for each the blocks it reads under in. Instead of spec"
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Create a Studio draft (saved, not registered, never traded). Rule
        drafts take a spec, or a flow (the strategy as blocks); code drafts (kind code) take source_code, run only
        in the sandbox and are refused (403) unless get_studio_capabilities
        says code_strategies is true. Test a draft with validate_draft."""
        body = drop_none(
            {"name": name, "kind": kind, "spec": spec, "source_code": source_code, "flow": flow}
        )
        return _shown(await t.post("/api/studio/drafts", body, hints=HINTS))

    @server.tool(annotations=EDIT)
    async def update_draft(
        draft_id: DraftId,
        name: Annotated[
            str | None,
            Field(min_length=1, max_length=100, description="the new name; left out: unchanged"),
        ] = None,
        spec: Annotated[dict[str, Any] | None, Field(description="replaces the spec")] = None,
        source_code: SourceCode = None,
        base_revision: Annotated[
            int | None,
            Field(ge=1, description="revision of the draft you read; refused if it moved on"),
        ] = None,
    ) -> dict[str, Any]:
        """Overwrite fields of a draft (only the ones given). Pass the revision
        you read, so a change made meanwhile is never lost. A registered
        strategy keeps the version it was registered with."""
        body = drop_none({"name": name, "spec": spec, "source_code": source_code})
        if not body:
            raise ToolError("update_draft needs at least one of name, spec, source_code")
        body |= drop_none({"base_revision": base_revision})
        return _shown(await t.patch(draft_path(draft_id), body, hints=HINTS))

    @server.tool(annotations=JOB)
    async def validate_draft(
        draft_id: DraftId,
        tickers: Annotated[
            list[str] | None,
            Field(max_length=20, description="lake tickers to smoke-run on; default sample data"),
        ] = None,
        as_of: Annotated[
            IsoDate | None,
            Field(description="YYYY-MM-DD; the day the smoke run decides on; default the latest"),
        ] = None,
        bars: Annotated[int | None, Field(ge=1, le=250, description="bars to evaluate")] = None,
    ) -> dict[str, Any]:
        """Validate a draft and smoke-run it (on lake tickers or synthetic data).
        Saves nothing. A code draft's Python runs in the sandbox on sample data."""
        body = drop_none({"tickers": tickers, "as_of": iso(as_of), "bars": bars})
        return _shown(await t.post(draft_path(draft_id, "validate"), body, hints=HINTS))

    @server.tool(annotations=JOB)
    async def run_draft_backtest(
        draft_id: DraftId,
        universe: Tickers,
        start: IsoDate,
        end: IsoDate,
        interval: BarInterval = "1d",
        initial_cash: Annotated[
            float, Field(gt=0, description="starting cash of the test")
        ] = 10_000.0,
        threshold: Annotated[
            float,
            Field(
                description="buy only when the expected return is above this fraction (0.01 is 1%)"
            ),
        ] = 0.0,
        rebalance_every_bars: Annotated[
            int, Field(ge=1, description="decide every this many bars (1: every bar)")
        ] = 1,
        slippage_bps: Annotated[
            float, Field(ge=0, description="price lost on every fill, in basis points (100 is 1%)")
        ] = 0.0,
        fee_per_trade: Annotated[
            float, Field(ge=0, description="money taken off per trade, in the test's currency")
        ] = 0.0,
        cost_model: LabCostModel = None,
        benchmark: Benchmark = None,
    ) -> dict[str, Any]:
        """Queue a backtest of a draft. Returns the job; wait_for_job gives the
        BacktestResult. Simulated only: never places real orders."""
        body = drop_none(
            {
                "universe": universe,
                "start": iso(start),
                "end": iso(end),
                "interval": interval,
                "initial_cash": initial_cash,
                "threshold": threshold,
                "rebalance_every_bars": rebalance_every_bars,
                "slippage_bps": slippage_bps,
                "fee_per_trade": fee_per_trade,
                "cost_model": cost_model,
                "benchmark": benchmark,
            }
        )
        return await t.post(draft_path(draft_id, "backtests"), body, hints=HINTS)

    @server.tool(annotations=JOB)
    async def run_draft_lab(
        draft_id: DraftId,
        universe: Tickers,
        start: IsoDate,
        end: IsoDate,
        survival_tests: Annotated[
            list[SurvivalTestName] | None,
            Field(description="survival suite; server default when omitted"),
        ] = None,
        tuner: TunerName = "random",
        objective: ObjectiveName = "sharpe",
        budget: Annotated[int, Field(ge=1, le=1000, description="tuner trials")] = 20,
        train_ratio: Annotated[
            float,
            Field(
                gt=0,
                lt=1,
                description="share of the window used for tuning (0.7: the last 30% is held back)",
            ),
        ] = 0.7,
        interval: BarInterval = "1d",
        seed: Annotated[
            int, Field(description="random seed: the same seed gives the same run")
        ] = 0,
        register_strategy: RegisterStrategy = False,
        register_if_passes: RegisterIfPasses = False,
        confirm: RegisterConfirm = False,
        preset: SurvivalPreset = None,
        cost_model: LabCostModel = None,
        hypothesis: Hypothesis = None,
        premortem: Premortem = None,
        test_options: TestOptions = None,
        benchmark: Benchmark = None,
        embargo_bars: EmbargoBars = None,
    ) -> dict[str, Any]:
        """Queue tune -> fit -> survival suite for a draft (a rule draft's spec
        is fixed; a code draft is tuned). It needs a hypothesis of at least 20
        characters first: pass one, or keep it in the spec (a code draft's
        class declares it). Returns the job; wait_for_job gives
        the verdict and survival reports. Registering (register_strategy, or
        register_if_passes for a passing run only) needs confirm=true
        (preview otherwise), like register_draft."""
        body = drop_none(
            {
                "universe": universe,
                "start": iso(start),
                "end": iso(end),
                "survival_tests": survival_tests,
                "tuner": tuner,
                "objective": objective,
                "budget": budget,
                "train_ratio": train_ratio,
                "interval": interval,
                "seed": seed,
                "register_strategy": register_strategy,
                "register_if_passes": register_if_passes or None,
                "preset": preset,
                "cost_model": cost_model,
                "hypothesis": hypothesis,
                "premortem": premortem,
                "test_options": test_options,
                "benchmark": benchmark,
                "embargo_bars": embargo_bars,
            }
        )
        return await queue_lab_run(t, draft_path(draft_id, "lab-runs"), body, confirm, HINTS)

    add_alias(t, run_draft_backtest, JOB)
    add_alias(t, run_draft_lab, JOB)

    @server.tool(annotations=STATUS_CHANGE)
    async def delete_draft(draft_id: DraftId, confirm: Confirm = False) -> dict[str, Any]:
        """Delete one of your Studio drafts. A strategy already registered
        from it stays registered. Without confirm=true returns a preview
        (the draft's name, kind and status) and deletes nothing."""
        draft = await t.get(draft_path(draft_id), hints=HINTS)
        summary = {k: draft.get(k) for k in ("id", "name", "kind", "status")}
        if not confirm:
            warnings = ["deletes the draft and its spec, and this cannot be undone"]
            if draft.get("registered_strategy_id"):
                warnings.append(
                    f"strategy {draft['registered_strategy_id']} registered from it stays"
                )
            return preview(draft=summary, warnings=warnings)
        await t.delete(draft_path(draft_id), hints=HINTS)
        return applied(deleted=summary)

    async def guarded(
        draft_id: str,
        action: str,
        confirm: bool,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        draft = await t.get(draft_path(draft_id), hints=HINTS)
        if confirm and action == "enable":
            raise step_up_refusal("Enabling a draft (an approval)")
        if not confirm:
            strategy = None
            sid = draft.get("registered_strategy_id")
            if action != "register" and sid:
                strategy = await t.get(f"/api/strategies/{seg(sid)}")
            extra = {k: v for k, v in (body or {}).items() if k != "actor"}
            if action == "register":  # names that test well and then never trade
                try:
                    extra["daily_run"] = await t.get(draft_path(draft_id, "trial-check"))
                except ToolError as err:  # a preview needs no token, this check does
                    extra["daily_run"] = {"not_checked": str(err)}
            return draft_preview(draft, action, strategy) | extra
        updated = await t.post(draft_path(draft_id, action), body, hints=HINTS | STATUS_HINTS)
        return applied(
            action=action,
            previous_strategy_status=draft.get("strategy_status"),
            draft=_shown(updated),
        )

    @server.tool(annotations=GUARDED_CREATE)
    async def register_draft(draft_id: DraftId, confirm: Confirm = False) -> dict[str, Any]:
        """Put a draft's strategy on trial (a test book, never traded until
        enabled). Without confirm=true returns a preview and changes nothing:
        its daily_run says which of its names the daily run does not trade."""
        return await guarded(draft_id, "register", confirm)

    @server.tool(annotations=STATUS_CHANGE)
    async def enable_draft(
        draft_id: DraftId,
        confirm: Confirm = False,
        reason: Reason = None,
        override: Override = False,
    ) -> dict[str, Any]:
        """Approve a registered draft's strategy (`active`) so trading runs rank
        and trade it. Same approval check as promote_strategy (override=true needs a
        reason of at least 20 characters). Without confirm=true returns a preview
        (survival results, warnings) and changes nothing. Enabling needs a fresh
        second factor (STRAT3), which an MCP token never has: with confirm=true
        this tool refuses and points at the web app."""
        return await guarded(draft_id, "enable", confirm, status_body(reason, override))

    @server.tool(annotations=STATUS_CHANGE)
    async def disable_draft(
        draft_id: DraftId, confirm: Confirm = False, reason: Reason = None
    ) -> dict[str, Any]:
        """Move a registered draft's strategy back on trial (stops trading it).
        Needs a reason. Without confirm=true returns a preview and changes nothing."""
        return await guarded(draft_id, "disable", confirm, status_body(reason))
