"""Studio starting point: Buy only in a rising market (REQ-FLOW-START-6)."""

from __future__ import annotations

from stonks.strategies.rules.templates._base import RuleTemplate, Said, cmp, ind

TEMPLATE = RuleTemplate(
    id="market_gate",
    name=Said("Buy only in a rising market", "Αγορά μόνο σε ανοδική αγορά"),
    idea=Said(
        "Buys a stock that crosses above its average of 50 days, but only while the market is "
        "above its own average of 200 days. Sells when the stock drops back below its average.",
        "Αγοράζει μια μετοχή που περνά πάνω από τον μέσο όρο 50 ημερών της, αλλά μόνο όσο η αγορά "
        "είναι πάνω από τον δικό της μέσο όρο 200 ημερών. Πουλά όταν η μετοχή πέσει ξανά κάτω από "
        "τον μέσο όρο της.",
    ),
    fails=Said(
        "The market crosses its average back and forth in some years. Then it buys late and "
        "misses the first weeks of a recovery.",
        "Κάποιες χρονιές η αγορά περνά τον μέσο όρο της πέρα δώθε. Τότε αγοράζει αργά και χάνει "
        "τις πρώτες εβδομάδες μιας ανάκαμψης.",
    ),
    other_side=Said(
        "People who buy every fall and hold through the long ones.",
        "Όσοι αγοράζουν κάθε πτώση και κρατούν και στις μεγάλες.",
    ),
    spec={
        "version": 1,
        "name": "Buy only in a rising market",
        "interval": "1d",
        "universe": {"asset_classes": ["equity"]},
        "indicators": [
            {"id": "close", "kind": "close"},
            {"id": "avg50", "kind": "sma", "period": 50},
            {"id": "roc20", "kind": "roc", "period": 20},
        ],
        "entry": cmp(ind("close"), "crosses_above", ind("avg50")),
        "exit": cmp(ind("close"), "<", ind("avg50")),
        "exit_when_entry_false": False,
        "rank": {"by": "roc20", "order": "desc"},
        "sizing": {"max_positions": 5, "allocation": 1.0},
        "risk": {"stop_loss_pct": 0.1, "take_profit_pct": None},
        "regime": {
            "conditions": [{"kind": "price_trend", "ticker": "SPY.US", "sma": 200}],
            "k": 1,
        },
    },
    order=60,
)
