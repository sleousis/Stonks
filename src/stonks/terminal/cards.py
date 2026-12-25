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
from stonks.terminal.layout import Line, Role, cells, cut, pad, plain, wrap
from stonks.terminal.markdown import render

APPROVALS = "/orders/approvals"
#: A tool's table is a card beside the answer, not a report.
_MAX_ROWS = 12
_HINT = "  "
_BLOCKS = "▁▂▃▄▅▆▇█"
#: A ticket is as wide as its terms need, not as the window.
_TICKET = 56
_EDGES = ("┌─┐", "├─┤", "└─┘", "│")
_PLAIN_EDGES = ("+-+", "+-+", "+-+", "|")
_STATUS = {"timed_out": "timed out", "not_run": "not run"}
_HALT = {"halted": "halted", "unknown": "halt status unknown"}


def chat_page(chat_id: str) -> str:
    return f"/assistant/{chat_id}"


def text(words: str, width: int, role: Role = "", *, indent: str = "") -> list[Line]:
    return wrap([(role, words)], width, first=[("", indent)] if indent else None, indent=indent)


def link(words: str, url: str, width: int) -> list[Line]:
    """An address after ``words``, or under them in a narrow window. It is
    never broken, so it can be opened."""
    if cells(f"{_HINT}{words} {url}") <= width:
        return [[("", f"{_HINT}{words} "), ("accent", url)]]
    return [*text(words, width, indent=_HINT), [("accent", url)]]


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
    # the reason gives way first, so the step keeps its name in a narrow window
    status = cut(status, max(width // 2, width - cells(body) - 4))
    return [("dim", f"{cut(f'- {body}', width - cells(status) - 2)}, "), ("bad", status)]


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
        out += link("Open:", base + found.link, width)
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


def order_lines(order: Order, width: int, base: str, *, blocks: bool = True) -> list[Line]:
    """A suggested order as the console's ticket: what and the mode stamp
    over a rule, then its terms. The edge has the money color for real money
    only. Under it stands that nothing was placed, and where to decide."""
    terms = " ".join(filter(None, [order.kind.capitalize(), order.limit]))
    checks = "passed" if order.passed else f"failed: {', '.join(order.failed) or 'no reason given'}"
    pairs = [
        ("Name", order.name),
        ("Order", terms),
        ("Last close", order.last_close),
        ("Value", f"about {order.value}" if order.value else ""),
        ("Portfolio", order.portfolio),
        ("Risk checks", "" if order.passed is None else checks),
        ("Trading", _HALT.get(order.halt, "")),
        ("Expires", _when(order.expires_at)),
    ]
    inner = max(16, min(_TICKET, width) - 4)
    ink: Role = "live" if order.stamp == "LIVE" else "dim"
    what = " ".join(filter(None, [order.side.capitalize(), order.quantity, order.ticker]))
    head = pad(cut(what, inner - cells(order.stamp) - 2), inner - cells(order.stamp))
    stamp: Role = "live" if order.stamp == "LIVE" else "strong"
    rows: list[Line] = [[("strong", head), (stamp, order.stamp)]]
    rows += [_unindent(line) for line in fields(pairs, inner + len(_HINT))]
    top, rule, end, side = _EDGES if blocks else _PLAIN_EDGES
    out: list[Line] = [[(ink, top[0] + top[1] * (inner + 2) + top[2])]]
    for n, row in enumerate(rows):
        room = " " * (inner - cells(plain(row)))
        out.append([(ink, f"{side} "), *row, (ink, f"{room} {side}")])
        if n == 0:
            out.append([(ink, rule[0] + rule[1] * (inner + 2) + rule[2])])
    out.append([(ink, end[0] + end[1] * (inner + 2) + end[2])])
    return [*out, *link("Not placed. Decide in the console:", base + APPROVALS, width)]


def _unindent(line: Line) -> Line:
    (role, first), *rest = line
    return [(role, first.removeprefix(_HINT)), *rest]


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
        out += [*fields(card.lines, width), *link("Say yes in the console:", page, width)]
        return [*out, *text("Type /stop to say no.", width, "dim", indent=_HINT)] if chat else out
    out = text(card.title, width, "strong")
    for n, choice in enumerate(card.choices, 1):
        label = ", ".join(filter(None, [choice.label or choice.id, choice.detail]))
        out += wrap([("", label)], width, first=[("accent", f"{_HINT}{n}  ")], indent="     ")
    if chat and card.choices:
        hint = "Type a number, or /stop to leave the question."
        return [*out, *text(hint, width, "dim", indent=_HINT)]
    return [*out, *link("Answer in the console:", page, width)]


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
