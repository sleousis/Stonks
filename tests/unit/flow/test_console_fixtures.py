"""The console's tests use the server's own catalogue and a dip buyer opened
as blocks, never a hand-written copy (REQ-FLOW-API-2). This fails when the
catalogue changes until the fixture is written again:

    uv run python -m tests.unit.flow.test_console_fixtures
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from stonks.app.studio_flow import FlowCheck, FlowNote, StudioFlow, Text
from stonks.strategies.flow.checking import check
from stonks.strategies.flow.clock import clock_words
from stonks.strategies.flow.notes import notes_of
from stonks.strategies.flow.rules_v1 import open_rules
from stonks.strategies.rules import TEMPLATES
from tests.unit.flow.kit import DIP_RULES, edit
from tests.unit.flow.kit import state as kit_state

FIXTURE = Path(__file__).parents[3] / "web" / "src" / "testing" / "block-fixtures.json"


def fixtures() -> dict[str, Any]:
    catalogue = StudioFlow(None).catalogue().model_dump(mode="json")  # type: ignore[arg-type]
    document = open_rules(DIP_RULES).document
    flow = {
        "draft_id": "draft_abc123",
        "revision": "rev1",
        "format": "rules",
        "view": {},
        "left_out": [],
        "document": document.as_json(),
        "check": FlowCheck.of(check(document.as_json())).model_dump(mode="json"),
        "clock": Text.of(clock_words(document.decides.interval)).model_dump(mode="json"),
        "notes": [
            FlowNote(block=n.block, text=Text.of(n.text), made_on=n.made_on).model_dump(mode="json")
            for n in notes_of(document)
        ],
    }
    return {"catalogue": catalogue, "dip": flow, "samples": samples()}


def samples() -> dict[str, Any]:
    """Ten strategies the console says in English and Greek (REQ-FLOW-LANG-2):
    every template, and four that use what no template does."""
    rules = {key: t.spec for key, t in TEMPLATES.items()}
    found = {key: open_rules(spec).document.as_json() for key, spec in rules.items()}

    def built(name: str, *edits: dict[str, Any], **rules: Any) -> None:
        state = edit(kit_state(open_rules(DIP_RULES | rules).document.as_json()), *edits)
        found[name] = state.state.document.as_json()

    built(
        "dip_either_way",
        {
            "op": "set_fields",
            "id": "buy",
            "set": {"all": None, "any": [["rsi14", "<=", 25], ["close", "crosses_above", "sma50"]]},
        },
        {"op": "set_fields", "id": "hold", "set": {"most": 1, "take_profit": 0.2}},
    )
    built(
        "dip_calm_market",
        {"op": "set_fields", "id": "hold", "set": {"calm_vix_at_most": 25, "stop_loss": None}},
        {"op": "set_fields", "id": "sma50", "set": {"every": "1w", "period": 20}},
    )
    built(
        "dip_never_sells",
        {"op": "disconnect", "to": "hold", "input": "sell"},
        {"op": "set_fields", "id": "hold", "set": {"stop_loss": None}},
        universe={"asset_classes": ["equity"], "tickers": ["AAPL.US", "MSFT.US"]},
    )
    built(
        "dip_market_gate",
        {
            "op": "set_fields",
            "id": "hold",
            "set": {"market_above_average": True, "calm_vix_at_most": 30},
        },
        {"op": "set_fields", "id": "size", "set": {"share": 0.5}},
    )
    return found


def _text(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def test_the_console_fixture_is_the_servers_catalogue():
    assert FIXTURE.read_text(encoding="utf-8") == _text(fixtures()), (
        "Write it again: uv run python -m tests.unit.flow.test_console_fixtures"
    )


if __name__ == "__main__":
    FIXTURE.write_text(_text(fixtures()), encoding="utf-8", newline="\n")
