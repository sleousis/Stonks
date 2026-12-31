"""The Studio speaks plainly (REQ-FLOW-LANG-3): it never shows the words
node, edge, port, graph, DAG, schema, lineage or hash, never calls a block
value "live" (live means real money at a broker) and never uses Follow for
picking a stock (Follow means following a strategy). See
docs/design/vocabulary.md.

It reads what a person can see: every text of the block catalogue in both
languages, and every console text of the Studio pages, in English and in
the Greek the console shows for it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from stonks.app.studio import _text
from stonks.app.studio_flow import StudioFlow
from stonks.strategies.rules import TEMPLATES

WEB = Path(__file__).parents[3] / "web" / "src" / "app"
STUDIO = WEB / "pages" / "studio"
GREEK = json.loads((WEB / "core" / "i18n" / "el.json").read_text(encoding="utf-8"))

#: Never anywhere in the Studio.
NEVER = re.compile(
    r"\b(nodes?|edges?|ports?|graphs?|DAGs?|schemas?|lineages?|hash(es)?)\b", re.IGNORECASE
)
#: What a strategy buys is a stock in every Studio text, never "a name" (U-17).
STOCK_AS_NAME = re.compile(r"\bnames\b|\b(every|each|average|1) name\b", re.IGNORECASE)
#: The other sense of the word: what a copied draft is called.
_TITLES = {"Copies, new names and deleted drafts keep the count."}
#: Never about a block or a step: a block value is not "live", and picking a
#: stock is not "Follow" (following a strategy, on the Ship tab, is).
NEVER_IN_BLOCKS = re.compile(NEVER.pattern[:-3] + r"|live|Follow)\b", re.IGNORECASE)
_FOLLOW = re.compile(r"\bFollow\b")


def _bad_in_blocks(text: str) -> bool:
    """A word a block or a step never says. "Follow" counts as the word a
    control would show, so "a stop that follows the price" is fine."""
    hit = NEVER_IN_BLOCKS.search(text)
    if hit is None:
        return False
    return hit.group(1).lower() != "follow" or _FOLLOW.search(text) is not None


#: A console text: '...' | t in a template, t('...') or msg('...') in code.
_MARKED = (
    re.compile(r"'((?:[^'\\]|\\.)+)'\s*\|\s*t\b"),
    re.compile(r"\b(?:t|msg)\(\s*'((?:[^'\\]|\\.)+)'"),
)


def _texts(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        if set(value) == {"en", "el"}:
            yield value["en"]
            yield value["el"]
            return
        for v in value.values():
            yield from _texts(v)
    elif isinstance(value, list):
        for v in value:
            yield from _texts(v)


def studio_console_texts() -> dict[str, list[str]]:
    """Each console text of the Studio pages, by file, with its Greek."""
    out: dict[str, list[str]] = {}
    for path in sorted(STUDIO.rglob("*")):
        if path.suffix not in (".html", ".ts") or path.name.endswith(".spec.ts"):
            continue
        source = path.read_text(encoding="utf-8")
        found = [m.group(1).replace("\\'", "'") for rx in _MARKED for m in rx.finditer(source)]
        out[path.relative_to(STUDIO).as_posix()] = [*found, *(GREEK.get(f, "") for f in found)]
    return out


def test_the_reader_finds_the_studio_texts():
    texts = studio_console_texts()
    assert "Never sells by its own rule." in texts["flow/flow-model.ts"]
    assert "Ένας αριθμός" in texts["flow/flow-rows.ts"]


@pytest.mark.parametrize("bad", ["The graph of nodes", "a DAG", "schema", "its hash"])
def test_the_check_catches_each_word(bad: str):
    assert NEVER.search(bad) and _bad_in_blocks(bad)


@pytest.mark.parametrize("bad", ["a live value", "Follow AAPL"])
def test_the_check_catches_live_and_follow_about_a_block(bad: str):
    assert _bad_in_blocks(bad)
    assert not _bad_in_blocks("A stop that follows the price")


def test_the_block_catalogue_says_none_of_them():
    catalogue = StudioFlow(None).catalogue().model_dump(mode="json")  # type: ignore[arg-type]
    found = [t for t in _texts(catalogue) if _bad_in_blocks(t)]
    assert found == []


def test_the_templates_say_none_of_them():
    found = [
        said
        for t in TEMPLATES.values()
        for words in (t.name, t.idea, t.fails, t.other_side)
        for said in (_text(words).en, _text(words).el)
        if _bad_in_blocks(said)
    ]
    assert found == []


def test_the_studio_pages_say_none_of_them():
    found = {
        name: hits
        for name, texts in studio_console_texts().items()
        if (hits := [t for t in texts if NEVER.search(t)])
    }
    assert found == {}


def test_the_studio_says_stocks_and_never_names():
    said = [("catalogue", t) for t in _texts(StudioFlow(None).catalogue().model_dump(mode="json"))]  # type: ignore[arg-type]
    said += [(name, t) for name, texts in studio_console_texts().items() for t in texts]
    found = [
        (where, t)
        for where, t in said
        if t not in _TITLES and STOCK_AS_NAME.search(re.sub(r"\{\w+\}", "", t))
    ]
    assert found == []


def test_the_steps_never_call_a_value_live_or_a_pick_follow():
    found = {
        name: hits
        for name, texts in studio_console_texts().items()
        if name.startswith("flow/") and (hits := [t for t in texts if _bad_in_blocks(t)])
    }
    assert found == {}
