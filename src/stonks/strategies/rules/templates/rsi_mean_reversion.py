"""Studio starting point: Buy the dip in strong stocks."""

from __future__ import annotations

from stonks.strategies.rules.templates._base import RuleTemplate, Said, cmp, const, ind

TEMPLATE = RuleTemplate(
    id="rsi_mean_reversion",
    name=Said("Buy the dip in strong stocks", "Αγορά στην πτώση δυνατών μετοχών"),
    idea=Said(
        "Buys a stock in a long rise after a few sharp down days, while it still trades above "
        "its 200 day average. Sells when it bounces back.",
        "Αγοράζει μια μετοχή σε μακρά άνοδο μετά από λίγες απότομες πτωτικές ημέρες, ενώ μένει "
        "πάνω από τον μέσο όρο 200 ημερών. Πουλά όταν ανακάμψει.",
    ),
    fails=Said(
        "In a crash strong stocks keep falling too, and a dip turns into a slide.",
        "Σε μια κατάρρευση πέφτουν και οι δυνατές μετοχές, και η πτώση γίνεται κατρακύλα.",
    ),
    other_side=Said(
        "Sellers in a hurry, such as funds that must cut risk at once.",
        "Πωλητές που βιάζονται, όπως ταμεία που πρέπει να μειώσουν αμέσως τον κίνδυνο.",
    ),
    spec={
        "version": 1,
        "name": "Buy the dip in strong stocks",
        "interval": "1d",
        "universe": {"asset_classes": ["equity"]},
        "indicators": [
            {"id": "rsi2", "kind": "rsi", "period": 2},
            {"id": "sma200", "kind": "sma", "period": 200},
            {"id": "close", "kind": "close"},
        ],
        "entry": {
            "type": "all",
            "conditions": [
                cmp(ind("rsi2"), "<", const(10)),
                cmp(ind("close"), ">", ind("sma200")),
            ],
        },
        "exit": cmp(ind("rsi2"), ">", const(70)),
        "exit_when_entry_false": False,
        "rank": {"by": "rsi2", "order": "asc"},
        "sizing": {"max_positions": 5, "allocation": 1.0},
        "risk": {"stop_loss_pct": 0.08, "take_profit_pct": None},
    },
    order=10,
)
