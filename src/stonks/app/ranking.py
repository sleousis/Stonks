"""RankingService: a person's saved ranking systems and their scores
(REQ-LEAD-RANK-1).

A ranking system is a tree of factors or formulas with weights, groups and
directions (:mod:`stonks.factors.ranking`). It is saved per person, like a
saved screen, and gives each name of a universe one score from 0 to 100 on
a day. Scoring reads the lake only.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
from datetime import date, datetime, time
from typing import Any, Self

from pydantic import BaseModel, Field, model_validator

from stonks.accounts.audit import iso_now
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NeedsJobError, NotFoundError, ValidationError
from stonks.app.serialize import UtcDatetime
from stonks.app.universe_access import UniverseAccess
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.timebox import TimeLimitExceeded, time_limit
from stonks.factors.expression import ExpressionError
from stonks.factors.ranking import RankingFactor, RankingSpec
from stonks.store.state import SqliteState

__all__ = [
    "MAX_RANKING_SYSTEMS",
    "RankedName",
    "RankingScoresRequest",
    "RankingScoresView",
    "RankingService",
    "RankingSystemCreate",
    "RankingSystemUpdate",
    "RankingSystemView",
]

#: The most ranking systems one person keeps.
MAX_RANKING_SYSTEMS = 100
#: The most names scored in one request (the factor values cap).
MAX_NAMES = 5000


class RankingSystemCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    spec: RankingSpec


class RankingSystemUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    spec: RankingSpec | None = None


class RankingSystemView(BaseModel):
    id: str
    name: str
    spec: RankingSpec
    #: How many factors or formulas the tree holds.
    factor_count: int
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


def _view(row: sqlite3.Row) -> RankingSystemView:
    r = dict(row)
    spec = RankingSpec.model_validate_json(r["spec_json"])
    return RankingSystemView(
        id=r["id"],
        name=r["name"],
        spec=spec,
        factor_count=len(list(spec.leaves())),
        created_at=datetime.fromisoformat(r["created_at"]),
        updated_at=datetime.fromisoformat(r["updated_at"]),
    )


def _spec_json(spec: RankingSpec) -> str:
    return json.dumps(spec.model_dump(mode="json"), sort_keys=True)


def build_factor(spec: RankingSpec, *, id: str = "", name: str = "") -> RankingFactor:
    """The system as a factor; a leaf that is neither a library factor nor
    a valid formula is a :class:`ValidationError` that names it."""
    try:
        return RankingFactor(spec, id=id, name=name)
    except (ExpressionError, ValueError) as exc:
        raise ValidationError(f"a factor of this ranking system is not valid: {exc}") from None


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

    def create(self, principal: Principal, body: RankingSystemCreate) -> RankingSystemView:
        require(principal, Permission.LAB_RUN)
        build_factor(body.spec)
        now = iso_now()
        rid = f"rks_{secrets.token_hex(6)}"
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
            state.execute(
                "INSERT INTO ranking_systems"
                " (id, owner_id, name, spec_json, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                [rid, principal.user_id, body.name, _spec_json(body.spec), now, now],
            )
            return _view(self._owned(state, principal, rid))

    def update(
        self, principal: Principal, ranking_id: str, body: RankingSystemUpdate
    ) -> RankingSystemView:
        require(principal, Permission.LAB_RUN)
        if body.spec is not None:
            build_factor(body.spec)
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
            return _view(self._owned(state, principal, ranking_id))

    def delete(self, principal: Principal, ranking_id: str) -> None:
        require(principal, Permission.LAB_RUN)
        with self._ctx.state() as state, state.transaction():
            self._owned(state, principal, ranking_id)
            state.execute("DELETE FROM ranking_systems WHERE id = ?", [ranking_id])

    # ---- scores --------------------------------------------------------------------

    def scores(
        self, principal: Principal, ranking_id: str, request: RankingScoresRequest
    ) -> RankingScoresView:
        """Each universe name's score known at the close of ``as_of``, best
        first. Takes longer than a request may: a 409 ``needs_job``."""
        saved = self.get(principal, ranking_id)
        factor = build_factor(saved.spec, id=saved.id, name=saved.name)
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
                    got, missing = factor.scores_at(
                        lake, tickers, datetime.combine(request.as_of, time())
                    )
            except TimeLimitExceeded:
                raise NeedsJobError(
                    "These scores take longer than a request may. Pick a smaller universe"
                ) from None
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

    # ---- internals -----------------------------------------------------------------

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
        rows = state.sql(
            "SELECT * FROM ranking_systems WHERE id = ? AND owner_id = ?",
            [ranking_id, principal.user_id],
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
