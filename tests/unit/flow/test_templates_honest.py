"""Templates are never sorted or badged by a past return, and none raises
the stake after a loss (REQ-FLOW-START-3, REQ-STRAT-INV-8, P1)."""

from __future__ import annotations

import dataclasses
from pathlib import Path

from stonks.app.studio import RuleTemplateView
from stonks.strategies.rules.spec import RiskExits, Sizing, validate_spec
from stonks.strategies.rules.templates import TEMPLATES

ROOT = Path(__file__).resolve().parents[3]

#: Words that would make a template a performance claim.
PERFORMANCE = ("return", "sharpe", "drawdown", "profit", "cagr", "win", "gain", "best", "top")

#: Every setting that sizes a position. None can depend on a past loss.
SIZING = {"max_positions", "top_k", "allocation", "own"}


def test_templates_keep_the_order_a_person_reads_them_in() -> None:
    assert list(TEMPLATES) == [
        "rsi_mean_reversion",
        "sma_trend_following",
        "donchian_breakout",
        "good_companies",
        "monthly_rotation",
        "market_gate",
    ]


def test_a_template_carries_no_result_to_sort_or_badge_by() -> None:
    fields = {f.name for f in dataclasses.fields(next(iter(TEMPLATES.values())))}
    fields |= set(RuleTemplateView.model_fields)
    assert not [f for f in fields if any(w in f.lower() for w in PERFORMANCE)]
    for template in TEMPLATES.values():
        # A name is the idea, never a figure ("Buy the dip", not "Made 40%").
        said = f"{template.name.en} {template.name.el}".lower()
        assert "%" not in said and not any(c.isdigit() for c in said), template.id


def test_no_template_raises_the_stake_after_a_loss() -> None:
    assert set(Sizing.model_fields) == SIZING, "a new sizing setting needs this test"
    assert not [f for f in RiskExits.model_fields if "martingale" in f or "double" in f]
    for template in TEMPLATES.values():
        spec = validate_spec(template.spec)
        # Equal parts of the money every time: a loss never changes the size.
        assert set(spec.sizing.model_dump()) == SIZING - {"own"}, template.id
        assert spec.sizing.own is None and spec.pair is None, template.id
        assert 0 < spec.sizing.allocation <= 1.0, template.id


def test_the_console_lists_templates_in_the_order_the_server_gives() -> None:
    page = (ROOT / "web/src/app/pages/studio/studio.page.ts").read_text(encoding="utf-8")
    start = page.index("protected readonly options")
    block = page[start : page.index("protected readonly nameError", start)]
    assert "templates.map(" in block
    assert ".sort(" not in block, "templates are never sorted in the console"
