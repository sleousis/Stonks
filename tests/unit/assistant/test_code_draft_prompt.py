"""The assistant may write Python strategy drafts once the server allows
code strategies (REQ-STRAT-CODE-2). The prompt and the tool descriptions
say so, say the code runs in the sandbox, and say the person confirms a
code draft before it is saved."""

from __future__ import annotations

import inspect

from stonks.assistant import catalog
from stonks.assistant.prompt import SYSTEM_PROMPT
from stonks.mcp.tools import studio


def test_the_prompt_tells_the_model_how_to_write_a_code_draft():
    text = " ".join(SYSTEM_PROMPT.split())
    assert "get_studio_capabilities" in text
    assert "code_strategies" in text
    assert "kind code" in text and "source_code" in text
    assert "sandbox" in text
    assert "validate_draft" in text


def test_the_prompt_says_a_code_draft_waits_for_the_person():
    text = " ".join(SYSTEM_PROMPT.split())
    assert "Python code draft is shown to the person first" in text


def test_the_tool_text_no_longer_says_code_runs_in_the_server():
    source = inspect.getsource(studio)
    assert "inside the API server" not in source
    assert "sandbox" in source
    assert "inside the API server" not in inspect.getsource(catalog.runs_without_asking)


def test_code_drafts_still_need_the_person():
    assert not catalog.runs_without_asking(
        "create_draft", {"name": "x", "kind": "code", "source_code": "x = 1"}
    )
    assert catalog.runs_without_asking("validate_draft", {"draft_id": "d1"})
