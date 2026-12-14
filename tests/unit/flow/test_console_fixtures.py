"""The console's tests use the server's own catalogue and a template opened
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
from stonks.strategies.flow.notes import notes_of
from stonks.strategies.flow.rules_v1 import open_rules
from stonks.strategies.rules import TEMPLATES

FIXTURE = Path(__file__).parents[3] / "web" / "src" / "testing" / "block-fixtures.json"
TEMPLATE = "rsi_mean_reversion"


def fixtures() -> dict[str, Any]:
    catalogue = StudioFlow(None).catalogue().model_dump(mode="json")  # type: ignore[arg-type]
    document = open_rules(TEMPLATES[TEMPLATE].spec).document
    flow = {
        "draft_id": "draft_abc123",
        "revision": "rev1",
        "format": "rules",
        "view": {},
        "left_out": [],
        "document": document.as_json(),
        "check": FlowCheck.of(check(document.as_json())).model_dump(mode="json"),
        "notes": [
            FlowNote(block=n.block, text=Text.of(n.text), made_on=n.made_on).model_dump(mode="json")
            for n in notes_of(document)
        ],
    }
    return {"catalogue": catalogue, "dip": flow}


def _text(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def test_the_console_fixture_is_the_servers_catalogue():
    assert FIXTURE.read_text(encoding="utf-8") == _text(fixtures()), (
        "Write it again: uv run python -m tests.unit.flow.test_console_fixtures"
    )


if __name__ == "__main__":
    FIXTURE.write_text(_text(fixtures()), encoding="utf-8", newline="\n")
