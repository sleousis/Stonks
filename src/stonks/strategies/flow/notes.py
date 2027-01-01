"""What every view says beside a block, whatever its settings
(REQ-FLOW-BLOCK-16)."""

from __future__ import annotations

from dataclasses import dataclass

from stonks.strategies.flow.document import FlowDocument
from stonks.strategies.flow.registry import get_block
from stonks.strategies.flow.words import Words


@dataclass(frozen=True)
class Note:
    block: str
    text: Words
    #: The day the names were chosen, when it is known.
    made_on: str | None
    #: The last day a trained model behind the block may already know.
    known_until: str | None = None


def notes_of(document: FlowDocument) -> list[Note]:
    """One note for each list of stocks that does not change with time, and
    for each trained model with the last day it may know. Show it with the
    block and beside every result of the strategy."""
    out: list[Note] = []
    for b in document.blocks:
        block = get_block(b.kind, b.v)
        if block is None:
            continue
        known = block.known_until(b.set)
        if known is not None:
            text = Words(
                f"This model learned from prices up to {known}. Trust only results after that day.",
                f"Αυτό το μοντέλο έμαθε από τιμές έως {known}. Εμπιστευτείτε μόνο αποτελέσματα "
                "μετά από εκείνη την ημέρα.",
            )
            out.append(Note(b.id, text, None, str(known)))
        if block.hindsight is None:
            continue
        text, made_on = block.hindsight, b.set.get("made_on")
        if isinstance(made_on, str):
            text = Words(
                f"{text.en}. List made on {made_on}.", f"{text.el}. Η λίστα έγινε στις {made_on}."
            )
        else:
            made_on = None
            text = Words(f"{text.en}.", f"{text.el}.")
        out.append(Note(b.id, text, made_on))
    return out
