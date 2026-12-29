"""RankingService: a person's saved ranking systems and their scores
(REQ-LEAD-RANK-1).

A ranking system is a tree of factors or formulas with weights, groups and
directions (:mod:`stonks.factors.ranking`). It is saved per person, like a
saved screen, and gives each name of a universe one score from 0 to 100 on
a day. :meth:`RankingService.explain` opens one name and shows the parts of
its score (REQ-LEAD-RANK-5). Scoring reads the lake only.

**Copies** (REQ-LEAD-RANK-8). A system keeps the id of the system it was
first made from (``origin_id``). A copy made with ``copy_of``, or a tree the
person saved before under any name, deleted ones included, joins that
system, so its rank tests count together with the ones already run.

A leaf may name one of the person's trained ranking models (``rkm_...``,
:mod:`stonks.app.ranking_models`, REQ-LEAD-RANK-18).
"""

from __future__ import annotations

import json
import secrets
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import date, datetime, time
from typing import Any, Self

from pydantic import BaseModel, Field, model_validator

from stonks.accounts.audit import iso_now
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NeedsJobError, NotFoundError, ValidationError
from stonks.app.ranking_models import leaf_resolver
from stonks.app.serialize import UtcDatetime
from stonks.app.universe_access import UniverseAccess
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.timebox import TimeLimitExceeded, time_limit
from stonks.factors.expression import ExpressionError
from stonks.factors.ranking import RankingFactor, RankingSpec
from stonks.factors.ranking_parts import explain_name
from stonks.store.state import SqliteState

__all__ = [
    "MAX_RANKING_SYSTEMS",
    "RANKING_PREFIX",
    "RankPartView",
    "RankedName",
    "RankedSystem",
    "RankingExplainRequest",
    "RankingExplainView",
    "RankingScoresRequest",
    "RankingScoresView",
    "RankingService",
    "RankingSystemCreate",
    "RankingSystemUpdate",
    "RankingSystemView",
]

#: The start of a saved ranking system's id.
RANKING_PREFIX = "rks_"
#: The most ranking systems one person keeps.
MAX_RANKING_SYSTEMS = 100
#: The most names scored in one request (the factor values cap).
MAX_NAMES = 5000


class RankingSystemCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    #: The tree. Left out with ``copy_of``: the copied system's tree.
    spec: RankingSpec | None = None
    #: One of your systems this one is a copy of. Their rank tests count
    #: together (REQ-LEAD-RANK-8).
    copy_of: str | None = Field(default=None, min_length=1, max_length=64)

    @model_validator(mode="after")
    def _has_a_tree(self) -> Self:
        if self.spec is None and self.copy_of is None:
            raise ValueError("give a tree in spec, or a system to copy in copy_of")
        return self


class RankingSystemUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    spec: RankingSpec | None = None


class RankingSystemView(BaseModel):
    id: str
    name: str
    spec: RankingSpec
    #: How many factors or formulas the tree holds.
    factor_count: int
    #: The system this one was first made from, its own id when it is no
    #: copy. Systems with the same origin share one trial count.
    origin_id: str
    created_at: UtcDatetime
    updated_at: UtcDatetime


class RankingScoresRequest(BaseModel):
    #: Tickers; or name a stored universe with ``universe_id``.
    universe: list[str] | None = Field(default=None, min_length=1, max_length=MAX_NAMES)
    universe_id: str | None = Field(default=None, min_length=1, max_length=128)
    as_of: date

    @model_validator(mode="after")
    def _one_universe(self) -> Self:
        if (self.universe is None) == (self.universe_id is None):
            raise ValueError("give exactly one of universe or universe_id")
        return self


class RankedName(BaseModel):
    ticker: str
    #: 0 for the worst name of the day, 100 for the best.
    score: float
    #: 1 is the best.
    rank: int
    #: How many of the system's factors had no value for this name.
    missing_factors: int


class RankingScoresView(BaseModel):
    ranking_id: str
    as_of: str
    factor_count: int
    #: Best first.
    names: list[RankedName]
    #: Universe names with no value for any factor on the day.
    unscored: list[str]


class RankingExplainRequest(RankingScoresRequest):
    ticker: str = Field(min_length=1, max_length=64)


