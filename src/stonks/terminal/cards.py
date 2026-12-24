"""What is not the answer itself, as lines: tool steps, tables, suggested
orders, cards that wait, and what stands under an answer.

An order ticket carries the stamp the console uses. PAPER and LIVE are
words first, and only LIVE has the money color. Every card that needs a yes
ends with the console page that takes it.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime

from stonks.terminal.events import Card, Ended, Figures, Found, Order, Queue, Step, count
from stonks.terminal.layout import Line, Role, cells, cut, pad, wrap
from stonks.terminal.markdown import render

APPROVALS = "/orders/approvals"
#: A tool's table is a card beside the answer, not a report.
_MAX_ROWS = 12
_HINT = "  "
_BLOCKS = "▁▂▃▄▅▆▇█"
_STATUS = {"timed_out": "timed out", "not_run": "not run"}


def chat_page(chat_id: str) -> str:
    return f"/assistant/{chat_id}"


def text(words: str, width: int, role: Role = "", *, indent: str = "") -> list[Line]:
    return wrap([(role, words)], width, first=[("", indent)] if indent else None, indent=indent)


def link(words: str, url: str) -> Line:
    """An address on one line. It is never broken, so it can be opened."""
    return [("", f"{_HINT}{words} "), ("accent", url)]


def fields(pairs: Iterable[tuple[str, str]], width: int) -> list[Line]:
    """``Label  value`` rows, the values in one column."""
    rows = [(name, value) for name, value in pairs if value]
    size = min(max((cells(n) for n, _ in rows), default=0), 24)
    out: list[Line] = []
    for name, value in rows:
        first: Line = [("dim", _HINT + pad(name, size) + "  ")]
        out += wrap([("", value)], width, first=first, indent=" " * (size + 4))
    return out


def seconds(value: float | None) -> str:
    if value is None:
        return ""
    if value < 60:
        return f"{value:.1f} s"
    minutes, rest = divmod(round(value), 60)
    return f"{minutes} min {rest} s"


def step_line(step: Step, width: int) -> Line:
    """One tool call in one line, whatever it did."""
    status = "" if step.status == "done" else _STATUS.get(step.status, step.status)
    if status and step.reason:
        status += f": {step.reason}"
    facts = [step.detail, step.result, seconds(step.seconds)]
    body = ": ".join(filter(None, [step.label, ", ".join(filter(None, facts))]))
    if not status:
        return [("dim", cut(f"- {body}", width))]
    line = cut(f"- {body}", max(8, width - cells(status) - 2))
    return [("dim", f"{line}, "), ("bad", cut(status, max(1, width - cells(line) - 2)))]


def found_lines(found: Found, width: int, base: str, *, blocks: bool = True) -> list[Line]:
    """What a tool read: a chart line for prices, else its table."""
    out: list[Line] = []
    if found.stamp:
        out.append([("live" if found.stamp == "LIVE" else "dim", found.stamp)])
    if len(found.closes) > 1:
        out.append(_chart(found, width, blocks=blocks))
    else:
        rows = render(found.markdown, width, base=base)
        out += rows[: _MAX_ROWS + 2]
        if (more := len(rows) - _MAX_ROWS - 2) > 0:
            out.append([("dim", f"{count(more, 'more line')}")])
    if found.total is not None and found.shown is not None and found.total > found.shown:
        out.append([("dim", f"{found.shown:,} of {found.total:,} rows")])
    if found.link:
        out.append(link("Open:", base + found.link))
    return out


def _chart(found: Found, width: int, *, blocks: bool) -> Line:
    closes = found.closes
    low, high = min(closes), max(closes)
    figures = f"{low:,.2f} to {high:,.2f}, last {closes[-1]:,.2f}"
    room = min(40, width - cells(found.title) - cells(figures) - 4)
    if not blocks or room < 8:
        return [("", f"{found.title}  {figures}")]
    picked = [closes[i * (len(closes) - 1) // (room - 1)] for i in range(room)]
    picked = picked if len(closes) > room else list(closes)
    span = (high - low) or 1.0
    line = "".join(_BLOCKS[round((c - low) / span * (len(_BLOCKS) - 1))] for c in picked)
    return [("", f"{found.title}  {line}  {figures}")]


def order_lines(order: Order, width: int, base: str) -> list[Line]:
    """A suggested order. It says that nothing was placed, and where to decide."""
    head: Line = [("strong", "Suggested order, not placed")]
    if order.stamp:
        head = [("live" if order.stamp == "LIVE" else "strong", order.stamp), ("", "  "), *head]
    what = f"{order.side.capitalize()} {order.quantity} {order.ticker}".replace("  ", " ")
    pairs = [
        ("Order", ", ".join(filter(None, [what, order.name]))),
        ("Limit", order.limit),
        ("Value", f"about {order.value}" if order.value else ""),
        ("Portfolio", order.portfolio),
        ("Expires", _when(order.expires_at)),
        ("Trading", "stopped for this portfolio" if order.halted else ""),
    ]
    return [head, *fields(pairs, width), link("Decide in the console:", base + APPROVALS)]


def _when(ms: int | None) -> str:
    if ms is None:
        return ""
    try:
        at = datetime.fromtimestamp(ms / 1000).astimezone()
    except (OSError, OverflowError, ValueError):
        return ""
    return f"{at.day} {at:%b %H:%M}"


def card_lines(card: Card, width: int, page: str, *, chat: bool) -> list[Line]:
    """A card that waits for you. ``chat`` is true where the person can type
    an answer to a question. A yes to a change is given in the console only."""
    if card.kind == "confirm":
        out = text(f"Waits for your yes: {card.title}", width, "strong")
        out += [*fields(card.lines, width), link("Say yes in the console:", page)]
        return [*out, *text("Type /stop to say no.", width, "dim", indent=_HINT)] if chat else out
    out = text(card.title, width, "strong")
    for n, choice in enumerate(card.choices, 1):
        label = ", ".join(filter(None, [choice.label or choice.id, choice.detail]))
        out += wrap([("", label)], width, first=[("accent", f"{_HINT}{n}  ")], indent="     ")
    if chat and card.choices:
        hint = "Type a number, or /stop to leave the question."
        return [*out, *text(hint, width, "dim", indent=_HINT)]
    return [*out, link("Answer in the console:", page)]


def figure_words(figures: Figures) -> list[str]:
    """What the check of the answer's numbers found."""
    out: list[str] = [figures.stale] if figures.stale else []
    if figures.not_done:
        out.append(f"No tool did this: {'; '.join(figures.not_done)}.")
    if figures.timed_out:
        return [*out, "The numbers were not checked in time."]
    if figures.unchecked:
        named = ", ".join(figures.unchecked[:6])
        rest = len(figures.unchecked) - 6
        named += f" and {rest} more" if rest > 0 else ""
        out.append(f"Not checked against Stonks data: {named}.")
    elif figures.checked:
        numbers = count(figures.checked, "number")
        out.append(f"{numbers} checked against Stonks data.")
    return out


