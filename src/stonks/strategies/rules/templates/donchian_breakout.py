"""Studio starting point: Buy a new high."""

from __future__ import annotations

from stonks.strategies.rules.templates._base import RuleTemplate, Said, cmp, ind

TEMPLATE = RuleTemplate(
    id="donchian_breakout",
    name=Said("Buy a new high", "Αγορά σε νέο υψηλό"),
    idea=Said(
        "Buys when the price closes above its highest close of the last 20 days. Sells under "
        "the lowest of the last 10 days, or after a 10% fall.",
        "Αγοράζει όταν η τιμή κλείνει πάνω από το υψηλότερο κλείσιμο των τελευταίων 20 "
        "ημερών. Πουλά κάτω από το χαμηλότερο των τελευταίων 10 ημερών ή μετά από πτώση 10%.",
    ),
    fails=Said(
        "Many new highs fall straight back, so it takes many small losses while it waits "
        "for a big move.",
        "Πολλά νέα υψηλά γυρίζουν αμέσως πίσω, οπότε παίρνει πολλές μικρές ζημιές μέχρι να "
        "έρθει μια μεγάλη κίνηση.",
    ),
    other_side=Said(
        "Sellers who think a stock at a new high is too dear to keep.",
        "Πωλητές που θεωρούν μια μετοχή σε νέο υψηλό πολύ ακριβή για να την κρατήσουν.",
    ),
    spec={
        "version": 1,
        "name": "Buy a new high",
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
