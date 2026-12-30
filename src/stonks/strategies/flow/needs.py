"""What a strategy made of blocks needs, worked out from its blocks
(REQ-FLOW-DOC-6).

Nobody types these: the preflight, the embargo and the snapshot of a test
read them, so a wrong one breaks a test without a word (P9, P37). The history
and the reference tickers are asked of the very strategy a test runs, and the
tables are the ones the blocks declare. A test runs every block on a lake
that writes down each read, and fails for one that was not declared.
"""

from __future__ import annotations

from dataclasses import dataclass

from stonks.strategies.flow.base import DataTable
from stonks.strategies.flow.checking import Check
from stonks.strategies.flow.registry import get_block


@dataclass(frozen=True)
class FlowNeeds:
    #: Tables read beside the bars of the names themselves.
    tables: tuple[DataTable, ...]
    #: Tickers read and never bought.
    tickers: tuple[str, ...]
    #: Bars before the first decision.
    history_bars: int
    #: Bars a label looks ahead. Rules learn from no label.
    label_horizon_bars: int
    #: Forecast models asked (REQ-FLOW-BLOCK-10).
    models: tuple[str, ...]
    asset_classes: tuple[str, ...]
    #: The stored universe it chooses from.
    universe_id: str | None


def needs_of(result: Check) -> FlowNeeds | None:
    """``None`` while the strategy cannot be tested."""
    if result.rules is None or result.document is None:
        return None
    from stonks.strategies.rule_based import RuleStrategy

    strategy = RuleStrategy({"spec": result.rules.model_dump(mode="json")})
    kinds = {
        (b.kind, b.v) for b in result.document.switched_on().blocks if b.id not in result.unused
    }
    # the fixed order of the declared tables, so the answer never moves
    order: tuple[DataTable, ...] = DataTable.__args__  # type: ignore[attr-defined]
    read = {t for k, v in kinds if (block := get_block(k, v)) is not None for t in block.reads}
    return FlowNeeds(
        tables=tuple(t for t in order if t in read),
        tickers=strategy.data_tickers(),
        history_bars=strategy.required_history_bars,
        label_horizon_bars=strategy.label_horizon_bars,
        models=strategy.forecast_models(strategy.params),
        asset_classes=tuple(result.rules.universe.asset_classes),
        universe_id=result.rules.universe.universe_id,
    )
