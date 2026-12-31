"""RankingModelService: a person's trained ranking models, each one a
factor for a ranking system (REQ-LEAD-RANK-18).

A model is a recipe: factors, a universe, a label length and a line of
cutoff days. :meth:`RankingModelService.train` fits the learning ranker
once per cutoff on the years before it and stores each fit as a version
with the last day it read. A version is never fitted again, so a score on
a past date stays what it was. A date uses the newest version whose data
ended a label length before it (:mod:`stonks.factors.ranking_model`), so
no model ever scores a day it learned from (P9, P12).

Training is a background job a person can cancel. It keeps the versions it
finished, and running it again trains only the missing ones. Looking at a
model's scores in a rank test is what counts as a trial (P2).
"""

from __future__ import annotations

import json
import secrets
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stonks.accounts.audit import iso_now
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.serialize import UtcDatetime
from stonks.app.universe_access import UniverseAccess
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.cancel import checkpoint
from stonks.core.interval import Interval
from stonks.core.progress import step
from stonks.factors.base import Factor
from stonks.factors.expression import ExpressionError
from stonks.factors.ranking_model import (
    MODEL_PREFIX,
    ModelVersionRef,
    Predictor,
    RankingModelFactor,
    usable_from,
)
from stonks.factors.registry import resolve_factor, resolve_factors
from stonks.lab.governance import add_months
from stonks.logging import get_logger
from stonks.registry.integrity import bundle_sha256
from stonks.store.state import SqliteState

__all__ = [
    "MAX_RANKING_MODELS",
    "MAX_VERSIONS",
    "RANKING_MODEL_JOB",
    "RankingModelCreate",
    "RankingModelRecipe",
    "RankingModelService",
    "RankingModelTrain",
    "RankingModelVersionView",
    "RankingModelView",
    "leaf_resolver",
]

RANKING_MODEL_JOB = "ranking_model_train"
#: The most ranking models one person keeps.
MAX_RANKING_MODELS = 20
#: The most versions of one model.
MAX_VERSIONS = 40
#: The most names a model trains on (owner LEAD8, daily bars).
MAX_NAMES = 5000
#: The most factors of one model.
MAX_FACTORS = 200

_FOLDER = "ranking_models"
_log = get_logger("stonks.app.ranking_models")


