"""What the words of a result say of the numbers in them (CHAT-GRND-1).

Tools often say a figure twice: in a row, and in a title, a note or a
summary. The second one has no key and no ticker beside it, so on its own it
would let any mix-up pass. These texts are read with the reader the answer is
read with. A text that is not clear says nothing, and nothing is held against
its numbers.
"""

from __future__ import annotations

from dataclasses import replace

from stonks.assistant.figures import measures
from stonks.assistant.figures.claims import read_page
from stonks.assistant.figures.dates import read_days
from stonks.assistant.figures.facts import TICKER_KIND, Entity, Fact, Walk
from stonks.assistant.figures.page import Claim, Names, Page
from stonks.assistant.figures.phrases import SaidUnit

#: A longer text is a document. Its numbers are kept, its words are not read.
MOST_CHARS = 8_000

_UNITS: dict[SaidUnit, measures.Unit] = {
    "money": "money",
    "percent": "percent",
    "multiple": "ratio",
}


def told_facts(walk: Walk, names: Names) -> list[Fact]:
    """The facts of ``walk``, those read from words with what the words say."""
    facts = list(walk.facts)
    for text in walk.texts:
        if len(text.text) > MOST_CHARS:
            continue
        page = Page.read(text.text, text.mentions, names, read_days(text.text))
        # a note that names nobody is about its row: {"ticker": "KO.US", "note": "fell 5%"}
        of_row = not page.subjects and not page.names_another((0, len(text.text)))
        for claim, places in zip(read_page(page), text.places, strict=True):
            about = claim.subjects if claim.subject_sure else frozenset[Entity]()
            for at in places:
                facts[at] = _told(facts[at], claim, facts[at].entities if of_row else about)
    return facts


def _told(fact: Fact, claim: Claim, entities: frozenset[Entity]) -> Fact:
    tickers = [name for kind, name in entities if kind == TICKER_KIND]
    m = claim.mention
    units = {measures.BY_ID[x].unit for x in claim.measures} - {"any"}
    unit = _UNITS.get(claim.unit) or (next(iter(units)) if len(units) == 1 else "any")
    return replace(
        fact,
        ticker=tickers[0] if len(tickers) == 1 else fact.ticker,
        entities=entities,
        measures=claim.measures,
        unit=unit,
        moved=-1 if m.negative else 1 if m.text.startswith("+") else claim.direction,
    )


__all__ = ["MOST_CHARS", "told_facts"]
