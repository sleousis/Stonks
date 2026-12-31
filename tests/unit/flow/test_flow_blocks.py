"""The block catalogue: one module adds a block, with words in both
languages (REQ-FLOW-BLOCK-1, -17, REQ-FLOW-LANG-1)."""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

import stonks.strategies.flow as flow_package
import stonks.strategies.flow.blocks as blocks_package
from stonks.strategies.flow import Words, block_registry, search_blocks
from stonks.strategies.flow.base import LANE_WORDS, Block
from stonks.strategies.flow.catalogue import STATE_WORDS, document_schema, setting_facts
from stonks.strategies.flow.types import TYPE_WORDS

#: Words no text of the server uses (REQ-FLOW-LANG-3).
BANNED = re.compile(
    r"\b(nodes?|edges?|ports?|graphs?|DAG|schema|lineage|hash|live|follow)\b"
    r"|\b(κόμβο\w*|γράφο\w*|ζωνταν\w*)\b",
    re.IGNORECASE,
)


#: What a strategy buys is a stock in every text, never "a name" (U-17).
STOCK_AS_NAME = re.compile(r"\bnames\b|\b(every|each|lowest|average|a|1) name\b", re.IGNORECASE)

#: What makes a text a person reads.
SAID_BY = {"Words", "Said", "ValidationError"}

#: The article a measure's subject may add to its name.
ARTICLE = re.compile(r"^(The|This|Ο|Η|Το|Τα|Αυτός ο|Αυτή η|Αυτό το) ")


def _texts(block: Block) -> Iterator[tuple[str, Words]]:
    yield "name", block.name
    yield "trade name", block.trade_name
    yield "sentence", block.sentence
    yield "subject", block.subject
    yield "question", block.question.words
    yield "offer", block.offer
    if block.hindsight is not None:
        yield "hindsight", block.hindsight
    for i in block.inputs:
        yield f"{i.name} label", i.label
        yield f"{i.name} subject", i.subject
    for name, s in block.settings.items():
        yield f"{name} label", s.label
        if s.help is not None:
            yield f"{name} help", s.help
        for value, words in s.choices.items():
            yield f"{name}={value}", words


def _plain(where: str, text: str) -> None:
    assert text and text == text.strip(), where
    assert "—" not in text and "–" not in text, f"{where}: dash"
    assert not BANNED.search(text), f"{where}: {text}"


def check_words(where: str, words: Words) -> None:
    for text in words.texts():
        _plain(where, text)
    assert re.search("[a-zA-Z]", words.en) and not re.search("[α-ωΑ-Ω]", words.en), where
    assert words.el == "Z-score" or re.search("[α-ωά-ώΑ-Ω]", words.el), f"{where}: no Greek"


@pytest.mark.parametrize("kind", block_registry())
def test_every_block_has_english_and_greek_words(kind: str):
    block = block_registry()[kind]
    for what, words in _texts(block):
        check_words(f"{kind} {what}", words)
    fields = {f.alias or n for n, f in block.Settings.model_fields.items()}
    assert fields == set(block.settings), "every setting needs words"
    for name, fact in setting_facts(block).items():
        assert set(fact["choices"] or ()) == set(block.settings[name].choices), f"{kind}.{name}"


@pytest.mark.parametrize("kind", [k for k in block_registry() if k.startswith("measure.")])
def test_a_measure_has_one_name_in_the_block_and_in_a_sentence(kind: str):
    """U-17: the block list, a rule and the reason of a trade call one
    number by one name, so nobody looks for a second one."""
    block = block_registry()[kind]
    for name, subject in zip(block.name.texts(), block.subject.texts(), strict=True):
        plain = re.sub(r" \([^)]*\)$", "", name)
        assert ARTICLE.sub("", subject).casefold() == plain.casefold(), f"{name} / {subject}"


def test_the_shared_words_are_in_both_languages():
    for state, words in STATE_WORDS.items():
        check_words(state, words)
    for lane, words in LANE_WORDS.items():
        check_words(lane, words)
    for kind, t in TYPE_WORDS.items():
        for words in (t.name, t.gives, t.needs):
            check_words(kind, words)


def test_every_error_text_in_the_source_is_in_both_languages():
    """Each ``Words(...)`` of the package has two texts, and neither uses a
    word of ours."""
    root = Path(str(flow_package.__file__)).parent
    seen = 0
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Words"):
                continue
            where = f"{path.name}:{node.lineno}"
            assert len(node.args) == 2, where
            for arg in node.args:
                text = "".join(
                    c.value
                    for c in ast.walk(arg)
                    if isinstance(c, ast.Constant) and isinstance(c.value, str)
                )
                if text:
                    seen += 1
                    _plain(where, text.strip())
    assert seen > 300


