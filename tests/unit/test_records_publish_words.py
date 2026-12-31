"""No public text promises or urges, in English or Greek (REQ-LEAD-PUB-5).
CI runs this on every change, so a new sentence on a public page goes
through the same words."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from stonks.records import RecordError
from stonks.records.publish.files import build_public_record, check_script, withdrawn_files
from stonks.records.publish.page import EL, EN, render_page, render_person
from stonks.records.publish.person import DeclaredRecord, PersonRecords
from stonks.records.publish.privacy import check_label
from stonks.records.publish.wording import promising_words

ROOT = Path(__file__).parents[2]
PERSON = PersonRecords(
    "person_x",
    (DeclaredRecord("rec_x", "published", "real_money", True, True, "Slow trend"),),
    date(2027, 2, 1),
)


@pytest.mark.parametrize(
    "text",
    ["Guaranteed 2% a month", "a safe profit", "Join now", "Risk-free", "You can't lose",
     "sign up today", "Don't miss this", "it will double", "Get rich slowly",
     "Εγγυημένο κέρδος", "ΕΓΓΥΗΜΈΝΗ απόδοση", "ασφαλές κέρδος", "Μπείτε τώρα", "χωρίς ρίσκο",
     "Μην το χάσετε", "Σίγουρα κέρδη", "Εγγραφείτε σήμερα"],
)  # fmt: skip
def test_a_promise_or_a_push_is_found(text):
    assert promising_words(text)
    with pytest.raises(RecordError, match="promises or urges"):
        check_label(text)


@pytest.mark.parametrize(
    "text",
    ["Slow trend, real money", "Past results do not predict future results.",
     "Safety stops at 20%", "Αργή τάση, πραγματικά χρήματα", "Κέρδη και ζημιές", "Joined in 2027"],
)  # fmt: skip
def test_a_plain_sentence_passes(text):
    assert promising_words(text) == []


def _pages() -> dict[str, str]:
    first = {"kind": "declare", "seq": 0, "record": "rec_x", "declared_on": "2026-01-01",
             "start_date": "2026-01-02"}  # fmt: skip
    sessions = [
        {"kind": "session", "seq": i, "session": day, "return_pct": pct, "stage": stage}
        for i, (day, pct, stage) in enumerate(
            [("2026-01-02", 1.0, "live_small"), ("2027-01-05", -2.0, "live_scale")], start=1
        )
    ]
    out = {"check_record.py": check_script().decode("utf-8")}
    for lang in ("en", "el"):
        for name, entries in (("empty", [first]), ("full", [first, *sessions])):
            record = build_public_record(
                "Slow trend", entries, stamped_seq=1, updated_on=date(2027, 2, 1)
            )
            out[f"{name}.{lang}"] = render_page(record, lang, PERSON)
        out[f"person.{lang}"] = render_person(PERSON, lang)
    gone = withdrawn_files(
        "Slow trend", start_date="2026-01-02", through=None, withdrawn_on=date(2027, 2, 1)
    )
    return out | {f"withdrawn.{f.name}": f.content.decode("utf-8") for f in gone.files}


def test_no_page_promises_or_urges():
    # every sentence, also the ones these pages did not need
    texts = _pages() | {"EN": repr(EN), "EL": repr(EL)}
    for name, text in texts.items():
        plain = re.sub(r"url\(data:[^)]*\)|<[^>]+>", " ", text)
        assert promising_words(plain) == [], name


def test_neither_does_the_guide_or_the_publish_step():
    for path in (
        "docs/public-records.md",
        "web/src/app/pages/going-live/publish-words.ts",
        "web/src/app/pages/going-live/sealed-records-card.html",
    ):
        assert promising_words((ROOT / path).read_text(encoding="utf-8")) == [], path