class RankingModelRecipe(BaseModel):
    """What a ranking model learns from, and when it is trained."""

    model_config = ConfigDict(extra="forbid")

    #: Factor sets, library ids or formulas, comma-separated.
    factors: str = Field(min_length=1, max_length=20_000)
    #: Tickers, or name a stored universe with ``universe_id``.
    universe: list[str] | None = Field(default=None, min_length=2, max_length=MAX_NAMES)
    universe_id: str | None = Field(default=None, min_length=1, max_length=128)
    #: The last day of data the first version may read.
    first_cutoff: date
    #: No version reads data after this day.
    last_cutoff: date
    #: Months between two cutoffs.
    every_months: int = Field(default=12, ge=1, le=60)
    #: Years of data before each cutoff a version trains on.
    train_years: float = Field(default=5.0, gt=0.0, le=30.0)
    #: Bars the label looks ahead: the period the model learns to rank.
    horizon_bars: int = Field(default=21, ge=1, le=126)
    #: Train on every n-th date, so labels overlap less.
    sample_step: int = Field(default=5, ge=1, le=63)
    max_iter: int = Field(default=200, ge=10, le=2000)
    max_leaf_nodes: int = Field(default=15, ge=4, le=63)
    min_samples_leaf: int = Field(default=50, ge=5, le=1000)
    learning_rate: float = Field(default=0.05, ge=0.01, le=0.3)
    seed: int = Field(default=0, ge=0, le=2**31 - 1)

    @field_validator("universe")
    @classmethod
    def _names(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _check(self) -> Self:
        if (self.universe is None) == (self.universe_id is None):
            raise ValueError("give exactly one of universe or universe_id")
        if self.first_cutoff > self.last_cutoff:
            raise ValueError("first_cutoff must not be after last_cutoff")
        if len(self.cutoffs()) > MAX_VERSIONS:
            raise ValueError(
                f"a ranking model has at most {MAX_VERSIONS} versions: leave more months between "
                "the cutoffs or start later"
            )
        return self

    @property
    def label_bars(self) -> int:
        """Sessions one label spans: the entry at the next open, then the horizon."""
        return self.horizon_bars + 1

    def cutoffs(self) -> list[date]:
        """Every cutoff day, oldest first."""
        out: list[date] = []
        while (day := add_months(self.first_cutoff, len(out) * self.every_months)) <= (
            self.last_cutoff
        ):
            out.append(day)
            if len(out) > MAX_VERSIONS:
                break
        return out

    def ranker_params(self) -> dict[str, Any]:
        """The learning ranker's params for one fit. No diagnostic folds:
        nothing is picked from them here."""
        keep = ("factors", "horizon_bars", "sample_step", "max_iter", "max_leaf_nodes",
                "min_samples_leaf", "learning_rate", "seed")  # fmt: skip
        return {k: getattr(self, k) for k in keep} | {"cv_folds": 0}


class RankingModelCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    recipe: RankingModelRecipe


class RankingModelTrain(BaseModel):
    #: Move the last cutoff to this day and train the versions up to it.
    #: Left out: train what the recipe still misses.
    through: date | None = None


class RankingModelVersionView(BaseModel):
    #: The last day any training row or label read.
    data_end: date
    train_start: date
    #: The first day this version may score: a label length after its data.
    usable_from: date
    status: Literal["ready", "failed"]
    rows: int | None = None
    names: int | None = None
    #: Why the fit failed, in plain words.
    error: str | None = None


class RankingModelView(BaseModel):
    #: Use it as a ``factor`` in a ranking system's tree.
    id: str
    name: str
    recipe: RankingModelRecipe
    #: Oldest first.
    versions: list[RankingModelVersionView]
    #: Cutoffs with no ready version yet.
    untrained: int
    created_at: UtcDatetime
    updated_at: UtcDatetime


@dataclass(frozen=True)
class _Window:
    """The part of a lab dataset the learning ranker's fit reads."""

    lake: Any
    universe: list[str]
    train_window: tuple[date, date]
    interval: Interval = Interval.DAY_1


def _factors(text: str) -> list[Factor]:
    try:
        found = resolve_factors(text)
    except (ExpressionError, ValueError) as exc:
        raise ValidationError(f"a factor of this model is not valid: {exc}") from None
    if len(found) > MAX_FACTORS:
        raise ValidationError(f"{len(found)} factors is more than the {MAX_FACTORS} a model takes")
    if not set.intersection(*(set(f.asset_classes) for f in found)):
        raise ValidationError("these factors have no asset class in common")
    return found


def leaf_resolver(context: AppContext, owner_id: str | None) -> Callable[[str], Factor]:
    """Turns a leaf's text into a factor: a library id, a formula or the id
    of one of ``owner_id``'s ranking models (``None``: anyone's)."""

    def resolve(text: str) -> Factor:
        name = text.strip()
        if not name.startswith(MODEL_PREFIX):
            return resolve_factor(name)
        with context.state() as state:
            rows = state.sql("SELECT * FROM ranking_models WHERE id = ?", [name])
            if not rows or (owner_id is not None and rows[0]["owner_id"] != owner_id):
                raise ValueError(f"no ranking model with id {name!r}")
            versions = _ready(state, context.settings.registry.artifacts_dir, name)
        recipe = RankingModelRecipe.model_validate_json(rows[0]["recipe_json"])
        return RankingModelFactor(name, _factors(recipe.factors), versions, name=rows[0]["name"])

    return resolve


def _ready(state: SqliteState, artifacts: Path, model_id: str) -> list[ModelVersionRef]:
    rows = state.sql(
        "SELECT * FROM ranking_model_versions WHERE model_id = ? AND status = 'ready'"
        " ORDER BY data_end",
        [model_id],
    )
    return [
        ModelVersionRef(
            data_end=date.fromisoformat(r["data_end"]),
            label_bars=int(r["label_bars"]),
            digest=str(r["artifact_sha256"]),
            load=_loader(artifacts, model_id, r["data_end"], r["artifact_sha256"]),
        )
        for r in rows
    ]


def _version_folder(data_end: str, digest: str) -> str:
    """The folder of one trained version. It carries the files' digest, so
    two trainings of the same cutoff never write over each other."""
    return f"{data_end}-{digest[:16]}"


def _loader(artifacts: Path, model_id: str, data_end: str, digest: str) -> Callable[[], Predictor]:
    def load() -> Predictor:
        from stonks.strategies.examples.learning_ranker import LearningRanker

        # the folder follows from the ids, never from a stored path
        folder = Path(artifacts) / _FOLDER / model_id / _version_folder(data_end, digest)
        if bundle_sha256(folder) != digest:
            raise ValidationError(
                f"the model file of {data_end} is missing or changed since it was trained: "
                "delete this ranking model and train it again"
            )
        return LearningRanker.load(folder).predictor

    return load


class RankingModelService:
    def __init__(self, context: AppContext, runner: JobRunner | None = None) -> None:
        self._ctx = context
        self._runner = runner
        if runner is not None:
            runner.register(
                RANKING_MODEL_JOB,
                self._handle_train,
                cancellable=True,
                operation=False,
                restart="rerun",
                fair_share=True,
            )

    # ---- keeping models ------------------------------------------------------------

    def models(self, principal: Principal) -> list[RankingModelView]:
        """Your ranking models, oldest first."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT * FROM ranking_models WHERE owner_id = ? ORDER BY created_at, id",
                [principal.user_id],
            )
            return [self._view(state, r) for r in rows]

    def get(self, principal: Principal, model_id: str) -> RankingModelView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            return self._view(state, self._owned(state, principal.user_id, model_id))

    def create(self, principal: Principal, body: RankingModelCreate) -> RankingModelView:
        """Save a recipe. Nothing is trained yet."""
        require(principal, Permission.LAB_RUN)
        _factors(body.recipe.factors)
        self._check_day(body.recipe.last_cutoff)
        if body.recipe.universe_id is not None:
            UniverseAccess(self._ctx).check_usable(principal.user_id, body.recipe.universe_id)
        now, mid = iso_now(), f"{MODEL_PREFIX}{secrets.token_hex(6)}"
        with self._ctx.state() as state, state.transaction():
            names = [
                str(r["name"])
                for r in state.sql(
                    "SELECT name FROM ranking_models WHERE owner_id = ?", [principal.user_id]
                )
            ]
            if len(names) >= MAX_RANKING_MODELS:
                raise ConflictError(
                    f"you can keep at most {MAX_RANKING_MODELS} ranking models. Delete one first"
                )
            if body.name in names:
                raise ConflictError(f"you already have a ranking model named {body.name!r}")
            state.execute(
                "INSERT INTO ranking_models (id, owner_id, name, recipe_json, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                [mid, principal.user_id, body.name, body.recipe.model_dump_json(), now, now],
            )
            return self._view(state, self._owned(state, principal.user_id, mid))

    def delete(self, principal: Principal, model_id: str) -> None:
        """Delete a model and its files. Refused while a ranking system uses it."""
        require(principal, Permission.LAB_RUN)
        with self._ctx.state() as state, state.transaction():
            self._owned(state, principal.user_id, model_id)
            users = [
                str(r["name"])
                for r in state.sql(
                    "SELECT name, spec_json FROM ranking_systems WHERE owner_id = ?",
                    [principal.user_id],
                )
                if model_id in r["spec_json"]
            ]
            if users:
                raise ConflictError(
                    f"the ranking system {users[0]!r} uses this model. Take it out there first"
                )
            state.execute("DELETE FROM ranking_model_versions WHERE model_id = ?", [model_id])
            state.execute("DELETE FROM ranking_models WHERE id = ?", [model_id])
        shutil.rmtree(self._folder(model_id), ignore_errors=True)

    # ---- training ------------------------------------------------------------------

    def submit_train(self, principal: Principal, model_id: str, body: RankingModelTrain) -> Job:
        """Queue the training of the versions the model still misses."""
        if self._runner is None:  # pragma: no cover - wiring error
            raise RuntimeError("RankingModelService has no job runner")
        self._extend(principal, model_id, body.through)
        return self._runner.submit(
            RANKING_MODEL_JOB,
            {"model_id": model_id, "owner_id": principal.user_id},
            owner_id=principal.user_id,
        )

    def train(
        self, principal: Principal, model_id: str, body: RankingModelTrain
    ) -> RankingModelView:
        """Train the missing versions now (the shell)."""
        self._extend(principal, model_id, body.through)
        return self._train(principal.user_id, model_id)

    def _handle_train(self, params: dict[str, Any], ctx: JobContext) -> RankingModelView:
        return self._train(str(params["owner_id"]), str(params["model_id"]), ctx)

    def _train(
        self, owner_id: str, model_id: str, job: JobContext | None = None
    ) -> RankingModelView:
        with self._ctx.state() as state:
            view = self._view(state, self._owned(state, owner_id, model_id))
        recipe = view.recipe
        done = {v.data_end for v in view.versions if v.status == "ready"}
        todo = [day for day in recipe.cutoffs() if day not in done]
        if recipe.universe_id is not None:
            UniverseAccess(self._ctx).check_usable(owner_id, recipe.universe_id)
        for number, cutoff in enumerate(todo, start=1):
            checkpoint()
            with step(
                f"fit-{cutoff}",
                "Training the model",
                weight=1,
                detail=f"{number} of {len(todo)}, data up to {cutoff}",
            ):
                self._fit(model_id, recipe, cutoff, job)
        with self._ctx.state() as state:
            return self._view(state, self._owned(state, owner_id, model_id))

    def _fit(
        self, model_id: str, recipe: RankingModelRecipe, cutoff: date, job: JobContext | None
    ) -> None:
        """One version: the fit on the years up to ``cutoff``, its files,
        then its row. A fit with too little data is stored as failed."""
        from stonks.strategies.examples.learning_ranker import LearningRanker

        start = cutoff - timedelta(days=int(recipe.train_years * 365.25))
        ranker = LearningRanker(recipe.ranker_params())
        with self._ctx.lake() as lake, _interruptible(job, lake):
            names = self._names(lake, recipe, start, cutoff)
            try:
                if len(names) < 2:
                    raise ValueError("fewer than 2 names have members in the training window")
                ranker.fit(_Window(lake, names, (start, cutoff)))
            except ValueError as exc:
                checkpoint()  # a cancel can surface as a failed read
                _log.warning("ranking_model.fit_failed", model_id=model_id, error=str(exc))
                self._store(model_id, recipe, start, cutoff, error=str(exc))
                return
        scratch = self._folder(model_id) / f".{cutoff.isoformat()}-{secrets.token_hex(4)}"
        state = ranker.fitted_state()
        fit = {"rows": state["n_rows"], "names": state["n_tickers"], "dates": state["n_dates"]}
        try:
            ranker.save(scratch)
            digest = bundle_sha256(scratch)
            assert digest is not None  # just saved
            target = scratch.with_name(_version_folder(cutoff.isoformat(), digest))
            if not target.exists() or bundle_sha256(target) != digest:
                shutil.rmtree(target, ignore_errors=True)
                scratch.replace(target)
            if self._store(model_id, recipe, start, cutoff, digest=digest, fit=fit) != digest:
                shutil.rmtree(target, ignore_errors=True)  # another training was first
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def _store(
        self,
        model_id: str,
        recipe: RankingModelRecipe,
        start: date,
        cutoff: date,
        *,
        digest: str | None = None,
        fit: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> str | None:
        """Keep the row of one version and return the digest it holds. A
        version another training finished first stays as it is."""
        day = cutoff.isoformat()
        held = digest
        with self._ctx.state() as state, state.transaction():
            kept = bool(state.sql("SELECT 1 FROM ranking_models WHERE id = ?", [model_id]))
            if kept:
                state.execute(
                    "INSERT INTO ranking_model_versions (model_id, data_end, train_start, label_bars,"
                    " status, artifact_path, artifact_sha256, fit_json, error, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                    " ON CONFLICT (model_id, data_end) DO UPDATE SET status = excluded.status,"
                    " artifact_path = excluded.artifact_path,"
                    " artifact_sha256 = excluded.artifact_sha256, fit_json = excluded.fit_json,"
                    " error = excluded.error, created_at = excluded.created_at"
                    " WHERE ranking_model_versions.status = 'failed'",
                    [
                        model_id,
                        day,
                        start.isoformat(),
                        recipe.label_bars,
                        "failed" if error else "ready",
                        None
                        if digest is None
                        else f"{_FOLDER}/{model_id}/{_version_folder(day, digest)}",
                        digest,
                        json.dumps(fit or {}),
                        error,
                        iso_now(),
                    ],
                )
                held = state.sql(
                    "SELECT artifact_sha256 FROM ranking_model_versions"
                    " WHERE model_id = ? AND data_end = ?",
                    [model_id, day],
                )[0][0]
        if not kept:
            shutil.rmtree(self._folder(model_id), ignore_errors=True)
            raise NotFoundError("this ranking model was deleted while it was training")
        return held

    # ---- internals -----------------------------------------------------------------

    def _extend(self, principal: Principal, model_id: str, through: date | None) -> None:
        """Check the person and move the last cutoff to ``through``."""
        require(principal, Permission.LAB_RUN)
        with self._ctx.state() as state, state.transaction():
            row = self._owned(state, principal.user_id, model_id)
            if through is None:
                return
            self._check_day(through)
            recipe = RankingModelRecipe.model_validate_json(row["recipe_json"])
            if through < recipe.last_cutoff:
                raise ValidationError(f"the last cutoff is already {recipe.last_cutoff}")
            try:
                recipe = RankingModelRecipe.model_validate(
                    recipe.model_dump() | {"last_cutoff": through}
                )
            except ValueError as exc:
                raise ValidationError(str(exc)) from None
            state.execute(
                "UPDATE ranking_models SET recipe_json = ?, updated_at = ? WHERE id = ?",
                [recipe.model_dump_json(), iso_now(), model_id],
            )

    @staticmethod
    def _check_day(day: date) -> None:
        if day >= datetime.fromisoformat(iso_now()).date():
            raise ValidationError(f"the cutoff {day} must be before today: its bars are not final")

    @staticmethod
    def _names(lake: Any, recipe: RankingModelRecipe, start: date, cutoff: date) -> list[str]:
        if recipe.universe is not None:
            return list(recipe.universe)
        assert recipe.universe_id is not None
        names = [str(t) for t in lake.members_between(recipe.universe_id, start, cutoff)]
        if len(names) > MAX_NAMES:
            raise ValidationError(
                f"{len(names):,} names up to {cutoff}, more than the {MAX_NAMES:,} a ranking "
                "model takes. Pick a smaller universe"
            )
        return names

    def _folder(self, model_id: str) -> Path:
        return Path(self._ctx.settings.registry.artifacts_dir) / _FOLDER / model_id

    @staticmethod
    def _owned(state: SqliteState, owner_id: str, model_id: str) -> sqlite3.Row:
        rows = state.sql(
            "SELECT * FROM ranking_models WHERE id = ? AND owner_id = ?", [model_id, owner_id]
        )
        if not rows:
            raise NotFoundError(f"no ranking model with id {model_id!r}")
        return rows[0]

    @staticmethod
    def _view(state: SqliteState, row: sqlite3.Row) -> RankingModelView:
        recipe = RankingModelRecipe.model_validate_json(row["recipe_json"])
        versions = [
            _version_view(r)
            for r in state.sql(
                "SELECT * FROM ranking_model_versions WHERE model_id = ? ORDER BY data_end",
                [row["id"]],
            )
        ]
        ready = {v.data_end for v in versions if v.status == "ready"}
        return RankingModelView(
            id=row["id"],
            name=row["name"],
            recipe=recipe,
            versions=versions,
            untrained=sum(day not in ready for day in recipe.cutoffs()),
            created_at=datetime.fromisoformat(row["created_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
        )


def _version_view(row: sqlite3.Row) -> RankingModelVersionView:
    fit = json.loads(row["fit_json"] or "{}")
    end = date.fromisoformat(row["data_end"])
    return RankingModelVersionView(
        data_end=end,
        train_start=date.fromisoformat(row["train_start"]),
        usable_from=usable_from(end, int(row["label_bars"])),
        status=row["status"],
        rows=fit.get("rows"),
        names=fit.get("names"),
        error=row["error"],
    )


@contextmanager
def _interruptible(job: JobContext | None, lake: Any) -> Iterator[None]:
    """A cancel of ``job`` stops the query that is running on ``lake``."""
    if job is None:
        yield
        return
    with job.interrupting(lake.interrupt):
        yield