class RankPartView(BaseModel):
    """One factor's part of a name's score."""

    factor: str
    #: The names of its groups, outermost first.
    groups: list[str]
    #: Which end ranks best: ``higher`` or ``lower``.
    direction: str
    weight: float
    #: Its share of the whole system, 0 to 1.
    share: float
    #: ``None``: no value that day, so it took the system's missing rank.
    value: float | None = None
    #: 1 is the best of ``ranked`` names with a value.
    place: int | None = None
    ranked: int
    #: 0 (worst) to 100 (best).
    rank: float
    #: ``share`` times ``rank``. They add up to ``average``.
    points: float
    #: What it adds to the score. They add up to ``score``.
    score_part: float
    #: The statements it reads, empty for a factor on prices.
    statements: list[str] = Field(default_factory=list)
    filing_date: date | None = None
    #: The weakest evidence grade behind the value: ``as_filed``,
    #: ``seen_live``, ``loaded_later`` or ``date_assumed``.
    grade: str | None = None
    #: Its group had under 10 names, so the whole universe was used.
    whole_universe: bool = False


class RankingExplainView(BaseModel):
    ranking_id: str
    as_of: str
    ticker: str
    #: ``None``: the name had no value for any factor.
    score: float | None = None
    rank: int | None = None
    #: How many names have a score.
    ranked: int
    #: The weighted average rank before the names are ranked again.
    average: float | None = None
    missing_factors: int
    parts: list[RankPartView]


@dataclass(frozen=True)
class RankedSystem:
    """A saved system as a rank test ran it."""

    id: str
    origin_id: str
    name: str
    spec: RankingSpec

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "origin_id": self.origin_id,
            "name": self.name,
            "spec": self.spec.model_dump(mode="json"),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> RankedSystem:
        spec = RankingSpec.model_validate(raw["spec"])
        return cls(id=raw["id"], origin_id=raw["origin_id"], name=raw["name"], spec=spec)


def _view(row: sqlite3.Row) -> RankingSystemView:
    r = dict(row)
    spec = RankingSpec.model_validate_json(r["spec_json"])
    return RankingSystemView(
        id=r["id"],
        name=r["name"],
        spec=spec,
        factor_count=len(list(spec.leaves())),
        origin_id=r.get("origin_id") or r["id"],
        created_at=datetime.fromisoformat(r["created_at"]),
        updated_at=datetime.fromisoformat(r["updated_at"]),
    )


def _spec_json(spec: RankingSpec) -> str:
    return json.dumps(spec.model_dump(mode="json"), sort_keys=True)


def build_factor(
    context: AppContext,
    owner_id: str | None,
    spec: RankingSpec,
    *,
    id: str = "",
    name: str = "",
) -> RankingFactor:
    """The system as a factor; a leaf that is neither a library factor, a
    valid formula nor one of ``owner_id``'s ranking models is a
    :class:`ValidationError` that names it. ``owner_id=None`` (the shell
    running a stored test again) reads any person's model."""
    try:
        return RankingFactor(spec, id=id, name=name, resolve=leaf_resolver(context, owner_id))
    except (ExpressionError, ValueError) as exc:
        raise ValidationError(f"a factor of this ranking system is not valid: {exc}") from None


def _remember(state: SqliteState, owner_id: str, spec: RankingSpec, origin_id: str) -> None:
    """Keep which system a tree belongs to. The first one stays."""
    state.execute(
        "INSERT INTO ranking_lineage (owner_id, fingerprint, origin_id) VALUES (?, ?, ?)"
        " ON CONFLICT (owner_id, fingerprint) DO NOTHING",
        [owner_id, spec.same_test(), origin_id],
    )


def _known_origin(state: SqliteState, owner_id: str, spec: RankingSpec) -> str | None:
    """The system the person first saved this tree under, if any."""
    same = spec.same_test()
    rows = state.sql(
        "SELECT origin_id FROM ranking_lineage WHERE owner_id = ? AND fingerprint = ?",
        [owner_id, same],
    )
    if rows:
        return str(rows[0]["origin_id"])
    # systems saved before their trees were remembered
    for row in state.sql(
        "SELECT * FROM ranking_systems WHERE owner_id = ? ORDER BY created_at, id", [owner_id]
    ):
        saved = _view(row)
        if saved.spec.same_test() == same:
            return saved.origin_id
    return None


