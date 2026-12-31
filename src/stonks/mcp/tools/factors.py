"""Factor tools (roadmap 22.2, 22.3, 22.8): read the factor library, check
a formula, read factor values at a date (all read only), queue a factor
tear sheet, a rank test or a factor bench (research jobs), and keep your own ranking systems
(REQ-LEAD-RANK-1) and trained ranking models (REQ-LEAD-RANK-18). Deleting
one needs ``confirm=true``; without it the tool returns a preview."""

# No ``from __future__ import annotations`` (see common.py).

from typing import Annotated, Any, Literal

from mcp.types import ToolAnnotations
from pydantic import Field

from stonks.mcp.guards import applied, preview
from stonks.mcp.tools.common import (
    EDIT,
    JOB,
    READ,
    WRITE,
    BarInterval,
    Confirm,
    IsoDate,
    Limit,
    Offset,
    Ticker,
    ToolContext,
    drop_none,
    iso,
    items,
    seg,
)
from stonks.mcp.tools.jobs import MinNames

FactorRef = Annotated[
    str,
    Field(
        min_length=1,
        max_length=2000,
        description="a library factor id (e.g. mom_12_1, ROC20, piotroski_f) or a formula "
        "such as '$close / Ref($close, 20) - 1', or one of your ranking systems (rks_..., "
        "or one version of it, rks_...@3)",
    ),
]
Universe = Annotated[
    list[str] | None, Field(description="instrument ids; or name a stored universe_id")
]
UniverseId = Annotated[str | None, Field(description="a stored universe id (or give universe)")]
RankingTree = Annotated[
    dict[str, Any],
    Field(
        description='the tree: {"root": {"children": [...]}, "missing": "middle" or "lowest"}. '
        'A child is a factor {"factor": "mom_12_1", "weight": 2, "direction": "higher" or '
        '"lower"} or a group {"kind": "group", "name": "Value", "weight": 1, "children": '
        "[...]}. At most 50 factors"
    ),
]
#: Removes one of your ranking systems.
RANKING_DELETE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
)
_RANKINGS = "/api/factors/rankings"
_MODELS = "/api/factors/ranking-models"


