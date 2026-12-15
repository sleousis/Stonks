"""Studio starter template: Donchian breakout."""

from __future__ import annotations

from stonks.strategies.rules.templates._base import RuleTemplate, cmp, ind

TEMPLATE = RuleTemplate(
    id="donchian_breakout",
    title="Donchian breakout",
    description="Buys when the price closes above its highest close of the last 20 days. "
    "Sells below the lowest of the last 10 days, or after a 10% fall.",
    spec={
        "version": 1,
        "name": "Donchian breakout",
        "interval": "1d",
        "universe": {"asset_classes": ["equity"]},
        "indicators": [
            {"id": "close", "kind": "close"},
            {"id": "high20", "kind": "donchian_high", "period": 20},
            {"id": "low10", "kind": "donchian_low", "period": 10},
            {"id": "roc20", "kind": "roc", "period": 20},
        ],
        "entry": cmp(ind("close"), "crosses_above", ind("high20")),
        "exit": cmp(ind("close"), "<", ind("low10")),
        "exit_when_entry_false": False,
        "rank": {"by": "roc20", "order": "desc"},
        "sizing": {"max_positions": 5, "allocation": 1.0},
        "risk": {"stop_loss_pct": 0.1, "take_profit_pct": None},
    },
    order=30,
)