class RankingService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    # ---- saved systems -------------------------------------------------------------

    def list(self, principal: Principal) -> list[RankingSystemView]:
        """Your ranking systems, oldest first."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT * FROM ranking_systems WHERE owner_id = ? ORDER BY created_at, id",
                [principal.user_id],
            )
        return [_view(r) for r in rows]

    def get(self, principal: Principal, ranking_id: str) -> RankingSystemView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            return _view(self._owned(state, principal, ranking_id))

    def system(self, owner_id: str, ranking_id: str) -> RankedSystem:
        """``owner_id``'s system for a rank test; another person's is a 404."""
        with self._ctx.state() as state:
            view = _view(self._row(state, owner_id, ranking_id))
        return RankedSystem(id=view.id, origin_id=view.origin_id, name=view.name, spec=view.spec)

    def create(self, principal: Principal, body: RankingSystemCreate) -> RankingSystemView:
        require(principal, Permission.LAB_RUN)
        source = None if body.copy_of is None else self.get(principal, body.copy_of)
        spec = body.spec if body.spec is not None else source.spec if source else None
        assert spec is not None  # the request model asks for one of the two
        build_factor(self._ctx, principal.user_id, spec)
        now = iso_now()
        rid = f"{RANKING_PREFIX}{secrets.token_hex(6)}"
        with self._ctx.state() as state, state.transaction():
            count = int(
                state.sql(
                    "SELECT COUNT(*) FROM ranking_systems WHERE owner_id = ?", [principal.user_id]
                )[0][0]
            )
            if count >= MAX_RANKING_SYSTEMS:
                raise ConflictError(
                    f"you can keep at most {MAX_RANKING_SYSTEMS} ranking systems. Delete one first"
                )
            self._check_name(state, principal, body.name, None)
            origin = source.origin_id if source else _known_origin(state, principal.user_id, spec)
            state.execute(
                "INSERT INTO ranking_systems"
                " (id, owner_id, name, spec_json, origin_id, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                [rid, principal.user_id, body.name, _spec_json(spec), origin or rid, now, now],
            )
            _remember(state, principal.user_id, spec, origin or rid)
            return _view(self._owned(state, principal, rid))

    def update(
        self, principal: Principal, ranking_id: str, body: RankingSystemUpdate
    ) -> RankingSystemView:
        require(principal, Permission.LAB_RUN)
        if body.spec is not None:
            build_factor(self._ctx, principal.user_id, body.spec)
        with self._ctx.state() as state, state.transaction():
            row = dict(self._owned(state, principal, ranking_id))
            name = body.name if body.name is not None else row["name"]
            spec_json = _spec_json(body.spec) if body.spec is not None else row["spec_json"]
            if name != row["name"]:
                self._check_name(state, principal, name, ranking_id)
            state.execute(
                "UPDATE ranking_systems SET name = ?, spec_json = ?, updated_at = ? WHERE id = ?",
                [name, spec_json, iso_now(), ranking_id],
            )
            if body.spec is not None:
                origin = row.get("origin_id") or ranking_id
                old = RankingSpec.model_validate_json(row["spec_json"])
                _remember(state, principal.user_id, old, origin)
                _remember(state, principal.user_id, body.spec, origin)
            return _view(self._owned(state, principal, ranking_id))

    def delete(self, principal: Principal, ranking_id: str) -> None:
        require(principal, Permission.LAB_RUN)
        with self._ctx.state() as state, state.transaction():
            row = dict(self._owned(state, principal, ranking_id))
            # the tree stays known, so saving it again does not start a new count
            spec = RankingSpec.model_validate_json(row["spec_json"])
            _remember(state, principal.user_id, spec, row.get("origin_id") or ranking_id)
            state.execute("DELETE FROM ranking_systems WHERE id = ?", [ranking_id])

    # ---- scores --------------------------------------------------------------------

    def scores(
        self, principal: Principal, ranking_id: str, request: RankingScoresRequest
    ) -> RankingScoresView:
        """Each universe name's score known at the close of ``as_of``, best
        first. Takes longer than a request may: a 409 ``needs_job``."""
        saved = self.get(principal, ranking_id)
        factor = build_factor(
            self._ctx, principal.user_id, saved.spec, id=saved.id, name=saved.name
        )

        def score(lake: Any, tickers: Sequence[str]) -> Any:
            return factor.scores_at(lake, tickers, datetime.combine(request.as_of, time()))

        tickers, (got, missing) = self._within_limits(principal, request, score)
        ordered = sorted(got, key=lambda t: (-got[t], t))
        return RankingScoresView(
            ranking_id=saved.id,
            as_of=request.as_of.isoformat(),
            factor_count=saved.factor_count,
            names=[
                RankedName(ticker=t, score=got[t], rank=i + 1, missing_factors=missing[t])
                for i, t in enumerate(ordered)
            ],
            unscored=[t for t in tickers if t not in got],
        )

    def explain(
        self, principal: Principal, ranking_id: str, request: RankingExplainRequest
    ) -> RankingExplainView:
        """The parts of one name's score at the close of ``as_of``: each
        factor's value, rank, weight, evidence grade and filing date. The
        parts add up to the score (:mod:`stonks.factors.ranking_parts`)."""
        saved = self.get(principal, ranking_id)
        factor = build_factor(
            self._ctx, principal.user_id, saved.spec, id=saved.id, name=saved.name
        )
        ticker = request.ticker.strip()

        def open_name(lake: Any, tickers: Sequence[str]) -> Any:
            if ticker not in tickers:
                raise NotFoundError(f"{ticker} is not in this universe on {request.as_of}")
            return explain_name(factor, lake, tickers, ticker, request.as_of)

        _, found = self._within_limits(principal, request, open_name)
        return RankingExplainView.model_validate(
            asdict(found) | {"ranking_id": saved.id, "as_of": request.as_of.isoformat()}
        )

    # ---- internals -----------------------------------------------------------------

    def _within_limits(
        self,
        principal: Principal,
        request: RankingScoresRequest,
        work: Callable[[Any, Sequence[str]], Any],
    ) -> tuple[Sequence[str], Any]:
        """The universe's names and what ``work`` makes of them, inside the
        caps of one request."""
        if request.universe_id is not None:
            UniverseAccess(self._ctx).check_usable(principal.user_id, request.universe_id)
        limits = self._ctx.settings.factors
        with self._ctx.lake() as lake:
            try:
                with time_limit(limits.request_seconds, lake.interrupt):
                    tickers = self._tickers_at(lake, request)
                    if len(tickers) > MAX_NAMES:
                        raise ValidationError(
                            f"{len(tickers):,} names on this date, more than the cap of "
                            f"{MAX_NAMES:,}. Pick a smaller universe"
                        )
                    return tickers, work(lake, tickers)
            except TimeLimitExceeded:
                raise NeedsJobError(
                    "These scores take longer than a request may. Pick a smaller universe"
                ) from None

    @staticmethod
    def _tickers_at(lake: Any, request: RankingScoresRequest) -> list[str]:
        if request.universe is not None:
            return list(dict.fromkeys(request.universe))
        assert request.universe_id is not None
        if request.universe_id not in lake.universe_ids():
            raise NotFoundError(f"no universe {request.universe_id!r}")
        return list(lake.members_as_of(request.universe_id, request.as_of))

    @staticmethod
    def _owned(state: SqliteState, principal: Principal, ranking_id: str) -> sqlite3.Row:
        return RankingService._row(state, principal.user_id, ranking_id)

    @staticmethod
    def _row(state: SqliteState, owner_id: str, ranking_id: str) -> sqlite3.Row:
        rows = state.sql(
            "SELECT * FROM ranking_systems WHERE id = ? AND owner_id = ?",
            [ranking_id, owner_id],
        )
        if not rows:
            raise NotFoundError(f"no ranking system with id {ranking_id!r}")
        return rows[0]

    @staticmethod
    def _check_name(
        state: SqliteState, principal: Principal, name: str, except_id: str | None
    ) -> None:
        rows = state.sql(
            "SELECT id FROM ranking_systems WHERE owner_id = ? AND name = ? AND id != ?",
            [principal.user_id, name, except_id or ""],
        )
        if rows:
            raise ConflictError(f"you already have a ranking system named {name!r}")
