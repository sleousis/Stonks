"""A rule strategy as a TradingView script (docs/tradingview.md).

Reads the rules of a draft or of a registered strategy and hands them to
:mod:`stonks.strategies.rules.pine`. Nothing is stored, and nothing is sent
to TradingView: the person downloads or copies the text.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import date
from typing import Any

from pydantic import BaseModel, Field

from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError, SaidError
from stonks.app.ownership import check_owner
from stonks.app.strategy_names import strategy_names
from stonks.app.studio_flow import StudioFlow, Text
from stonks.auth.principal import Principal
from stonks.backtest.costs import CostModelSettings
from stonks.core.clock import SYSTEM_CLOCK, today
from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH
from stonks.strategies.rules import RuleSpec, RuleSpecError, validate_spec
from stonks.strategies.rules.pine import (
    PINE_VERSION,
    PineCosts,
    PineNote,
    PineSource,
    export_pine,
)

__all__ = ["ScriptNote", "StudioTradingView", "TradingViewScript"]


class ScriptNote(BaseModel):
    id: str = Field(description="A stable name for the note, such as `ranking`.")
    text: Text


class TradingViewScript(BaseModel):
    """The rules as a Pine Script file, or the reasons there is none."""

    name: str
    version: str = Field(
        description="Which rules these are, as the script's header says it: "
        "`draft, version 3`, or `strategy` and its id."
    )
    made_on: date
    pine_version: int
    filename: str
    script: str | None = Field(description="The whole file. Null when `refused` has a reason.")
    refused: list[ScriptNote] = Field(description="Why there is no script. Empty when there is.")
    missing: list[ScriptNote] = Field(
        description="What Stonks does that the script does not. Also in the file."
    )
    different: list[ScriptNote] = Field(
        description="What the script does in another way than Stonks. Also in the file."
    )


class StudioTradingView:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context
        self._flow = StudioFlow(context)

    def of_draft(self, draft_id: str, principal: Principal | None = None) -> TradingViewScript:
        """The script of one of the person's rule drafts as it is saved.
        Another person's is not found."""
        missing = f"no draft with id {draft_id!r}"
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT owner_id, kind, name, spec_json, revision FROM strategy_drafts"
                " WHERE id = ?",
                [draft_id],
            )
        if not rows:
            raise NotFoundError(missing)
        row = rows[0]
        check_owner(row["owner_id"], principal, missing)
        if row["kind"] != "rule":
            raise _written_in_python()
        spec = self._flow.rules(draft_id) or _parsed(json.loads(row["spec_json"] or "{}"))
        n = row["revision"]
        return self._script(spec, row["name"], f"draft, version {n}", f"v{n}")

    def of_strategy(self, strategy_id: str) -> TradingViewScript:
        """The script of a registered strategy: the rules it was registered
        with, which never change."""
        with self._ctx.state() as state:
            rows = state.sql(
                "SELECT class_path, params_json FROM strategies WHERE id = ?", [strategy_id]
            )
            names = strategy_names(state, [strategy_id]) if rows else {}
        if not rows:
            raise NotFoundError(f"no strategy with id {strategy_id!r}")
        spec = json.loads(rows[0]["params_json"] or "{}").get("spec")
        if rows[0]["class_path"] != RULE_STRATEGY_CLASS_PATH or spec is None:
            raise _written_in_python()
        name = names.get(strategy_id) or strategy_id
        return self._script(_parsed(spec), name, f"strategy {strategy_id}", strategy_id[-8:])

    def of_either(self, item_id: str, principal: Principal | None = None) -> TradingViewScript:
        """The shell's one argument: a draft's id or a strategy's id."""
        try:
            return self.of_draft(item_id, principal)
        except NotFoundError:
            pass
        try:
            return self.of_strategy(item_id)
        except NotFoundError:
            raise NotFoundError(f"no draft or strategy with id {item_id!r}") from None

    def _script(self, spec: RuleSpec, name: str, version: str, tag: str) -> TradingViewScript:
        made_on = today(SYSTEM_CLOCK)
        costs = _each_way(self._ctx.settings.backtest.costs, spec)
        result = export_pine(spec, PineSource(name, version, made_on, tag), costs)
        return TradingViewScript(
            name=name,
            version=version,
            made_on=made_on,
            pine_version=PINE_VERSION,
            filename=result.filename,
            script=result.script,
            refused=_notes(result.refused),
            missing=_notes(result.missing),
            different=_notes(result.different),
        )


def _notes(notes: Iterable[PineNote]) -> list[ScriptNote]:
    return [ScriptNote(id=n.id, text=Text(en=n.said.en, el=n.said.el)) for n in notes]


def _each_way(costs: CostModelSettings, spec: RuleSpec) -> PineCosts | None:
    """The spread and fee of the dearest asset class the rules may trade, as
    a fraction of a trade. ``None`` when tests here count no costs."""
    bps = max(costs.one_way_cost_bps(c) for c in spec.universe.asset_classes)
    return PineCosts(bps / 10_000) if bps > 0 else None


def _parsed(spec: Any) -> RuleSpec:
    try:
        return validate_spec(spec)
    except RuleSpecError as exc:
        raise SaidError(
            f"The rules are not finished: {exc.issues[0].message}",
            "Οι κανόνες δεν έχουν ολοκληρωθεί. Ανοίξτε τη στρατηγική και διορθώστε τα βήματά της.",
        ) from None


def _written_in_python() -> SaidError:
    return SaidError(
        "This strategy is written in Python. Only a strategy made of steps can become a "
        "TradingView script.",
        "Αυτή η στρατηγική είναι γραμμένη σε Python. Μόνο μια στρατηγική από βήματα μπορεί να "
        "γίνει κώδικας TradingView.",
    )
