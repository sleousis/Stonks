"""Studio starter template: SMA trend following."""

from __future__ import annotations

from stonks.strategies.rules.templates._base import RuleTemplate, cmp, ind

TEMPLATE = RuleTemplate(
    id="sma_trend_following",
    title="SMA trend following",
    description="Holds a stock while its 20 day average is above its 50 day average. "
    "Sells when it drops back below.",
    spec={
        "version": 1,
        "name": "SMA trend following",
        "interval": "1d",
        "universe": {"asset_classes": ["equity"]},
        "indicators": [
            {"id": "sma20", "kind": "sma", "period": 20},
            {"id": "sma50", "kind": "sma", "period": 50},
            {"id": "roc20", "kind": "roc", "period": 20},
        ],
        "entry": cmp(ind("sma20"), ">", ind("sma50")),
        "exit": cmp(ind("sma20"), "crosses_below", ind("sma50")),
        "exit_when_entry_false": False,
        "rank": {"by": "roc20", "order": "desc"},
        "sizing": {"max_positions": 5, "allocation": 1.0},
        "risk": {"stop_loss_pct": None, "take_profit_pct": None},
    },
    order=20,
)
