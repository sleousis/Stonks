"""Studio starting point: Move to the strongest each month (REQ-FLOW-START-6)."""

from __future__ import annotations

from stonks.strategies.rules.templates._base import RuleTemplate, Said, cmp, const, ind

TEMPLATE = RuleTemplate(
    id="monthly_rotation",
    name=Said("Move to the strongest each month", "Κάθε μήνα στις πιο δυνατές"),
    idea=Said(
        "Decides once a month. Buys stocks that rose over the last three months and did better "
        "than four in five of the list. Sells the ones that fell behind half of it.",
        "Αποφασίζει μία φορά τον μήνα. Αγοράζει μετοχές που ανέβηκαν το τελευταίο τρίμηνο και "
        "πήγαν καλύτερα από τις τέσσερις στις πέντε της λίστας. Πουλά όσες έμειναν πίσω από τις "
        "μισές.",
    ),
    fails=Said(
        "When the market turns, the stocks that rose most often fall most, and it waits up to a "
        "month before it acts.",
        "Όταν η αγορά γυρίζει, οι μετοχές που ανέβηκαν περισσότερο συχνά πέφτουν περισσότερο, και "
        "περιμένει έως έναν μήνα πριν αντιδράσει.",
    ),
    other_side=Said(
        "People who sell what has gone up and hold on to what has gone down.",
        "Όσοι πουλούν ό,τι ανέβηκε και κρατούν ό,τι έπεσε.",
    ),
    spec={
        "version": 1,
        "name": "Move to the strongest each month",
        "interval": "1d",
        "universe": {"asset_classes": ["equity"]},
        "indicators": [
            {"id": "rise", "kind": "roc", "period": 63},
            {"id": "place", "kind": "score", "of": "rise", "how": "place"},
        ],
        "entry": {
            "type": "all",
            "conditions": [
                cmp(ind("place"), ">", const(0.8)),
                cmp(ind("rise"), ">", const(0.0)),
            ],
        },
        "exit": cmp(ind("place"), "<", const(0.5)),
        "exit_when_entry_false": False,
        "rank": {"by": "rise", "order": "desc"},
        "sizing": {"max_positions": 10, "allocation": 1.0},
        "risk": {"stop_loss_pct": None, "take_profit_pct": None},
        "schedule": "month",
    },
    order=50,
)
