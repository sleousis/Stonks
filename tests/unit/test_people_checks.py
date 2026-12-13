"""Every health check of the people portal is found by itself and speaks
both console languages (REQ-ACCT-PPL-3, REQ-ACCT-PPL-4)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from stonks.people.registry import person_checks

GREEK = Path(__file__).parents[2] / "web/src/app/core/i18n/el.json"


def _problems():
    return [p for check in person_checks().values() for p in check.problems]


def test_the_checks_are_found():
    assert set(person_checks()) >= {
        "account", "email", "authenticator", "terms", "lockout", "notifications",
        "connections", "jobs", "limits",
    }  # fmt: skip


def test_codes_are_unique_and_every_problem_says_the_fix():
    problems = _problems()
    assert len({p.code for p in problems}) == len(problems)
    for p in problems:
        for sentence in (p.text, p.fix):
            assert sentence.endswith(".") and "—" not in sentence and ";" not in sentence


def test_every_sentence_has_greek_with_the_same_values():
    greek = json.loads(GREEK.read_text(encoding="utf-8"))
    for p in _problems():
        for sentence in (p.text, p.fix):
            assert greek.get(sentence), sentence
            names = r"\{(\w+)\}"
            assert set(re.findall(names, greek[sentence])) == set(re.findall(names, sentence))