def register(t: ToolContext) -> None:
    server = t.server

    @server.tool(annotations=READ)
    async def list_factors(
        family: Annotated[str | None, Field(description="e.g. momentum, value, kbar")] = None,
        set: Annotated[
            str | None, Field(description="alpha158, classic, fundamentals, screen, ...")
        ] = None,
        kind: Annotated[
            Literal["expression", "fundamental", "screen"] | None,
            Field(
                description="only formulas (expression), only factors on statements "
                "(fundamental) or only the screener's price metrics (screen)"
            ),
        ] = None,
    ) -> dict[str, Any]:
        """The factor library: every factor with its family, direction,
        formula and hypothesis, plus the sets and families to filter by."""
        return await t.get(
            "/api/factors", params=drop_none({"family": family, "set": set, "kind": kind})
        )

    @server.tool(annotations=READ)
    async def get_factor(
        factor_id: Annotated[
            str, Field(description="a factor id from list_factors, e.g. mom_12_1")
        ],
    ) -> dict[str, Any]:
        """One library factor: formula, family, direction, hypothesis and
        warm-up in bars."""
        return await t.get(f"/api/factors/{seg(factor_id)}")

    @server.tool(annotations=READ)
    async def check_factor_expression(
        expression: Annotated[
            str,
            Field(
                min_length=1,
                max_length=2000,
                description="the formula, e.g. Mean($close, 5) / $close",
            ),
        ],
    ) -> dict[str, Any]:
        """Check a formula in the factor expression language: whether it
        parses and is point in time (no future reads, no raw price levels
        that later splits would change), its canonical form and warm-up."""
        return await t.post("/api/factors/check", {"expression": expression})

    @server.tool(annotations=READ)
    async def get_factor_values(
        factor: FactorRef,
        as_of: IsoDate,
        universe: Universe = None,
        universe_id: UniverseId = None,
    ) -> dict[str, Any]:
        """Each universe name's factor value known at the close of as_of,
        ranked best first in the factor's direction. A big universe or a slow
        formula runs as a job instead: the answer then holds ``job``, and
        wait_for_job returns the values."""
        body = drop_none(
            {
                "factor": factor,
                "as_of": iso(as_of),
                "universe": universe,
                "universe_id": universe_id,
            }
        )
        return await t.post_or_job("/api/factors/values", body, "/api/factors/values/jobs")

    @server.tool(annotations=READ)
    async def get_factor_value_sources(
        factor: FactorRef,
        ticker: Ticker,
        as_of: IsoDate,
        periods: Annotated[int, Field(ge=1, le=12, description="newest periods per frequency")] = 2,
    ) -> dict[str, Any]:
        """Where the statement values behind one name's factor value on
        as_of came from: per value its source (sec: the figure as filed with
        the SEC, vendor: the data vendor's value where the SEC data has
        none), the SEC filing's accession number, the filing date and the
        evidence grade. Empty sources for a factor on prices."""
        body = {"factor": factor, "ticker": ticker, "as_of": iso(as_of), "periods": periods}
        return await t.post("/api/factors/sources", body)

    @server.tool(annotations=JOB)
    async def run_factor_tearsheet(
        factor: FactorRef,
        start: IsoDate,
        end: IsoDate,
        universe: Universe = None,
        universe_id: UniverseId = None,
        interval: BarInterval = "1d",
        horizons: Annotated[
            list[int] | None,
            Field(description="forward-return horizons in bars; default [1, 5, 21]"),
        ] = None,
        every_bars: Annotated[int, Field(ge=1, description="sample every N bars")] = 5,
        n_quantiles: Annotated[
            int,
            Field(
                ge=2, le=20, description="how many equal groups to split the ranked tickers into"
            ),
        ] = 5,
        min_names: MinNames = 5,
    ) -> dict[str, Any]:
        """Queue a factor tear sheet: IC per horizon and by sector, asset
        class and size, returns per quantile, factor alpha and beta, a
        monthly IC heatmap and turnover. Needs at least 10 tickers (else
        n/a). Returns the job; use wait_for_job for the result. Research
        only: writes nothing."""
        body = drop_none(
            {
                "factor": factor,
                "universe": universe,
                "universe_id": universe_id,
                "start": iso(start),
                "end": iso(end),
                "interval": interval,
                "horizons": horizons,
                "every_bars": every_bars,
                "n_quantiles": n_quantiles,
                "min_names": min_names,
            }
        )
        return await t.post("/api/factors/tearsheets", body)

    @server.tool(annotations=JOB)
    async def run_rank_test(
        factor: Annotated[
            str,
            Field(
                min_length=1,
                max_length=2000,
                description="a library factor id, a formula, or one of your ranking system ids "
                "(rks_...)",
            ),
        ],
        start: IsoDate,
        end: IsoDate,
        universe: Universe = None,
        universe_id: UniverseId = None,
        interval: BarInterval = "1d",
        n_buckets: Annotated[Literal[5, 10, 20], Field(description="how many buckets")] = 10,
        every_bars: Annotated[int, Field(ge=1, le=252, description="decide every N bars")] = 21,
        benchmark: Annotated[str, Field(description="a ticker, EW, auto or none")] = "auto",
        cash: Annotated[float, Field(gt=0, description="starting money of each bucket")] = 1e6,
        currency: Annotated[
            str | None,
            Field(
                pattern=r"^[A-Z]{3}$",
                description="what cash is counted in; refused when the names trade in another",
            ),
        ] = None,
        min_names: MinNames = 5,
    ) -> dict[str, Any]:
        """Queue a rank test: the names in buckets by the factor or ranking
        system on each decision bar, each bucket a book after costs. Up to
        5,000 names on daily bars. It counts as a trial. Returns the job; use
        wait_for_job for the result. Research only: places no order."""
        body = drop_none(
            {
                "factor": factor,
                "universe": universe,
                "universe_id": universe_id,
                "start": iso(start),
                "end": iso(end),
                "interval": interval,
                "n_buckets": n_buckets,
                "every_bars": every_bars,
                "benchmark": benchmark,
                "cash": cash,
                "currency": currency,
                "min_names": min_names,
            }
        )
        return await t.post("/api/factors/rank-tests", body)

    @server.tool(annotations=JOB)
    async def run_factor_bench(
        start: IsoDate,
        end: IsoDate,
        factors: Annotated[
            str,
            Field(
                min_length=1,
                max_length=8000,
                description="comma-separated factor sets, ids, formulas and ranking systems, or "
                "all for the whole library",
            ),
        ] = "classic,fundamentals,published,setups",
        universe: Universe = None,
        universe_id: UniverseId = None,
        interval: BarInterval = "1d",
        horizon: Annotated[
            int, Field(ge=1, le=504, description="the bars ahead each factor is tested on")
        ] = 21,
        q: Annotated[
            float, Field(gt=0, lt=1, description="the share of false finds to accept")
        ] = 0.1,
        min_names: MinNames = 5,
        every_bars: Annotated[int, Field(ge=1, description="sample every N bars")] = 5,
        horizons: Annotated[
            list[int] | None,
            Field(
                max_length=10,
                description="every horizon to report, in bars; default [1, 5, 21, 63]",
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Queue a factor bench: many factors scored on one universe at once,
        each labelled alive, reversed, dead or n/a after a false discovery
        control, with its score by horizon and year, its yearly return before
        and after costs, and the factors that make the same bet. The window
        ends the day before the lockbox, and every factor counts as a trial.
        Returns the job; use wait_for_job for the result. Research only:
        places no order."""
        body = drop_none(
            {
                "factors": factors,
                "universe": universe,
                "universe_id": universe_id,
                "start": iso(start),
                "end": iso(end),
                "interval": interval,
                "horizon": horizon,
                "q": q,
                "min_names": min_names,
                "every_bars": every_bars,
                "horizons": horizons,
            }
        )
        return await t.post("/api/factors/bench", body)

    @server.tool(annotations=READ)
    async def list_ranking_systems(
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Your ranking systems, oldest first: weighted trees of factors."""
        return items(await t.get(_RANKINGS, params={"limit": limit, "offset": offset}))

    @server.tool(annotations=READ)
    async def get_ranking_system(
        ranking_id: Annotated[
            str, Field(description="a ranking system id from list_ranking_systems")
        ],
    ) -> dict[str, Any]:
        """One of your ranking systems with its tree."""
        return await t.get(f"{_RANKINGS}/{seg(ranking_id)}")

    @server.tool(annotations=WRITE)
    async def create_ranking_system(
        name: Annotated[
            str, Field(min_length=1, max_length=80, description="its name, unique among yours")
        ],
        spec: Annotated[
            RankingTree | None, Field(description="the tree; left out with copy_of: the same tree")
        ] = None,
        copy_of: Annotated[
            str | None,
            Field(description="one of your ranking system ids this is a copy of"),
        ] = None,
    ) -> dict[str, Any]:
        """Save a ranking system under a name, unique per person: up to 50
        factors, formulas or ranking models (rkm_...) with weights, groups
        and directions. Rank tests of a copy count with the original's."""
        body = drop_none({"name": name, "spec": spec, "copy_of": copy_of})
        return await t.post(_RANKINGS, body)

    @server.tool(annotations=EDIT)
    async def update_ranking_system(
        ranking_id: Annotated[
            str, Field(description="a ranking system id from list_ranking_systems")
        ],
        name: Annotated[
            str | None,
            Field(min_length=1, max_length=80, description="the new name; left out: unchanged"),
        ] = None,
        spec: Annotated[
            RankingTree | None,
            Field(
                description="the new tree, shaped as in create_ranking_system; left out: unchanged"
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Rename one of your ranking systems, replace its tree, or both. A
        changed tree becomes the next version. Strategies keep the version
        they were tested with."""
        body = drop_none({"name": name, "spec": spec})
        return await t.patch(f"{_RANKINGS}/{seg(ranking_id)}", body)

    @server.tool(annotations=READ)
    async def list_ranking_versions(
        ranking_id: Annotated[
            str, Field(description="a ranking system id from list_ranking_systems")
        ],
    ) -> dict[str, Any]:
        """Every version of one of your ranking systems with its tree, newest
        first, and the strategies that hold one."""
        return await t.get(f"{_RANKINGS}/{seg(ranking_id)}/versions")

    @server.tool(annotations=RANKING_DELETE)
    async def delete_ranking_system(
        ranking_id: Annotated[
            str, Field(description="a ranking system id from list_ranking_systems")
        ],
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Delete one of your ranking systems. Without confirm=true returns
        a preview."""
        rid = seg(ranking_id)
        if not confirm:
            current = await t.get(f"{_RANKINGS}/{rid}")
            return preview(
                action="delete_ranking_system",
                target=current,
                warnings=["the ranking system and its versions are removed for good"],
            )
        await t.delete(f"{_RANKINGS}/{rid}")
        return applied(deleted=ranking_id)

    @server.tool(annotations=READ)
    async def get_ranking_scores(
        ranking_id: Annotated[
            str, Field(description="a ranking system id from list_ranking_systems")
        ],
        as_of: IsoDate,
        universe: Universe = None,
        universe_id: UniverseId = None,
    ) -> dict[str, Any]:
        """Each universe name's score from 0 (worst) to 100 (best) with one
        of your ranking systems, known at the close of as_of, best first,
        with how many of its factors each name lacked. Research only, not a
        signal. A big universe runs as a job instead: the answer then holds
        ``job``, and wait_for_job returns the scores."""
        body = drop_none({"as_of": iso(as_of), "universe": universe, "universe_id": universe_id})
        path = f"{_RANKINGS}/{seg(ranking_id)}/scores"
        return await t.post_or_job(path, body, f"{path}/jobs")

    @server.tool(annotations=READ)
    async def explain_ranking_score(
        ranking_id: Annotated[
            str, Field(description="a ranking system id from list_ranking_systems")
        ],
        ticker: Ticker,
        as_of: IsoDate,
        universe: Universe = None,
        universe_id: UniverseId = None,
    ) -> dict[str, Any]:
        """Why one name has its score with one of your ranking systems: each
        factor's value, rank, weight, evidence grade and filing date, and the
        part of the score it adds (score_part, they add up to the score). A
        big universe runs as a job instead, as in get_ranking_scores."""
        body = drop_none(
            {
                "ticker": ticker,
                "as_of": iso(as_of),
                "universe": universe,
                "universe_id": universe_id,
            }
        )
        path = f"{_RANKINGS}/{seg(ranking_id)}/explain"
        return await t.post_or_job(path, body, f"{path}/jobs")

    @server.tool(annotations=READ)
    async def list_ranking_models(
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Your trained ranking models with their recipe and dated versions.
        Use a model's id as a factor in a ranking system."""
        return items(await t.get(_MODELS, params={"limit": limit, "offset": offset}))

    @server.tool(annotations=WRITE)
    async def create_ranking_model(
        name: Annotated[
            str, Field(min_length=1, max_length=80, description="its name, unique among yours")
        ],
        recipe: Annotated[
            dict[str, Any],
            Field(
                description="what it learns from: factors (sets, ids or formulas, comma-separated), "
                "universe or universe_id, first_cutoff, last_cutoff, every_months, train_years "
                "and horizon_bars (the bars ahead it learns to rank)"
            ),
        ],
    ) -> dict[str, Any]:
        """Save a ranking model's recipe. Nothing is trained yet: use
        train_ranking_model next."""
        return await t.post(_MODELS, {"name": name, "recipe": recipe})

    @server.tool(annotations=JOB)
    async def train_ranking_model(
        model_id: Annotated[str, Field(description="a ranking model id from list_ranking_models")],
        through: Annotated[
            IsoDate | None, Field(description="move the last cutoff to this day first")
        ] = None,
    ) -> dict[str, Any]:
        """Queue the training of the versions a ranking model still misses,
        one per cutoff. A past date is only ever scored by a version whose
        data ended a label length before it. Use wait_for_job."""
        body = drop_none({"through": None if through is None else iso(through)})
        return await t.post(f"{_MODELS}/{seg(model_id)}/train", body)

    @server.tool(annotations=RANKING_DELETE)
    async def delete_ranking_model(
        model_id: Annotated[str, Field(description="a ranking model id from list_ranking_models")],
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Delete one of your ranking models and its trained versions.
        Refused while a ranking system uses it. Without confirm=true returns
        a preview."""
        mid = seg(model_id)
        if not confirm:
            return preview(
                action="delete_ranking_model",
                target=await t.get(f"{_MODELS}/{mid}"),
                warnings=["the model and its trained versions are removed for good"],
            )
        await t.delete(f"{_MODELS}/{mid}")
        return applied(deleted=model_id)
