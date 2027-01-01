"""A suggested strategy or change as a card that opens the before and after
(REQ-FLOW-AI-1). The card has no Accept: the person accepts on the page that
draws the change, never in a chat. The console reads the suggestion itself
again by its id, so the card speaks the person's language and knows whether
the suggestion was answered since."""

from __future__ import annotations

from typing import Any

from stonks.assistant.widgets._base import Shaped

KIND = "flow_suggestion"
TOOLS = ("propose_flow_edits", "get_flow_proposal")


def shape(tool: str, arguments: dict[str, Any], result: Any, rows: int) -> Shaped | None:
    if not isinstance(result, dict) or not str(result.get("id", "")).startswith("prop_"):
        return None
    changes = [str(c) for c in result.get("changes") or []]
    missing = [str(m) for m in result.get("missing") or []]
    said = str(result.get("said_back", ""))
    lines = [said, *(f"- {c}" for c in changes)]
    lines += [f"- No block can do this: {m}" for m in missing]
    return Shaped(
        data={
            "id": result["id"],
            "name": str(result.get("name", "")),
            "isNew": not result.get("draft_id"),
            "saidBack": said,
            "missing": bool(missing),
        },
        markdown="\n".join(x for x in lines if x),
        open_in=None if missing else {"path": f"/studio/suggestion/{result['id']}", "query": {}},
    )
