"""Studio starting point: Ride the trend."""

from __future__ import annotations

from stonks.strategies.rules.templates._base import RuleTemplate, Said, cmp, ind

TEMPLATE = RuleTemplate(
    id="sma_trend_following",
    name=Said("Ride the trend", "Ακολούθησε την τάση"),
    idea=Said(
        "Holds a stock while its 20 day average stays above its 50 day average. Sells when "
        "it drops back below.",
        "Κρατά μια μετοχή όσο ο μέσος όρος 20 ημερών μένει πάνω από τον μέσο όρο 50 ημερών. "
        "Πουλά όταν πέσει ξανά κάτω.",
    ),
    fails=Said(
        "When prices go back and forth with no trend, it buys late and sells late, again "
        "and again.",
        "Όταν οι τιμές πάνε πάνω κάτω χωρίς τάση, αγοράζει αργά και πουλά αργά, ξανά και ξανά.",
    ),
    other_side=Said(
        "People who sell a rising stock too early, or wait too long to buy it back.",
        "Όσοι πουλούν νωρίς μια μετοχή που ανεβαίνει ή αργούν να την ξαναγοράσουν.",
    ),
    spec={
        "version": 1,
        "name": "Ride the trend",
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
