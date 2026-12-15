"""Studio starter template: RSI mean reversion."""

from __future__ import annotations

from stonks.strategies.rules.templates._base import RuleTemplate, cmp, const, ind

TEMPLATE = RuleTemplate(
    id="rsi_mean_reversion",
    title="RSI mean reversion",
    description="Buys a stock that fell hard (RSI under 30) while still above its 50 day "
    "average. Sells when it recovers.",
    spec={
        "version": 1,
        "name": "RSI mean reversion",
        "interval": "1d",
        "universe": {"asset_classes": ["equity"]},
        "indicators": [
            {"id": "rsi14", "kind": "rsi", "period": 14},
            {"id": "sma50", "kind": "sma", "period": 50},
            {"id": "close", "kind": "close"},
        ],
        "entry": {
            "type": "all",
            "conditions": [
                cmp(ind("rsi14"), "<", const(30)),
                cmp(ind("close"), ">", ind("sma50")),
            ],
        },
        "exit": cmp(ind("rsi14"), ">", const(55)),
        "exit_when_entry_false": False,
        "rank": {"by": "rsi14", "order": "asc"},
        "sizing": {"max_positions": 5, "allocation": 1.0},
        "risk": {"stop_loss_pct": 0.08, "take_profit_pct": None},
    },
    order=10,
)
