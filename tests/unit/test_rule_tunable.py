"""How many numbers of a rule strategy can be tuned (REQ-FLOW-HONEST-5)."""

from __future__ import annotations

import copy

from stonks.strategies.rules import TEMPLATES
from stonks.strategies.rules.tunable import tunable_numbers


def _spec(**changes):
    spec = {
        "version": 1,
        "indicators": [
            {"id": "price", "kind": "close"},
            {"id": "fast", "kind": "sma", "period": 20},
            {"id": "unused", "kind": "rsi", "period": 14},
        ],
        "entry": {
            "type": "compare",
            "left": {"type": "indicator", "id": "price"},
            "op": ">",
            "right": {"type": "indicator", "id": "fast"},
        },
        "rank": {"by": "fast"},
    }
    return spec | changes


def test_a_measure_counts_once_and_an_unread_one_not_at_all():
    # 20 days, and how many names it holds
    assert tunable_numbers(_spec()) == 2


def test_every_limit_and_stop_counts():
    over = {
        "type": "compare",
        "left": {"type": "indicator", "id": "unused"},
        "op": ">",
        "right": {"type": "constant", "value": 70},
    }
    spec = _spec(
        exit=over,
        sizing={"max_positions": 5, "top_k": 2, "allocation": 0.9},
        risk={"stop_loss_pct": 0.1, "trailing_stop_atr_multiple": 3.0},
    )
    # 20 and 14 days, 70, three sizes, a stop, a trailing stop and its days
    assert tunable_numbers(spec) == 9


def test_every_shipped_template_has_some():
    for template in TEMPLATES.values():
        assert tunable_numbers(copy.deepcopy(template.spec)) >= 2
