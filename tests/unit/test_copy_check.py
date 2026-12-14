"""The words outside the console (tools/copy_check.py): REQ-UX-COPY-1,
REQ-UX-COPY-4, REQ-UX-COPY-6 and REQ-UX-MONEY-5."""

from __future__ import annotations

from collections import Counter

import pytest

from stonks.core.progress import counted
from tools import copy_check
from tools.copy_check import Text, Words

DASH = "\N{EM DASH}"


@pytest.fixture(scope="module")
def words() -> Words:
    return Words()


def _rules(words: Words, text: str, surface: str = "cli") -> list[str]:
    return [p.rule for p in words.check(Text(surface, "x.py:1", text))]


def test_every_surface_people_read_keeps_the_vocabulary():
    problems = copy_check.check(copy_check.texts(), Words())
    assert not problems, "\n".join(map(str, problems))


def test_every_surface_is_read():
    seen = Counter(t.surface for t in copy_check.texts())
    assert set(seen) >= {"cli", "alerts", "assistant", "mcp", "guides"}
    assert min(seen[s] for s in ("cli", "alerts", "assistant", "mcp", "guides")) > 50, seen


@pytest.mark.parametrize(
    ("text", "rule"),
    [
        ("The next tick trades it", "tick"),
        ("Queue an ingest of prices", "ingest"),
        ("Runs as a model book", "model-book"),
        ("Turn the kill switch on", "kill-switch"),
        ("Needs a passing go-live check", "live"),
        ("Follow live prices", "live"),
        (f"Orders {DASH} today", "dash"),
        ("2 order(s) rejected", "plural"),
        ("Halt on pf_ab12cd", "id"),
    ],
)
def test_a_word_the_vocabulary_replaced_is_a_problem(words: Words, text: str, rule: str):
    assert rule in _rules(words, text, "alerts")


@pytest.mark.parametrize(
    "text",
    [
        "One trading run. Scores every approved strategy",
        "The live portfolio trades real money at a broker",
        "Source bars come from `ingest prices` or `ingest intraday`",
        "Run stonks halts kill to stop",
        "Set `[production] tick` first",
        "3 orders rejected",
    ],
)
def test_the_right_words_and_code_pass(words: Words, text: str):
    assert _rules(words, text) == []


def test_alerts_are_found_by_their_keyword_and_log_lines_are_not():
    source = 'send(title="tick failed", note="by the tick")\n_log.error("tick failed badly")\n'
    assert [t.text for t in copy_check.keyword_texts("a.py", source)] == ["tick failed"]
    assert [t.text for t in copy_check.spoken_texts("mcp", "b.py", source)] == [
        "tick failed",
        "by the tick",
    ]


def test_a_lazy_plural_is_found_wherever_the_sentence_is_built(words: Words):
    source = 'detail = f"{n} stuck order(s)"\nurl = "http(s) only"\n'
    [found] = copy_check.counted_texts("a.py", source)
    assert found.where == "a.py:1"
    # Only the count is the rule there: the sentence may be for an operator.
    assert [p.rule for p in words.check(found)] == ["plural"]
    tick = Text("counts", "a.py:1", "the tick left {} order(s)")
    assert [p.rule for p in words.check(tick)] == ["plural"]


def test_a_guide_is_read_without_its_code_blocks():
    page = "# A page\n```bash\nstonks tick\n```\nThe tick runs.\n"
    assert [t.where for t in copy_check.guide_texts("docs/a.md", page)] == [
        "docs/a.md:1",
        "docs/a.md:5",
    ]


def test_warn_mode_prints_and_never_fails(monkeypatch, capsys):
    monkeypatch.setattr(copy_check, "texts", lambda: [Text("cli", "stonks x", "the next tick")])
    assert copy_check.main(["--warn"]) == 0
    assert copy_check.main([]) == 1
    assert "stonks x: [tick]" in capsys.readouterr().out


def test_a_count_follows_its_number():
    assert [counted(n, "stuck order") for n in (0, 1, 2)] == [
        "0 stuck orders",
        "1 stuck order",
        "2 stuck orders",
    ]
    assert counted(2, "entry") == "2 entries"