def test_every_studio_text_of_the_server_says_stocks_and_never_names():
    root = Path(str(flow_package.__file__)).parent
    app = root.parents[1] / "app"
    found = []
    for path in [*root.rglob("*.py"), *app.glob("studio*.py"), *app.glob("flow*.py")]:
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", "") in SAID_BY):
                continue
            for c in ast.walk(node):
                if isinstance(c, ast.Constant) and isinstance(c.value, str):
                    said = re.sub(r"\{\w+\}", "", c.value)
                    if " " in said and STOCK_AS_NAME.search(said):
                        found.append(f"{path.name}:{c.lineno}: {said}")
    assert found == []


def test_a_block_starts_with_working_settings():
    """Except for a list of names and a condition, which only a person has."""
    only_a_person = {"names.typed", "names.stored", "decide.when"}
    for kind, block in block_registry().items():
        if kind not in only_a_person:
            start = dict(block.start)
            block.Settings.model_validate(start)
            assert not list(block.problems(start, {})), kind


def test_names_do_not_repeat():
    offered = [b for b in block_registry().values() if b.offered]
    for lang in ("en", "el"):
        names = [getattr(b.name, lang) for b in offered]
        assert len(set(names)) == len(names)


# ---- search --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "first"),
    [
        ("RSI", "measure.rsi"),
        ("fell hard", "measure.rsi"),
        ("fallen", "measure.rsi"),
        ("moving average", "measure.sma"),
        ("average price", "measure.sma"),
        ("μέση τιμή", "measure.sma"),
        ("κινητος μεσος", "measure.sma"),
        ("ΟΓΚΟΣ", "measure.volume"),
        ("μόχλευση", "measure.leverage"),
        ("equal weight", "size.equal"),
        ("ίσα μέρη", "size.equal"),
    ],
)
def test_search_finds_the_plain_and_the_trade_name_in_both_languages(text: str, first: str):
    assert search_blocks(text)[0].kind == first


def test_every_offered_block_is_found_by_each_of_its_names():
    for block in search_blocks(""):
        for text in (*block.name.texts(), *block.trade_name.texts()):
            assert block in search_blocks(text), text


def test_the_add_list_is_grouped_by_question():
    questions = [b.question.id for b in search_blocks("")]
    assert questions == sorted(questions, key=questions.index)
    assert questions[0] == "which_names" and questions[-1] == "result"
    assert "measure.trailing_return" not in {b.kind for b in search_blocks("")}
    assert search_blocks("zzz") == []


# ---- one module, everywhere --------------------------------------------------------------

MODULE = """
from pydantic import Field
from stonks.strategies.flow.base import BlockSettings, Setting
from stonks.strategies.flow.measure import Measure
from stonks.strategies.flow.questions import Question
from stonks.strategies.flow.words import Words


class Gap(Measure):
    kind = "measure.gap"
    question = Question("gap", Words("Did it jump?", "Έκανε άλμα;"), 65)
    name = Words("Overnight jump", "Νυχτερινό άλμα")
    trade_name = Words("Gap", "Χάσμα τιμής")
    sentence = Words("How far it opened from the last close.", "Πόσο μακριά άνοιξε.")
    subject = Words("The jump", "Το άλμα")

    class Settings(BlockSettings):
        bars: int = Field(default=1, ge=1, le=9)

    settings = {"bars": Setting(Words("Length", "Διάρκεια"), unit="candles")}

    def indicator(self, settings):
        return {"kind": "roc", "period": settings.bars}
"""


@pytest.fixture
def extra_block(tmp_path, monkeypatch) -> Iterator[str]:
    """A block module dropped into the package, and nothing else."""
    (tmp_path / "gap.py").write_text(MODULE, encoding="utf-8")
    monkeypatch.setattr(blocks_package, "__path__", [*blocks_package.__path__, str(tmp_path)])
    block_registry.cache_clear()
    yield "measure.gap"
    sys.modules.pop(f"{blocks_package.__name__}.gap", None)
    block_registry.cache_clear()


def test_one_module_adds_a_block_everywhere(extra_block: str):
    from tests.unit.flow.kit import edit, state

    assert extra_block in block_registry()
    assert search_blocks("νυχτερινο")[0].kind == extra_block
    assert extra_block in str(document_schema())
    after = edit(
        state(),
        {"op": "add_block", "block": {"id": "gap", "kind": extra_block, "in": {"prices": "names"}}},
        {"op": "connect", "to": "hold", "input": "rank", "from": "gap"},
    )
    assert after.check.rules is not None and after.check.rules.rank.by == "gap"
    for what, words in _texts(block_registry()[extra_block]):
        check_words(what, words)


def test_a_block_without_greek_fails_the_build():
    with pytest.raises(AssertionError, match="no Greek"):
        check_words("x", Words("Gap", "Gap"))


def test_the_document_schema_takes_what_the_server_takes():
    from jsonschema import Draft202012Validator

    from tests.unit.flow.kit import dip

    schema = document_schema()
    Draft202012Validator.check_schema(schema)
    valid = Draft202012Validator(schema)
    assert valid.is_valid(dip())
    wrong = dip()
    wrong["blocks"][1]["set"]["period"] = 0
    assert not valid.is_valid(wrong)
