"""Slash commands, completed with what the app offers (REQ-API-CLI-23)."""

from __future__ import annotations

import pytest

from stonks.terminal.commands import (
    COMMANDS,
    Choice,
    Offers,
    command,
    models_of,
    pick,
    skills_of,
    typed,
)

OFFERS = Offers(
    models=models_of(
        [
            {"id": "qwen", "label": "Qwen3 14B", "state_text": "Loaded"},
            {"id": "gemma", "label": "Gemma", "state_text": "About 9 s to load"},
        ]
    ),
    skills=skills_of(
        [
            {"id": "sk_1", "name": "portfolio-review", "description": "One book\x1b[2J at a time"},
            {"id": "sk_2", "name": "Ανάλυση", "description": "Μία εταιρεία"},
            {"id": "sk_3", "name": "gone", "description": "", "deleted": True},
        ]
    ),
    chats=[Choice("cnv_1", "Risk of my book"), Choice("cnv_2", "Κίνδυνος")],
)


def words(text: str) -> list[str]:
    return [new for new, _, _ in OFFERS.matches(text)]


def test_the_commands_the_chat_promises() -> None:
    names = [c.name for c in COMMANDS]
    assert names == ["help", "new", "chats", "search", "model", "skills", "stop", "export", "quit"]


@pytest.mark.parametrize(
    ("text", "parts"),
    [
        ("/model qwen", ("model", "qwen")),
        ("  /search  two words ", ("search", "two words")),
        ("/quit", ("quit", "")),
        ("/portfolio-review and\nthe risk", ("portfolio-review", "and\nthe risk")),
        ("/usr/bin is a folder", None),
        ("not /quit", None),
        ("/", None),
    ],
)
def test_a_command_is_a_slash_and_a_name(text: str, parts: tuple[str, str] | None) -> None:
    assert typed(text) == parts


def test_names_match_as_in_the_console() -> None:
    for name in ("Exit", "q", "quit"):
        found = command(name)
        assert found is not None and found.name == "quit"
    assert command("nope") is None


def test_a_slash_lists_commands_and_the_apps_skills() -> None:
    assert words("/")[:2] == ["/help", "/new"]
    assert words("/")[-2:] == ["/portfolio-review", "/Ανάλυση"]
    assert words("/portf") == ["/portfolio-review"]
    assert words("/αν") == ["/Ανάλυση"]
    assert words("/ex") == ["/export", "/quit"]


def test_what_follows_comes_from_the_app() -> None:
    assert words("/model ") == ["qwen", "gemma"]
    assert words("/model 14") == ["qwen"]
    assert words("/skills no") == ["none"]
    assert words("/chats risk") == ["1"]
    assert words("/chats ") == ["1", "2"]
    assert words("/export ") == []


def test_only_a_line_with_a_slash_completes() -> None:
    assert words("model ") == []
    assert words("/search x\n/") == []


def test_what_the_app_says_is_cleaned() -> None:
    assert OFFERS.skills[0].about == "One book at a time"
    assert [s.name for s in OFFERS.skills] == ["portfolio-review", "Ανάλυση"]


def test_a_choice_is_named_by_id_name_or_only_start() -> None:
    assert pick(OFFERS.models, "QWEN") == OFFERS.models[0]
    assert pick(OFFERS.models, "gemma") == OFFERS.models[1]
    assert pick(OFFERS.models, "qwen3 14b") == OFFERS.models[0]
    assert pick(OFFERS.models, "ge") == OFFERS.models[1]
    assert pick(OFFERS.models, "") is None
    assert pick([Choice("a1", "a1"), Choice("a2", "a2")], "a") is None