def end_lines(end: Ended, width: int) -> list[Line]:
    """What stands under an answer: how it ended, what changed, what was
    checked. Cards come on their own (:func:`card_lines`)."""
    out: list[Line] = []
    if end.note:
        out += text(end.note, width, "bad" if end.state == "failed" else "strong")
    if end.changes and end.state != "stopped":
        out += text(f"Changed: {', '.join(end.changes)}.", width)
    if end.figures is not None:
        for words in figure_words(end.figures):
            out += text(words, width, "dim")
    return out


def person_lines(words: str, width: int, *, files: int = 0, here: bool = True) -> list[Line]:
    out: list[Line] = []
    for n, row in enumerate(words.split("\n") or [""]):
        first: Line = [("accent", "> " if n == 0 else "  ")]
        out += wrap([("strong", row)], width, first=first, indent="  ")
    facts = [count(files, "file") if files else "", "" if here else "sent from another device"]
    if named := ", ".join(filter(None, facts)):
        out.append([("dim", f"  {named}")])
    return out


def queue_line(queue: Queue, width: int) -> Line:
    """The messages that wait, and what they wait for. Empty with none."""
    if not queue.items:
        return []
    waiting = count(len(queue.items), "message waits", "messages wait")
    first = queue.items[0]
    if queue.hold in ("card", "question"):
        words = f"{waiting} until you answer above"
    elif queue.hold:
        words = f"{waiting}. Enter sends, /stop takes back"
    elif first.other:
        words = f"{waiting} for your chat: {first.other}"
    else:
        words = f"{waiting}: {' '.join(first.text.split())}"
    return [("dim", cut(words, width))]


def numbered(rows: Sequence[tuple[str, str]], width: int) -> list[Line]:
    """A list to pick from: ``1  name  what it is``."""
    size = min(max((cells(n) for n, _ in rows), default=0), 40)
    digits = len(str(len(rows)))
    out: list[Line] = []
    for n, (name, about) in enumerate(rows, 1):
        head = f"{_HINT}{n:>{digits}}  "
        line: Line = [("accent", head), ("", pad(cut(name, size), size))]
        if (room := width - cells(head) - size - 2) >= 8 and about:
            line.append(("dim", f"  {cut(about, room)}"))
        out.append(line)
    return out
