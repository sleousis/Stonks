"""A chat as it scrolls by: items in, finished lines out.

One block follows another with one empty line between them. Steps stay
together.
"""

from __future__ import annotations

from collections.abc import Callable

from stonks.terminal import cards
from stonks.terminal.events import (
    Ended,
    Found,
    Item,
    Note,
    Order,
    OrderChanged,
    Person,
    Said,
    SaidEnd,
    Step,
)
from stonks.terminal.layout import Line
from stonks.terminal.markdown import Markdown


class Transcript:
    def __init__(
        self,
        write: Callable[[list[Line]], None],
        width: Callable[[], int],
        *,
        base: str,
        blocks: bool = True,
    ) -> None:
        self._write = write
        self._width = width
        self._base = base.rstrip("/")
        self._blocks = blocks
        self._last = ""
        self._answer = Markdown(width, base=self._base)
        self._orders: dict[str, str] = {}

    def block(self, kind: str, lines: list[Line]) -> None:
        """Write ``lines``, apart from what came before unless it is more of
        the same ``kind``, or the reply to a command."""
        if not lines:
            return
        gap: list[Line] = [] if self._last in ("", "command", kind) else [[]]
        self._last = kind
        self._write([*gap, *lines])

    def say(self, words: str, *, bad: bool = False) -> None:
        """A line of the command itself."""
        self.block("note", cards.text(words, self._width(), "bad" if bad else ""))

    def tail(self) -> Line:
        """The row of the answer that is still growing."""
        return self._answer.tail()

    def live(self) -> list[Line]:
        """:meth:`tail` where it will stand: apart from the block before."""
        tail = self.tail()
        if not tail:
            return []
        return [[], tail] if self._last and self._last != "answer" else [tail]

    def end_text(self) -> None:
        self.block("answer", self._answer.finish())
        if self._last == "answer":
            self._last = "answer done"  # the next part starts apart

    def show(self, item: Item, *, here: bool = True) -> None:
        """Write one item. What only moves the live line writes nothing."""
        width = self._width()
        match item:
            case Said(text):
                self.block("answer", self._answer.feed(text))
            case SaidEnd():
                self.end_text()
            case Step():
                self.block("steps", [cards.step_line(item, width)])
            case Found():
                lines = cards.found_lines(item, width, self._base, blocks=self._blocks)
                self.block("found", lines)
                self._last = "found done"
            case Order():
                self._orders[item.draft_id] = item.ticker
                lines = cards.order_lines(item, width, self._base, blocks=self._blocks)
                self.block("order", lines)
                self._last = "order done"
            case OrderChanged(draft_id, status):
                ticker = self._orders.get(draft_id)
                named = f"suggested order for {ticker}" if ticker else "suggested order"
                self.say(f"The {named} is now: {status.replace('_', ' ')}.")
            case Person(text, _, files):
                self.block("person", cards.person_lines(text, width, files=files, here=here))
                self._last = "person done"
            case Note(text, strong):
                self.block("note", cards.text(text, width, "strong" if strong else "dim"))
            case Ended():
                self.end_text()
                self.block("end", cards.end_lines(item, width))
            case _:
                pass
