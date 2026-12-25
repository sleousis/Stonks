"""Studio starting point: Good companies at a fair price."""

from __future__ import annotations

from stonks.strategies.rules.templates._base import RuleTemplate, Said, cmp, const, ind

TEMPLATE = RuleTemplate(
    id="good_companies",
    name=Said("Good companies at a fair price", "Καλές εταιρείες σε λογική τιμή"),
    idea=Said(
        "Buys companies that earn a lot on their owners' money while their profit is high "
        "for the price. Sells when the price runs ahead of the profit, or after a 15% fall.",
        "Αγοράζει εταιρείες που βγάζουν πολλά στα χρήματα των μετόχων τους ενώ το κέρδος "
        "τους είναι υψηλό για την τιμή. Πουλά όταν η τιμή ξεφύγει από το κέρδος ή μετά από "
        "πτώση 15%.",
    ),
    fails=Said(
        "Company figures look back. A company can be cheap because its best years are over, "
        "and the next report can be worse.",
        "Τα οικονομικά στοιχεία κοιτούν πίσω. Μια εταιρεία μπορεί να είναι φθηνή επειδή "
        "πέρασαν τα καλά της χρόνια, και η επόμενη έκθεση μπορεί να είναι χειρότερη.",
    ),
    other_side=Said(
        "Investors who chase the newest story and leave dull, profitable companies behind.",
        "Επενδυτές που κυνηγούν την πιο νέα ιστορία και αφήνουν πίσω βαρετές, κερδοφόρες "
        "εταιρείες.",
    ),
    spec={
        "version": 1,
        "name": "Good companies at a fair price",
        "interval": "1d",
        "universe": {"asset_classes": ["equity"]},
        "indicators": [
            {"id": "roe", "kind": "roe"},
            {"id": "ey", "kind": "earnings_yield"},
        ],
        "entry": {
            "type": "all",
            "conditions": [
                cmp(ind("roe"), ">", const(0.15)),
                cmp(ind("ey"), ">", const(0.05)),
            ],
        },
        "exit": cmp(ind("ey"), "<", const(0.04)),
        "exit_when_entry_false": False,
        "rank": {"by": "ey", "order": "desc"},
        "sizing": {"max_positions": 10, "allocation": 1.0},
        "risk": {"stop_loss_pct": 0.15, "take_profit_pct": None},
    },
    order=40,
)
